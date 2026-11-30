import { spawnSync } from 'node:child_process';
import { randomBytes, randomUUID } from 'node:crypto';
import { chmod, copyFile, link, mkdir, mkdtemp, readFile, rename, rm, stat, writeFile } from 'node:fs/promises';
import { basename, dirname, extname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { isDeepStrictEqual, parseArgs } from 'node:util';
import { atomicWriteJson, caseDirectory, evalPython, withCaseLock } from './lib/case-store.mjs';
import { hashFile, sha256 } from './lib/hash.mjs';
import { evalHome, resolvePrivate, safeId } from './lib/paths.mjs';
import { assertValid, loadSchema } from './lib/schema.mjs';

const sampleDirectory = fileURLToPath(new URL('../../tests/samples/2026-09-25/', import.meta.url));
const metadataScript = fileURLToPath(new URL('./intake_metadata.py', import.meta.url));
const caseSchema = loadSchema('eval-case-v1');
const roleNames = caseSchema.properties.materials.items.properties.role.enum;
const extensions = caseSchema.properties.materials.items.properties.ext.enum;
const marketOfferings = { sse: ['private','public','public_all'], szse: ['private','public','public_all'],
  nafmii: ['ppn','mtn','cp','scp','dfi'] };

function fail(code) { throw new Error(code); }
function targetError() { fail('INTAKE_TARGET_INVALID'); }

function validDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/u.test(value || '')) return false;
  const date = new Date(value + 'T00:00:00Z');
  return Number.isFinite(date.valueOf()) && date.toISOString().slice(0, 10) === value;
}

function validateTarget(options) {
  if (!options.id || !/^[a-z0-9][a-z0-9_-]*$/u.test(options.id)) targetError();
  safeId(options.id);
  if (!marketOfferings[options.market]?.includes(options.offering) ||
      !['dev','holdout'].includes(options.split) ||
      !['same_issuer','cross_product','different_issuer'].includes(options.relation) ||
      !['ppn','other','szse_private'].includes(options.pendingPolicy) ||
      !validDate(options.sourceCutoff) || !validDate(options.targetCutoff) ||
      options.sourceCutoff > options.targetCutoff ||
      !/^[A-Za-z0-9][A-Za-z0-9._-]*$/u.test(options.providedBy)) targetError();
  if (options.sourceMarket && !marketOfferings[options.sourceMarket]?.includes(options.sourceOffering)) targetError();
  if (options.scannedPdfPages != null && (!Number.isInteger(options.scannedPdfPages) || options.scannedPdfPages < 0)) targetError();
}

async function fileInfo(path, originalName) {
  const source = resolve(path);
  const info = await stat(source);
  if (!info.isFile() || !info.size) targetError();
  const name = originalName || basename(source);
  return { sha256: await hashFile(source), bytes: info.size, ext: extname(name).toLowerCase(),
    original_name: name, source_path: source };
}

function meta(payload) {
  const run = spawnSync(evalPython(), ['-B', metadataScript], { input: JSON.stringify(payload),
    encoding: 'utf8', windowsHide: true, env: { ...process.env, PYTHONUTF8: '1' } });
  if (run.error) fail('INTAKE_METADATA_UNAVAILABLE');
  if (run.status !== 0) targetError();
  return JSON.parse(run.stdout);
}

async function inputFiles(options) {
  if (!Array.isArray(options.materials) || options.materials.filter(f => f.role === 'historical').length !== 1) {
    fail('INTAKE_ROLE_INVALID');
  }
  const gold = options.gold ? await fileInfo(options.gold) : null;
  if (gold && gold.ext !== '.docx') targetError();
  const records = [];
  const known = new Set();
  for (const input of options.materials) {
    if (!roleNames.includes(input.role)) fail('INTAKE_ROLE_INVALID');
    const record = await fileInfo(input.path, input.originalName);
    if (gold && (gold.sha256 === record.sha256 || gold.original_name.normalize('NFKC').toLowerCase() ===
        record.original_name.normalize('NFKC').toLowerCase())) fail('INTAKE_GOLD_IN_INPUTS');
    if (record.ext === '.zip' && gold && meta({ archive: record.source_path, gold_record: gold }).contains_gold) {
      fail('INTAKE_GOLD_IN_INPUTS');
    }
    if (!extensions.includes(record.ext) ||
        (input.role === 'historical' && !['.docx','.doc','.pdf'].includes(record.ext))) fail('INTAKE_ROLE_INVALID');
    if (known.has(record.sha256)) fail('INTAKE_DUPLICATE_FILE');
    if ((input.sha256 && input.sha256 !== record.sha256) ||
        (input.bytes != null && input.bytes !== record.bytes)) targetError();
    known.add(record.sha256);
    records.push({ role: input.role, ...record });
  }
  records.sort((a, b) => roleNames.indexOf(a.role) - roleNames.indexOf(b.role) || a.sha256.localeCompare(b.sha256));
  return { records, gold };
}

