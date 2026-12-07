import assert from 'node:assert/strict';
import test from 'node:test';
import {codexConfigOverrides, loadCodexAdapterConfig} from './codex-adapter.js';

test('direct reasoning effort defaults to the existing settings, validates overrides and leaves other calls alone', () => {
  const base = {BB_CODEX_REASONING_EFFORT:'medium'};
  const options = (effort?:string, direct=true) => codexConfigOverrides(loadCodexAdapterConfig(
    {...base, ...(effort===undefined?{}:{BB_DIRECT_REASONING_EFFORT:effort})}), true, false, direct);
  assert.deepEqual(options(),options(''));
  assert.deepEqual(options('high'),options().map(v=>v==='model_reasoning_effort="medium"'?'model_reasoning_effort="high"':v));
  assert.deepEqual(options('high',false),options(undefined,false));
  assert.throws(()=>options('unknown'),/MODEL_ADAPTER_CONFIG_INVALID/);
});
