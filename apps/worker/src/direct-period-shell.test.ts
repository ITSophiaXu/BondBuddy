import assert from 'node:assert/strict';
import test from 'node:test';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { join, delimiter } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { buildCodexArgs, loadCodexAdapterConfig } from './codex-adapter.js';

test('direct model shell applies its period-window policy to a real prepared batch CLI', async t => {
  const root = await mkdtemp(join(tmpdir(), 'bb-period-shell-'));
  t.after(() => rm(root, {recursive:true, force:true}));
  const modules = fileURLToPath(new URL('../../../python/', import.meta.url));
  const python = process.env.BONDBUDDY_WORD_PYTHON ?? 'python3';
  const config = loadCodexAdapterConfig({});
  const old = process.env.BB_DIRECT_PERIOD_WINDOW;
  t.after(() => {
    if (old === undefined) delete process.env.BB_DIRECT_PERIOD_WINDOW;
    else process.env.BB_DIRECT_PERIOD_WINDOW = old;
  });
  execFileSync(python, ['-B','-c', [
    'import sys',
    'from pathlib import Path',
    'from test_period_window import PeriodWindowTests, JUNE',
    'from bondbuddy_file_authoring.direct_prepare import save',
    'f=PeriodWindowTests(); f.root=Path(sys.argv[1])',
    'f.work(["2024-12-31","2025-06-30"],["2024-12-31","2025-09-30"])',
    'save(f.root/"scratch/edit-plan.json",{"version":"direct-batch-v1","operations":[{"location":"docx/p/1","old":JUNE,"new":"","delete_reason":{"kind":"period_window"}}]})',
  ].join('\n'),root],{env:{...process.env,PYTHONPATH:[modules,join(modules,'tests')].join(delimiter)}});
  for (const [direct, requested, expected] of [
    [true,undefined,undefined], [true,'',undefined],
    [true,'v16','v16'], [true,'moved_out','moved_out'], [true,'unrecognized','moved_out'], [false,'v16',undefined],
  ] as const) {
    if (requested === undefined) delete process.env.BB_DIRECT_PERIOD_WINDOW;
    else process.env.BB_DIRECT_PERIOD_WINDOW = requested;
    const args = buildCodexArgs(config,{cwd:root,schemaFile:null,ephemeral:true,resumeThreadId:null,fileAuthoring:true,directDocx:direct});
    assert.ok(args.includes('shell_environment_policy.inherit="none"'));
    const policy = args.find(arg => arg.startsWith('shell_environment_policy.set='));
    assert.ok(policy);
    const shell = JSON.parse(execFileSync(python,['-c',
      'import json,sys,tomllib; print(json.dumps(tomllib.loads(sys.argv[1])["shell_environment_policy"]["set"]))',policy],{encoding:'utf8'})) as NodeJS.ProcessEnv;
    // The test runner supplies the repository's Python package in place of its image path /app/python.
    const result = spawnSync(python,['-B','-m','bondbuddy_file_authoring.direct_batch','apply','--dry-run'],{
      cwd:root,env:{...shell,PYTHONPATH:modules},encoding:'utf8',
    });
    const output = JSON.parse(result.stdout);
    assert.equal(result.status,expected === 'v16' ? 0 : 1, JSON.stringify(output));
    if (expected !== 'v16') assert.equal(output.errors[0].code,'DELETE_PERIOD_STILL_IN_WINDOW');
    assert.equal(shell.BB_DIRECT_PERIOD_WINDOW,expected);
  }
});
