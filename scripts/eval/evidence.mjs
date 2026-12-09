import { spawnSync } from 'node:child_process';
import { access, readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { caseDirectory, evalPython, withCaseLock } from './lib/case-store.mjs';
import { hashFile } from './lib/hash.mjs';
import { evalHome, resolvePrivate, safeId } from './lib/paths.mjs';
import { assertValid, loadSchema } from './lib/schema.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const json = async path => JSON.parse(await readFile(path, 'utf8'));

async function checked(path, digest) {
  if (await hashFile(path) !== digest) throw new Error('EVIDENCE_SOURCE_TAMPERED');
  return path;
}

async function main() {
  const { values } = parseArgs({ options: {
    case: { type: 'string' }, 'case-dir': { type: 'string' }, home: { type: 'string' },
    docx: { type: 'string' }, rows: { type: 'string' }, changes: { type: 'string' }, 'fixed-ledger': { type: 'string' },
    destination: { type: 'string' }, 'previous-ledger': { type: 'string' },
  } });
  const id = safeId(values.case);
  if (Boolean(values.docx) !== Boolean(values.changes)) throw new Error('EVIDENCE_OUTPUT_AND_CHANGES_REQUIRED');
  const registry = caseDirectory(values['case-dir']);
  const home = evalHome(values.home);
  const descriptor = assertValid(loadSchema('eval-case-v1'), await json(join(registry, id + '.json')));
  if (descriptor.case_id !== id || !descriptor.expected_changes || !descriptor.gold) {
    throw new Error('EVIDENCE_REGISTERED_RULER_REQUIRED');
  }
  const prefix = 'private://' + (descriptor.split === 'holdout' ? 'holdout/' : '');
  const privatePath = tail => resolvePrivate(prefix + tail, home);
  const expected = descriptor.expected_changes;
  const expectedPath = await checked(resolvePrivate(expected.ref, home), expected.sha256);
  const ruler = await json(expectedPath);
  const manifest = await json(resolvePrivate(descriptor.materials_manifest, home));
  const signatures = items => JSON.stringify(items.map(x => [x.role, x.sha256]).sort());
  const historical = descriptor.materials.filter(x => x.role === 'historical');
  const financial = descriptor.materials.filter(x => x.role !== 'historical');
  if (historical.length !== 1 || manifest.case_id !== id || ruler.case_id !== id ||
      manifest.split !== descriptor.split || manifest.gold?.sha256 !== descriptor.gold.sha256 ||
      signatures(descriptor.materials) !== signatures(manifest.materials) ||
      ruler.sources.historical_sha256 !== historical[0].sha256 || ruler.sources.gold_sha256 !== descriptor.gold.sha256 ||
      JSON.stringify([...ruler.sources.financial_sha256].sort()) !== JSON.stringify(financial.map(x => x.sha256).sort())) {
    throw new Error('EVIDENCE_REGISTERED_INPUT_MISMATCH');
  }
  const material = async x => ({...x, path: await checked(privatePath('materials/' + x.sha256), x.sha256)});
  const core = descriptor.core_metrics?.status === 'frozen' ? descriptor.core_metrics : null;
  let fixedPath = values['fixed-ledger'] ? resolve(values['fixed-ledger']) : privatePath('source-evidence/' + id + '/fixed-positions.json');
  if (!values['fixed-ledger']) {
    try { await access(fixedPath); } catch (error) { if (error.code !== 'ENOENT') throw error; fixedPath = null; }
  }
  const job = {
    case_id: id, expected_sha256: expected.sha256, expected_path: expectedPath,
    historical_path: (await material(historical[0])).path,
    gold_path: await checked(privatePath('cases/' + id + '/gold/updated.docx'), descriptor.gold.sha256),
    core_path: core ? await checked(resolvePrivate(core.ref, home), core.sha256) : null,
    materials: await Promise.all(financial.map(material)), source_directory: privatePath('source-evidence/' + id),
    input_path: values.rows ? resolve(values.rows) : null, changes_path: values.changes ? resolve(values.changes) : null,
    output_docx: values.docx ? resolve(values.docx) : null,
    decision_path: privatePath('ignore/' + id + '.jsonl'),
    fixed_path: fixedPath, previous_ledger: values['previous-ledger'] ? resolve(values['previous-ledger']) : null,
    directory: privatePath(values.destination ? 'evidence/' + safeId(values.destination) : 'evidence'),
  };
  await withCaseLock(registry, id, async () => {
    const child = spawnSync(evalPython(), ['-B', '-m', 'scripts.eval.evidence.build'], {
      cwd: root, env: {...process.env, PYTHONUTF8: '1'}, input: JSON.stringify(job), encoding: 'utf8', windowsHide: true,
    });
    if (child.error) throw child.error;
    if (child.status !== 0) throw new Error(child.stderr.trim() || 'EVIDENCE_BUILD_FAILED');
    process.stdout.write(child.stdout);
  }, home);
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
