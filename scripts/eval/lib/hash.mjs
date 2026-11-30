import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';

export function sha256(data) {
  return createHash('sha256').update(data).digest('hex');
}

export async function hashFile(file) {
  const digest = createHash('sha256');
  for await (const chunk of createReadStream(file)) digest.update(chunk);
  return digest.digest('hex');
}

export async function sealOutputs(files) {
  const sealed = {};
  for (const role of Object.keys(files).sort()) sealed[role] = await hashFile(files[role]);
  return sealed;
}

export async function verifySeal(files, seal) {
  const roles = Object.keys(files).sort();
  if (!seal || roles.length === 0 || JSON.stringify(roles) !== JSON.stringify(Object.keys(seal).sort())) {
    throw new Error('RUN_OUTPUT_TAMPERED');
  }
  for (const role of roles) {
    let actual;
    try { actual = await hashFile(files[role]); } catch { throw new Error('RUN_OUTPUT_TAMPERED'); }
    if (actual !== seal[role]) throw new Error('RUN_OUTPUT_TAMPERED');
  }
}
