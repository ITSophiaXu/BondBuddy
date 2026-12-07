import assert from 'node:assert/strict';
import test from 'node:test';
import {mkdtemp,mkdir,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {directCommandCategory,DirectCommandMetrics} from './direct-command-metrics.js';

test('command classes reflect executed commands and exclude snippets in heredocs',()=>{
  const cases:Record<string,string>={
    'python direct_batch.py read --next-batch':'bb_read:next_batch',
    'python -B direct_batch.py read --table t20':'bb_read:table',
    'python -m bondbuddy_file_authoring.direct_batch --root . read --material m1':'bb_read:material',
    'cat /tmp/work':'raw_read', 'python -c "open(\'input.json\').read()"':'raw_read',
    'python direct_batch.py --help':'bb_help','python direct_batch.py apply --dry-run':'bb_dry_run',
    "cat <<'EOF'\npython direct_batch.py apply\nEOF":'raw_read','echo "python direct_batch.py apply"':'other'};
  for(const [cmd,category] of Object.entries(cases))assert.equal(directCommandCategory(cmd),category,cmd);
});

test('disk read counters survive process recovery and clear after a later worklist commit',async t=>{
  const root=await mkdtemp(join(tmpdir(),'bb-counter-test-'));
  t.after(()=>rm(root,{recursive:true,force:true}));
  const scratch=join(root,'scratch');
  await mkdir(scratch);
  const counters=join(scratch,'.metrics.json');
  const first=new DirectCommandMetrics(root);
  first.record({type:'command_execution',command:'cat input.json',exit_code:0},32,'2032-01-01T00:00:00Z');
  await first.flushed();
  const next=new DirectCommandMetrics(root);
  next.record({type:'command_execution',command:'python direct_batch.py read --item I1',exit_code:0},40,'2032-01-01T00:01:00Z');
  await next.flushed();
  assert.equal(JSON.parse(await readFile(counters,'utf8')).raw_reads,1);
  await writeFile(join(scratch,'worklist-state.json'),JSON.stringify({last_commit_at:'2032-01-01T00:02:00Z'}));
  const later=new DirectCommandMetrics(root);
  later.record({type:'command_execution',command:'head input.json',exit_code:0},12,'2032-01-01T00:03:00Z');
  await later.flushed();
  const state=JSON.parse(await readFile(counters,'utf8'));
  assert.equal(state.raw_reads,1);
  assert.equal(state.bb_reads,0);
});

test('each compaction starts a new window; dry-run ends the recovery interval',()=>{
  const m=new DirectCommandMetrics(undefined,'2032-03-01T00:00:00Z');
  const record=(command:string,exit_code:number,bytes:number)=>m.record({type:'command_execution',command,exit_code},bytes);
  record('python direct_batch.py read --item I1',0,10);
  m.compact(750,'2032-03-01T00:01:00Z');
  record('python direct_batch.py status --card',0,100);
  record('python direct_batch.py apply --dry-run',0,112);
  record('python direct_batch.py apply',1,76);
  record('python direct_batch.py decide',0,50);
  const [,r]=m.snapshot('2032-03-01T00:02:00Z');
  assert.equal(m.windows[0]?.compaction_ms,750);
  assert.equal(r!.successful_commits,1);
  assert.equal(r!.recovery_commands,1);
  assert.equal(r!.recovery_bytes,100);
  assert.deepEqual(r!.commands.map(x=>x.window),[2,2,2,2]);
  assert.ok(!JSON.stringify(r).includes('direct_batch'));
});
