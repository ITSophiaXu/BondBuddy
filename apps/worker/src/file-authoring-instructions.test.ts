import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { buildFileAuthoringInstructions, FILE_AUTHORING_INSTRUCTIONS_MAX_BYTES, FILE_AUTHORING_OUTPUT_LIMIT_RETRY, FileAuthoringInstructionsError, selectFileAuthoringDeliveryInstructions } from './file-authoring-instructions.js';

const errorCode = (code: FileAuthoringInstructionsError['code']) => (error: unknown) =>
  error instanceof FileAuthoringInstructionsError && error.code === code;

test('the actual trusted instructions fit in one bounded prompt with every byte preserved', async () => {
  const taskInstructions = selectFileAuthoringDeliveryInstructions(await readFile(new URL('../../../python/bondbuddy_file_authoring/task.md', import.meta.url), 'utf8'));
  const fixedEditInstructions = selectFileAuthoringDeliveryInstructions(await readFile(new URL('../../../python/bondbuddy_file_authoring/fixed-edit.md', import.meta.url), 'utf8'));
  const prompt = buildFileAuthoringInstructions({ taskInstructions, fixedEditInstructions, controlled: true,
    trustedPreamble: 'Synthetic trusted progress and input-lock preamble.', continuationInstructions: 'Synthetic authorized recovery instruction.' });
  for (const text of [taskInstructions, fixedEditInstructions]) {
    assert.ok(prompt.includes(text), 'the complete document is included without an excerpt or summary');
    assert.equal(prompt.indexOf(text), prompt.lastIndexOf(text), 'each complete document is supplied once');
  }
  assert.ok(Buffer.byteLength(prompt) <= FILE_AUTHORING_INSTRUCTIONS_MAX_BYTES);
});

test('direct-file authoring receives the complete task instructions without the unrelated controlled interface', () => {
  const taskInstructions = 'Complete direct-file task requirements.';
  const fixedEditInstructions = 'Controlled editing instructions that must not enter this prompt.';
  const prompt = buildFileAuthoringInstructions({ taskInstructions, fixedEditInstructions, controlled: false });
  assert.ok(prompt.includes(taskInstructions));
  assert.equal(prompt.includes(fixedEditInstructions), false);
  assert.equal(prompt.includes('BEGIN TRUSTED fixed-edit.md'), false);
});

test('whitespace, CRLF and non-ASCII instructions are preserved and optional trusted text is included in order', () => {
  const taskInstructions = '\r\n 完整要求\r\n\r\n';
  const fixedEditInstructions = '  完整接口\r\n';
  const trustedPreamble = '前置约束\r\n';
  const continuationInstructions = '\r\n已授权续跑约束  ';
  const prompt = buildFileAuthoringInstructions({ taskInstructions, fixedEditInstructions, controlled: true,
    trustedPreamble, continuationInstructions });
  assert.ok(prompt.startsWith(trustedPreamble));
  assert.ok(prompt.endsWith(continuationInstructions));
  assert.ok(prompt.includes(taskInstructions));
  assert.ok(prompt.includes(fixedEditInstructions));
  assert.ok(prompt.indexOf(taskInstructions) < prompt.indexOf(fixedEditInstructions));
});

test('small-step guidance is a retry instruction after an output limit, never part of an ordinary prompt', () => {
  // An always-on rule made agents work in many tiny turns: requests grew past the 2 MiB gateway cap
  // (Renqiu June whole 372-437 -> 710 requests, chapter c05 rejected), so it was withdrawn.
  for (const controlled of [true, false]) {
    const prompt = buildFileAuthoringInstructions({ taskInstructions: 'Chapter or whole-document task.', controlled,
      ...(controlled ? { fixedEditInstructions: 'Controlled interface.' } : {}) });
    assert.equal(prompt.includes(FILE_AUTHORING_OUTPUT_LIMIT_RETRY), false);
    assert.equal(/单次输出上限/.test(prompt), false);
  }
  const retry = buildFileAuthoringInstructions({ taskInstructions: 'Whole document.', controlled: false,
    continuationInstructions: FILE_AUTHORING_OUTPUT_LIMIT_RETRY });
  assert.ok(retry.endsWith(FILE_AUTHORING_OUTPUT_LIMIT_RETRY));
});

test('missing trusted requirements fail before execution instead of silently omitting an interface', () => {
  assert.throws(() => buildFileAuthoringInstructions({ taskInstructions: ' ', controlled: false }), errorCode('AUTHORING_INSTRUCTIONS_INVALID'));
  assert.throws(() => buildFileAuthoringInstructions({ taskInstructions: 'task', controlled: true }), errorCode('AUTHORING_INSTRUCTIONS_INVALID'));
  assert.throws(() => buildFileAuthoringInstructions({ taskInstructions: 'task', fixedEditInstructions: '\r\n', controlled: true }), errorCode('AUTHORING_INSTRUCTIONS_INVALID'));
});

