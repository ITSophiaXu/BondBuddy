import { readdir, readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { caseDirectory } from './lib/case-store.mjs';
import { assertValid, loadSchema } from './lib/schema.mjs';

export async function listCases(caseDir = caseDirectory(), split) {
  if (split && !['dev', 'holdout'].includes(split)) throw new Error('EVAL_SPLIT_INVALID');
  let names;
  try { names = await readdir(caseDir, { withFileTypes: true }); }
  catch (error) { if (error.code === 'ENOENT') return []; throw error; }
  const rows = [];
  for (const name of names.filter(entry => entry.isFile() && entry.name.endsWith('.json')).map(entry => entry.name).sort()) {
    const value = assertValid(loadSchema('eval-case-v1'), JSON.parse(await readFile(join(caseDir, name), 'utf8')));
    if (value.case_id + '.json' !== name) throw new Error('EVAL_CASE_ID_MISMATCH');
    if (!split || value.split === split) rows.push({ case_id: value.case_id, split: value.split,
      target_cutoff: value.inputs.target.reporting_cutoff, materials: value.materials.length,
      has_gold: Boolean(value.gold), has_expected_changes: Boolean(value.expected_changes),
      core_status: value.core_metrics?.status || null });
  }
  return rows;
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const { values } = parseArgs({ options: { 'case-dir': { type: 'string' }, split: { type: 'string' } } });
    process.stdout.write(JSON.stringify(await listCases(caseDirectory(values['case-dir']), values.split), null, 2) + '\n');
  } catch (error) {
    process.stderr.write((/^EVAL_[A-Z_]+$/u.test(error.message) ? error.message : 'EVAL_CASE_LIST_INVALID') + '\n');
    process.exitCode = 1;
  }
}
