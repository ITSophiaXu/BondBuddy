import { randomUUID } from 'node:crypto';
import { link, mkdir, readFile, readdir, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { atomicWriteJson, caseDirectory, withCaseLock } from '../lib/case-store.mjs';
import { hashFile, sha256 } from '../lib/hash.mjs';
import { evalHome, resolvePrivate, safeId } from '../lib/paths.mjs';
import { assertValid, loadSchema } from '../lib/schema.mjs';

async function readCase(caseDir, id) {
  const record = JSON.parse(await readFile(join(caseDir, id + '.json'), 'utf8'));
  if (record.case_id !== id) throw new Error('EVAL_CASE_ID_MISMATCH');
  return assertValid(loadSchema('eval-case-v1'), record);
}

function splitPrefix(record) {
  return record.split === 'holdout' ? 'holdout/' : '';
}

async function existingDigest(path) {
  try { return await hashFile(path); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}

// Publish only complete files. Immutable versions also survive a crash between data
// publication and the registry update, so a retry can finish the same version.
async function publish(path, content, immutable) {
  const tmp = join(dirname(path), '.tmp-' + randomUUID());
  try {
    await writeFile(tmp, content, { flag: 'wx', mode: 0o600 });
    if (!immutable) {
      await rename(tmp, path);
      return;
    }
    try { await link(tmp, path); }
    catch (error) {
      if (error.code !== 'EEXIST') throw error;
      if (await hashFile(path) !== sha256(content)) throw new Error('EXPECT_FROZEN_TAMPERED');
    }
  } finally { await rm(tmp, { force: true }); }
}

function checkInputs(record, expected) {
  const expectedSources = expected.sources;
  const financial = record.materials.filter(m => m.role !== 'historical').map(m => m.sha256).sort();
  const cutoff = record.inputs.target.reporting_cutoff;
  if (record.case_id !== expected.case_id || cutoff !== expected.target.stock ||
      cutoff !== expected.target.flow.end || cutoff.slice(0, 4) + '-01-01' !== expected.target.flow.start ||
      (record.gold?.sha256 ?? null) !== expectedSources.gold_sha256 ||
      record.materials.find(m => m.role === 'historical')?.sha256 !== expectedSources.historical_sha256 ||
      JSON.stringify(financial) !== JSON.stringify(expectedSources.financial_sha256)) {
    throw new Error('EXPECT_CASE_CHANGED');
  }
}

async function checkRegistration(record, home) {
  const wanted = 'private://' + splitPrefix(record) + 'manifests/' + record.case_id + '.json';
  if (record.materials_manifest !== wanted) throw new Error('EXPECT_CASE_CHANGED');
  const registration = JSON.parse(await readFile(resolvePrivate(wanted, home), 'utf8'));
  const target = record.inputs.target;
  const byRole = materials => materials.map(m => m.role + '/' + m.sha256).sort().join('\n');
  if (registration.case_id !== record.case_id || registration.split !== record.split ||
      registration.relation !== record.tags.relation || registration.cutoff?.value !== target.reporting_cutoff ||
      registration.target_tags?.market !== target.market || registration.target_tags?.offering !== target.offering ||
      record.tags.market !== target.market || record.tags.offering !== target.offering ||
      (registration.gold?.sha256 ?? null) !== (record.gold?.sha256 ?? null) ||
      byRole(registration.materials) !== byRole(record.materials)) {
    throw new Error('EXPECT_CASE_CHANGED');
  }
}

export async function storeExpected(caseDir, id, home, payload, freeze) {
  const { expected, deviations } = payload;
  assertValid(loadSchema('expected-changes-v1'), expected);
  if (!Array.isArray(deviations)) throw new Error('EXPECT_EVIDENCE_INVALID');
  const { aligned, historical_paragraphs: total, rate, accepted_low_reason: reason } = expected.alignment;
  if (aligned > total || rate !== (total ? aligned / total : 0)) throw new Error('EXPECT_ALIGNMENT_INVALID');
  if (freeze && rate < 0.90 && !reason?.trim()) {
    throw new Error('EXPECT_ALIGNMENT_LOW');
  }
  const content = Buffer.from(JSON.stringify(expected, null, 2) + '\n');
  const evidence = Buffer.from(deviations.map(entry => JSON.stringify(entry) + '\n').join(''));
  const digest = sha256(content);
  return withCaseLock(caseDir, id, async () => {
    const record = await readCase(caseDir, id);
    checkInputs(record, expected);
    await checkRegistration(record, home);
    const prefix = 'private://' + splitPrefix(record) + 'expect/' + id + '/';
    const pathFor = filename => resolvePrivate(prefix + filename, home);
    const dir = dirname(pathFor('expected-draft.json'));
    await mkdir(dir, { recursive: true, mode: 0o700 });
    if (!freeze) {
      // The changing draft name is the commit point. Its digest selects the matching
      // evidence even if a writer stops immediately before replacing the draft.
      const evidenceName = 'expected-draft-' + digest + '.gold-deviations.jsonl';
      await publish(pathFor(evidenceName), evidence, true);
      await publish(pathFor('expected-draft.json'), content, false);
      return { case_id: id, status: 'draft', ref: prefix + 'expected-draft.json', sha256: digest };
    }
    const current = record.expected_changes;
    let activeVersion = 0;
    if (current) {
      if (!current.ref.startsWith(prefix)) throw new Error('EXPECT_FROZEN_TAMPERED');
      const match = /^expected-v([1-9][0-9]*)\.json$/u.exec(current.ref.slice(prefix.length));
      if (!match || await existingDigest(resolvePrivate(current.ref, home)) !== current.sha256) {
        throw new Error('EXPECT_FROZEN_TAMPERED');
      }
      activeVersion = Number(match[1]);
      if (current.sha256 === digest) {
        await publish(pathFor('expected-v' + activeVersion + '.gold-deviations.jsonl'), evidence, true);
        return { case_id: id, status: 'frozen', ...current };
      }
    }
    let last = activeVersion;
    for (const candidate of await readdir(dir)) {
      const version = /^expected-v([1-9][0-9]*)\.(?:json|gold-deviations\.jsonl)$/u.exec(candidate);
      if (version) last = Math.max(last, Number(version[1]));
    }
    let version = last + 1;
    if (last > activeVersion) {
      const prior = await existingDigest(pathFor('expected-v' + last + '.json'));
      const priorEvidence = await existingDigest(pathFor('expected-v' + last + '.gold-deviations.jsonl'));
      if ((!prior || prior === digest) && (!priorEvidence || priorEvidence === sha256(evidence))) version = last;
    }
    const stem = 'expected-v' + version;
    await publish(pathFor(stem + '.gold-deviations.jsonl'), evidence, true);
    await publish(pathFor(stem + '.json'), content, true);
    const pointer = { ref: prefix + stem + '.json', sha256: digest, extractor_version: expected.extractor_version,
      alignment_rate: expected.alignment.rate, frozen_at: new Date().toISOString() };
    const updated = assertValid(loadSchema('eval-case-v1'), { ...record, expected_changes: pointer });
    await atomicWriteJson(join(caseDir, id + '.json'), updated);
    return { case_id: id, status: 'frozen', ...pointer };
  }, home);
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const { values } = parseArgs({ options: {
      mode: { type: 'string' }, 'case': { type: 'string' }, 'case-dir': { type: 'string' }, home: { type: 'string' },
    } });
    const caseDir = caseDirectory(values['case-dir']), home = evalHome(values.home), id = safeId(values.case);
    if (!['freeze', 'draft'].includes(values.mode)) throw new Error('EXPECT_STORE_MODE_INVALID');
    const chunks = [];
    for await (const chunk of process.stdin) chunks.push(chunk);
    const payload = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    const result = await storeExpected(caseDir, id, home, payload, values.mode === 'freeze');
    process.stdout.write(JSON.stringify(result) + '\n');
  } catch (error) {
    const message = error.message.split(' ', 1)[0];
    process.stderr.write((/^(?:EVAL|EXPECT|PRIVATE)_[A-Z_]+$/u.test(message) ? message : 'EXPECT_STORE_FAILED') + '\n');
    process.exitCode = 1;
  }
}