test('the exact UTF-8 byte boundary is accepted and one additional byte is rejected without truncation', () => {
  const base = buildFileAuthoringInstructions({ taskInstructions: 'x', controlled: false });
  const taskBytes = FILE_AUTHORING_INSTRUCTIONS_MAX_BYTES - Buffer.byteLength(base) + 1;
  const taskInstructions = '中'.repeat(Math.floor(taskBytes / 3)) + 'x'.repeat(taskBytes % 3);
  const prompt = buildFileAuthoringInstructions({ taskInstructions, controlled: false });
  assert.equal(Buffer.byteLength(prompt), FILE_AUTHORING_INSTRUCTIONS_MAX_BYTES);
  assert.ok(prompt.includes(taskInstructions));
  assert.throws(() => buildFileAuthoringInstructions({ taskInstructions: taskInstructions + 'x', controlled: false }), error =>
    errorCode('AUTHORING_INSTRUCTIONS_TOO_LARGE')(error) && (error as FileAuthoringInstructionsError).byteLength === FILE_AUTHORING_INSTRUCTIONS_MAX_BYTES + 1);
});

test('the byte budget includes preamble, continuation and the complete controlled instructions', () => {
  for (const extra of [
    { trustedPreamble: 'x'.repeat(FILE_AUTHORING_INSTRUCTIONS_MAX_BYTES) },
    { continuationInstructions: 'x'.repeat(FILE_AUTHORING_INSTRUCTIONS_MAX_BYTES) },
    { controlled: true, fixedEditInstructions: 'x'.repeat(FILE_AUTHORING_INSTRUCTIONS_MAX_BYTES) },
  ]) {
    assert.throws(() => buildFileAuthoringInstructions({ taskInstructions: 'task', controlled: false, ...extra }), errorCode('AUTHORING_INSTRUCTIONS_TOO_LARGE'));
  }
});

test('actual single-revision templates preserve independent-check and anti-forgery requirements without old pair instructions',async()=>{
  const guard='质量检查由 worker 独立执行；不能修改检查输入、删除失败证据或把未执行的内容、事实与兼容性检查写成通过。';
  const selected:string[]=[];
  for(const name of ['task.md','fixed-edit.md','direct-task.md']){
    const source=await readFile(new URL('../../../python/bondbuddy_file_authoring/'+name,import.meta.url),'utf8');
    const single=selectFileAuthoringDeliveryInstructions(source,'generated_revision_v1');selected.push(single);
    assert.ok(single.includes(guard),name+' retains the complete anti-forgery sentence');
    assert.doesNotMatch(single,/clean\.docx|清洁版为|生成两个文件|修订和清洁版|“清洁版 Word”/u);
    assert.doesNotMatch(single,/BB_DELIVERY:/);
    const legacy=selectFileAuthoringDeliveryInstructions(source);
    if(name!=='direct-task.md')assert.match(legacy,/清洁版|clean\.docx/u);
  }
  const prompt=buildFileAuthoringInstructions({taskInstructions:selected[0],fixedEditInstructions:selected[1],controlled:true});
  assert.ok(prompt.includes(guard));assert.doesNotMatch(prompt,/clean\.docx|清洁版为/u);
});

test('delivery selection keeps common and selected CRLF bytes and rejects invalid block structure',()=>{
  const source='common before\r\n<!-- BB_DELIVERY:revision-only -->\r\nsingle; keep entire safety sentence.\r\n<!-- BB_DELIVERY:end -->\r\n<!-- BB_DELIVERY:legacy-pair -->\r\npair\r\n<!-- BB_DELIVERY:end -->\r\ncommon after';
  assert.equal(selectFileAuthoringDeliveryInstructions(source,'generated_revision_v1'),'common before\r\nsingle; keep entire safety sentence.\r\ncommon after');
  assert.equal(selectFileAuthoringDeliveryInstructions(source),'common before\r\npair\r\ncommon after');
  for(const invalid of [source+'\n<!-- BB_DELIVERY:unknown -->',source+'\n<!-- BB_DELIVERY:end -->',source.replace('<!-- BB_DELIVERY:end -->','<!-- BB_DELIVERY:revision-only -->'),source.slice(0,source.indexOf('<!-- BB_DELIVERY:legacy-pair -->'))])
    assert.throws(()=>selectFileAuthoringDeliveryInstructions(invalid,'generated_revision_v1'),errorCode('AUTHORING_INSTRUCTIONS_INVALID'));
  assert.throws(()=>selectFileAuthoringDeliveryInstructions(source,'unknown-policy'),errorCode('AUTHORING_INSTRUCTIONS_INVALID'));
});
