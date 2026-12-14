import { execFile } from 'node:child_process';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { digest } from '@bondbuddy/api/data';
import { FORMAT_JSON_MAX } from './file-authoring-format.js';
import {writeSharedBinding,type PreparedWorkspace} from './file-authoring-workspace.js';

const repo = resolve(fileURLToPath(import.meta.url), '../../../..');
export type WordQualityReport = {
  version: 'word-quality-v1'; status: 'passed' | 'failed';
  issues: unknown[]; metrics: Record<string, unknown>; limitations: unknown[];
};
export type WordQualityInput = {
  data: Record<string, unknown>; tracked: Buffer; clean?: Buffer;
  baseline?: Buffer; originalPdf?: Buffer; operations?: Buffer; signal?: AbortSignal; workspace?:PreparedWorkspace;
};

export function parseWordQualityReport(stdout:string,rejected:boolean):WordQualityReport{
  let report:WordQualityReport;
  try{report=JSON.parse(stdout);}catch{throw Error('WORD_QUALITY_REPORT_INVALID');}
  if(!report || typeof report!=='object' || report.version!=='word-quality-v1' || !['passed','failed'].includes(report.status)
    || rejected!==(report.status==='failed') || !Array.isArray(report.issues)
    || (report.status==='passed' && report.issues.length!==0)
    || !report.metrics || typeof report.metrics!=='object' || Array.isArray(report.metrics) || !Array.isArray(report.limitations))
    throw Error('WORD_QUALITY_REPORT_INVALID');
  return report;
}

/** Execute only the installed checker on host-selected files after the model exits. */
export async function verifyWordQuality(input: WordQualityInput): Promise<WordQualityReport> {
  const workspace=input.workspace;
  const root = await mkdtemp(join(workspace?join(workspace.root,'host/validation'):tmpdir(), 'bb-word-quality-'));
  try {
    const pin=workspace&&JSON.parse(workspace.inputs.lockedInput.toString('utf8'));
    const sharedName:string|undefined=pin?.baseline_path??undefined;
    const sharedDocx=sharedName&&pin.baseline_sha256?sharedName:undefined;
    const sharedPdf=sharedName&&pin.original_pdf_sha256?sharedName:undefined;
    if(sharedName){
      const bytes=sharedDocx?input.baseline:input.originalPdf;
      if(!bytes||!/^materials\/m\d+\.[a-z0-9]+$/.test(sharedName)||workspace!.inputs.hashes.get(sharedName)!==digest(bytes))
        throw Error('INPUT_REVISION_CONFLICT');
    }
    await writeFile(join(root, 'tracked.docx'), input.tracked);
    if(input.clean)await writeFile(join(root, 'clean.docx'), input.clean);
    if (input.baseline&&!sharedDocx) await writeFile(join(root, 'baseline.docx'), input.baseline);
    if (input.originalPdf&&!sharedPdf) await writeFile(join(root, 'original-source.pdf'), input.originalPdf);
    if (input.operations) await writeFile(join(root, 'operations.json'), input.operations);
    // No model-supplied path survives onto the host filesystem.
    const data = { ...input.data,
      baseline_path: sharedDocx??(input.baseline ? 'baseline.docx' : null),
      baseline_sha256: input.baseline ? digest(input.baseline) : null,
      original_pdf_path: sharedPdf??(input.originalPdf ? 'original-source.pdf' : null),
      original_pdf_sha256: input.originalPdf ? digest(input.originalPdf) : null,
      materials: sharedName ? [{path:sharedName,sha256:workspace!.inputs.hashes.get(sharedName)}] :
        input.baseline ? [{ path: 'baseline.docx', sha256: digest(input.baseline) }] : [],
      operations_path: input.operations ? 'operations.json' : null,
      output: { tracked: 'tracked.docx', ...(input.clean?{clean:'clean.docx'}:{}), ...(input.baseline ? { baseline: sharedDocx??'baseline.docx' } : {}) } };
    const locked=Buffer.from(JSON.stringify(data));
    await writeFile(join(root, 'input.json'), locked);
    if(sharedName)await writeSharedBinding(root,locked,workspace!.inputs.hashes);
    let stdout: string;
    let rejected = false;
    try {
      ({ stdout } = await promisify(execFile)(process.env.BONDBUDDY_WORD_PYTHON ?? process.env.BONDBUDDY_TEST_PYTHON ?? 'python3',
        ['-B', '-s', '-m', 'bondbuddy_file_authoring.quality', '--input', join(root, 'input.json')],
        { cwd: repo, env: { ...process.env, PYTHONPATH: join(repo, 'python'), PYTHONIOENCODING: 'utf-8' },
          timeout: 300000, maxBuffer: FORMAT_JSON_MAX, signal: input.signal }));
    } catch (error) {
      if (input.signal?.aborted) throw error;
      const e = error as { code?: number | string; stdout?: string; stderr?: string };
      if (e.code !== 1 || !/"error"\s*:\s*"WORD_QUALITY_REJECTED"/.test(e.stderr ?? '')) throw error;
      stdout = e.stdout ?? ''; rejected = true;
    }
    return parseWordQualityReport(stdout,rejected);
  } finally { await rm(root, { recursive: true, force: true }); }
}