async function maybeJson(path) {
  try { return JSON.parse(await readFile(path, 'utf8')); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}

async function verifyFile(path, digest) {
  if (await hashFile(path) !== digest) fail('INTAKE_SOURCE_CHANGED');
}

// Hard-link publication is atomic across cases writing the same immutable blob.
async function storeMaterial(record, home) {
  const path = resolvePrivate(record.ref, home);
  await mkdir(dirname(path), { recursive: true, mode: 0o700 });
  try { await verifyFile(path, record.sha256); await chmod(path, 0o400); return; }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
  const temp = join(dirname(path), '.tmp-' + randomUUID());
  try {
    await copyFile(record.source_path, temp);
    await verifyFile(temp, record.sha256);
    try { await link(temp, path); }
    catch (error) {
      if (error.code !== 'EEXIST') throw error;
      await verifyFile(path, record.sha256);
    }
  } finally { await rm(temp, { force: true }); }
  await chmod(path, 0o400);
}

function descriptor(options, record, metadata, prefix) {
  const caseRef = 'private://' + prefix + 'cases/' + options.id + '/';
  return assertValid(caseSchema, {
    version: 'eval-case-v1', case_id: options.id, family: 'update', operation: 'full_update',
    split: options.split, resolved_profile_id: null, profile_tier: null,
    tags: { market: options.market, offering: options.offering, relation: options.relation,
      source_format: record.materials.find(f => f.role === 'historical').ext.slice(1),
      has_xlsx: record.materials.some(f => f.ext === '.xlsx'),
      scanned_pdf_pages: metadata.scanned_pdf_pages, source_pages: metadata.source_pages },
    materials_manifest: 'private://' + prefix + 'manifests/' + options.id + '.json',
    materials: record.materials.map(({ role, sha256, bytes, ext }) => ({ role, sha256, bytes, ext })),
    inputs: { target: { market: options.market, offering: options.offering, reporting_cutoff: options.targetCutoff },
      source_cutoff: options.sourceCutoff, requirements_ref: caseRef + 'requirements.txt',
      requirements_sha256: record.requirements_sha256 },
    pending_policy: options.pendingPolicy,
    gold: record.gold ? { ref: caseRef + 'gold/updated.docx', sha256: record.gold.sha256, canary_ref: caseRef + 'gold/.canary' } : null,
    expected_changes: null, core_metrics: null,
    hard_gates: caseSchema.properties.hard_gates.items.enum, scores: caseSchema.properties.scores.items.enum,
    reference_policy: { allowed_providers: options.providers },
    provenance: { provided_by: options.providedBy, added_at: record.registered_on, authorization_ref: caseRef + 'authorization.md' },
  });
}

async function newCaseDirectory(casePath, record, requirements, authorization) {
  await mkdir(dirname(casePath), { recursive: true, mode: 0o700 });
  const stage = await mkdtemp(join(dirname(casePath), '.new-'));
  try {
    await mkdir(join(stage, 'gold'), { mode: 0o700 });
    const canary = randomBytes(32).toString('hex') + '\n';
    record.canary_sha256 = sha256(canary);
    await writeFile(join(stage, 'gold', '.canary'), canary, { mode: 0o600, flag: 'wx' });
    if (record.gold) {
      const target = join(stage, 'gold', 'updated.docx');
      await copyFile(record.gold.source_path, target);
      await verifyFile(target, record.gold.sha256);
    }
    await writeFile(join(stage, 'requirements.txt'), requirements, { mode: 0o600, flag: 'wx' });
    await writeFile(join(stage, 'authorization.md'), authorization, { mode: 0o600, flag: 'wx' });
    await atomicWriteJson(join(stage, 'intake.json'), record);
    try { await rename(stage, casePath); }
    catch (error) { if (!(await maybeJson(join(casePath, 'intake.json')))) throw error; }
  } finally { await rm(stage, { recursive: true, force: true }); }
}

export async function registerCase(parameters) {
  const options = { split: 'dev', providedBy: 'local-operator', providers: [], relation: 'same_issuer',
    scannedPdfPages: null, ...parameters };
  options.providers = [...new Set(options.providers)].sort();
  validateTarget(options);
  const home = evalHome(options.home);
  const indexDir = caseDirectory(options.caseDir);
  const { records, gold } = await inputFiles(options);
  const historical = records.find(f => f.role === 'historical');
  const metadata = meta({
    historical: historical.source_path, historical_docx: historical.ext === '.docx', gold: gold?.source_path,
    scanned_pdf_pages: options.scannedPdfPages, pdfs: records.filter(f => f.ext === '.pdf').map(f => f.source_path),
  });
  const actualCutoff = metadata.gold?.cutoff;
  if (actualCutoff && actualCutoff !== options.targetCutoff) fail('INTAKE_CUTOFF_MISMATCH');
  if (gold && !actualCutoff && !options.cutoffEvidence?.trim()) fail('INTAKE_CUTOFF_EVIDENCE_REQUIRED');
  const requirements = options.requirementsText != null ? Buffer.from(options.requirementsText) :
    await readFile(options.requirements);
  if (!requirements.length) targetError();
  const authorizationSource = options.authorization ? await readFile(options.authorization, 'utf8') : (options.authorizationText || '');
  const authorization = authorizationSource + '\n本地登记提供人／操作代号：' + options.providedBy +
    '\n登记用途：募集说明书更新离线评测。\n允许的模型厂商：' + (options.providers.join(', ') || '无（本地处理）') +
    '\n来源市场／发行方式：' + (options.sourceMarket || options.market) + '/' + (options.sourceOffering || options.offering) +
    '\n目标市场／发行方式：' + options.market + '/' + options.offering +
    '\n目标期间核对：' + (actualCutoff || options.cutoffEvidence || '归档样本无标准稿') + '\n';
  const prefix = options.split === 'holdout' ? 'holdout/' : '';
  const dirRef = 'private://' + prefix + 'cases/' + options.id;
  const casePath = resolvePrivate(dirRef, home);
  for (const record of records) record.ref = 'private://' + prefix + 'materials/' + record.sha256;
  if (gold) gold.ref = dirRef + '/gold/updated.docx';
  const record = {
    version: 'eval-private-intake-v1', case_id: options.id, split: options.split,
    registered_on: new Date().toISOString().slice(0, 10), materials: records, gold,
    source_tags: { market: options.sourceMarket || options.market, offering: options.sourceOffering || options.offering },
    target_tags: { market: options.market, offering: options.offering }, relation: options.relation,
    cutoff: { value: options.targetCutoff, basis: actualCutoff ? metadata.gold.basis : gold ? 'supplied_evidence' : 'archive_manifest',
      evidence: options.cutoffEvidence || null }, requirements_sha256: sha256(requirements),
    authorization_sha256: sha256(authorization), canary_sha256: null,
  };
  const draft = descriptor(options, record, metadata, prefix);
  // Re-registering the same case on a later date or after its ruler is frozen must preserve its state.
  record.registration_sha256 = sha256(JSON.stringify([{
    ...draft, provenance: { ...draft.provenance, added_at: null },
  }, record.authorization_sha256, records.map(f => f.original_name), gold?.original_name ?? null]));
  return withCaseLock(indexDir, options.id, async () => {
    const path = join(indexDir, options.id + '.json');
    const visible = await maybeJson(path);
    let saved = await maybeJson(join(casePath, 'intake.json'));
    if (visible && !saved) fail('INTAKE_CASE_CONFLICT');
    if (saved && saved.registration_sha256 !== record.registration_sha256) fail('INTAKE_CASE_CONFLICT');
    for (const source of records) await storeMaterial(source, home);
    if (!saved) {
      await newCaseDirectory(casePath, record, requirements, authorization);
      saved = await maybeJson(join(casePath, 'intake.json'));
    }
    if (!saved || saved.registration_sha256 !== record.registration_sha256) fail('INTAKE_CASE_CONFLICT');
    const canaryPath = resolvePrivate(dirRef + '/gold/.canary', home);
    await verifyFile(canaryPath, saved.canary_sha256);
    await chmod(canaryPath, 0o400);
    if (gold) {
      const target = resolvePrivate(gold.ref, home);
      await verifyFile(target, gold.sha256);
      await chmod(target, 0o400);
    }
    await verifyFile(resolvePrivate(dirRef + '/requirements.txt', home), saved.requirements_sha256);
    await verifyFile(resolvePrivate(dirRef + '/authorization.md', home), saved.authorization_sha256);
    const publicCase = descriptor(options, saved, metadata, prefix);
    const manifest = resolvePrivate(publicCase.materials_manifest, home);
    await mkdir(dirname(manifest), { recursive: true, mode: 0o700 });
    try { await link(resolvePrivate(dirRef + '/intake.json', home), manifest); }
    catch (error) {
      if (error.code !== 'EEXIST') throw error;
      if (!isDeepStrictEqual(await maybeJson(manifest), saved)) fail('INTAKE_CASE_CONFLICT');
    }
    if (visible) {
      assertValid(caseSchema, visible);
      const comparable = { ...visible, core_metrics: null, expected_changes: null, resolved_profile_id: null, profile_tier: null };
      if (!isDeepStrictEqual(comparable, publicCase)) fail('INTAKE_CASE_CONFLICT');
      return visible;
    }
    await atomicWriteJson(path, publicCase);
    return publicCase;
  }, home);
}

function within(root, fragment) {
  const candidate = resolve(root, fragment), tail = relative(resolve(root), candidate);
  if (tail === '..' || tail.startsWith('..' + sep) || isAbsolute(tail)) targetError();
  return candidate;
}

async function fromSample(values) {
  const root = resolve(values['sample-root'] || sampleDirectory);
  const manifest = JSON.parse((await readFile(join(root, 'manifest.json'), 'utf8')).replace(/^\uFEFF/u, ''));
  const entry = manifest.cases.find(c => c.case_id === values['from-sample']);
  if (!entry || !entry.target_confirmation || entry.target_confirmation.status !== 'confirmed') targetError();
  const assets = resolve(values['sample-assets'] || root);
  const materials = [];
  for (const file of entry.files) {
    const candidates = [within(assets, file.path), within(assets, file.sha256)];
    let path;
    for (const item of candidates) {
      try { if ((await stat(item)).isFile()) { path = item; break; } }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
    }
    if (!path) fail('INTAKE_SAMPLE_ASSET_MISSING');
    materials.push({ role: file.upload_role, path, originalName: file.original_filename, sha256: file.sha256, bytes: file.bytes });
  }
  return { id: 'upd-' + safeId(entry.case_id), materials, market: entry.market, offering: entry.offering,
    sourceCutoff: entry.source_latest_cutoff, targetCutoff: entry.requested_target_cutoff,
    pendingPolicy: entry.market === 'szse' && entry.offering === 'private' ? 'szse_private' :
      entry.offering === 'ppn' ? 'ppn' : 'other',
    requirementsText: entry.title + '\n' + (entry.focus || '') + '\n',
    authorizationText: '批次：' + manifest.batch_id + '\n' + JSON.stringify(manifest.authorization) +
      '\n材料提供人：' + manifest.provided_by + '\n期间依据：' + entry.target_confirmation.record_path,
  };
}

const flags = [
  'case-id','case-dir','split','historical','gold','market','offering','source-market','source-offering','relation',
  'source-cutoff','target-cutoff','pending-policy','requirements','allowed-providers','provided-by','authorization',
  'cutoff-evidence','cutoff-evidence-file','scanned-pdf-pages','from-sample','sample-root','sample-assets',
];

export async function runIntake(args) {
  const options = Object.fromEntries(flags.map(flag => [flag, { type: 'string' }]));
  for (const key of ['financial','interim','notes','audit']) options[key] = { type: 'string', multiple: true };
  const { values: v } = parseArgs({ args, options });
  const materials = v.historical ? [{role: 'historical', path: v.historical}] : [];
  for (const [flag, role] of [['financial','financial'],['interim','interimFinancial'],['notes','notes'],['audit','audit']]) {
    for (const path of v[flag] || []) materials.push({ role, path });
  }
  const source = v['from-sample'] ? await fromSample(v) : {
    id: v['case-id'], materials, gold: v.gold, market: v.market, offering: v.offering,
    sourceCutoff: v['source-cutoff'], targetCutoff: v['target-cutoff'], requirements: v.requirements,
    pendingPolicy: v['pending-policy'] || 'other',
  };
  return registerCase({ ...source, caseDir: v['case-dir'], split: v.split || 'dev',
    relation: v.relation || 'same_issuer', sourceMarket: v['source-market'], sourceOffering: v['source-offering'],
    providedBy: v['provided-by'] || 'local-operator', authorization: v.authorization,
    providers: (v['allowed-providers'] || '').split(',').map(p => p.trim()).filter(Boolean),
    cutoffEvidence: v['cutoff-evidence-file'] ? await readFile(v['cutoff-evidence-file'], 'utf8') : v['cutoff-evidence'],
    scannedPdfPages: v['scanned-pdf-pages'] == null ? null : Number(v['scanned-pdf-pages']),
  });
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const result = await runIntake(process.argv.slice(2));
    process.stdout.write(JSON.stringify({ case_id: result.case_id, split: result.split,
      materials: result.materials.length, has_gold: Boolean(result.gold) }) + '\n');
  } catch (error) {
    const code = /^(?:INTAKE|EVAL|PRIVATE)_[A-Z_]+$/u.test(error.message) ? error.message : 'INTAKE_TARGET_INVALID';
    process.stderr.write(code + '\n');
    process.exitCode = 1;
  }
}
