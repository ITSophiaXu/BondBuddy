import assert from 'node:assert/strict';
import test from 'node:test';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {mkdtemp,readFile,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {qaPdfEvidence} from './project-qa-pdf.js';
import {qaHasGroundedCitations} from './project-qa-stage.js';
import {projectFilesRoot} from './project-file-tools.js';
import type {QaAnswer} from '@bondbuddy/contracts';

test('real scanned PDF -> local OCR -> exact QA citation -> editable Word; no model/network',{skip:!process.env.BONDBUDDY_TEST_PYTHON,timeout:180000},async()=>{
 const dir=await mkdtemp(join(tmpdir(),'bb-qa-scan-flow-')),cache=new Map<string,Buffer>();
 const run=async(args:string[])=>promisify(execFile)(process.env.BONDBUDDY_TEST_PYTHON!,['-B',...args],{cwd:projectFilesRoot,env:{...process.env,PYTHONPATH:join(projectFilesRoot,'python'),PYTHONDONTWRITEBYTECODE:'1'},timeout:120000});
 const source=join(dir,'scan.pdf');
 try{
  await run(['-c',`import sys;sys.path.insert(0,'python/tests');from test_qa_pdf import scanned;from pathlib import Path;from docx import Document;scanned(Path(sys.argv[1]));d=Document();d.add_paragraph('1. Please describe the funding amount.');d.save(sys.argv[2])`,source,join(dir,'questions.docx')]);
  const original=await readFile(source),hash=createHash('sha256').update(original).digest('hex');
  const snapshot=await qaPdfEvidence({source,sha256:hash,prefix:'synthetic-owner/run/',env:{BB_QA_DEEPSEEK_OCR_ENABLED:'0'},
   blobs:{put:async(k,b)=>{cache.set(k,Buffer.from(b));},getIfExistsBounded:async k=>cache.get(k)??null},
   python:async args=>{await run(['-m','bondbuddy_file_authoring.qa_pdf',...args]);}});
  const amount=snapshot.spans.find(s=>s.text.includes('125.50'));assert.ok(amount);assert.match(amount.location,/第 1 页/);
  await run(['-m','bondbuddy_file_authoring.project_qa','prepare',join(dir,'questions.docx'),join(dir,'prepared.docx'),join(dir,'prepared.json')]);
  const prepared=JSON.parse(await readFile(join(dir,'prepared.json'),'utf8'));
  const answer:QaAnswer={question_id:prepared.questions[0].id,status:'draft',answer:'The funding amount is 125.50 million.',citations:[{asset_index:0,span_id:amount.id,quote:amount.text}],missing_materials:[],case_ids:[],approach:''};
  const evidence=[{filename:'synthetic-scan.pdf',snapshot}];assert.ok(qaHasGroundedCitations(answer,evidence));
  assert.equal(qaHasGroundedCitations({...answer,citations:[{...answer.citations[0],quote:'999.99 million'}]},evidence),false);
  await writeFile(join(dir,'fill.json'),JSON.stringify({source_sha256:createHash('sha256').update(await readFile(join(dir,'prepared.docx'))).digest('hex'),questions:prepared.questions,answers:[answer],evidence,cases:[],warnings:snapshot.warnings}));
  await run(['-m','bondbuddy_file_authoring.project_qa','fill',join(dir,'prepared.docx'),join(dir,'fill.json'),join(dir,'answer.docx')]);
  const check=await run(['-c',`import sys;from docx import Document;print(*[p.text for p in Document(sys.argv[1]).paragraphs],sep=chr(10))`,join(dir,'answer.docx')]);
  assert.match(check.stdout,/125\.50/);assert.deepEqual(await readFile(source),original);
 }finally{await rm(dir,{recursive:true,force:true});}
});
