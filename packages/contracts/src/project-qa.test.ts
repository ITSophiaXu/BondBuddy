import test from 'node:test';
import assert from 'node:assert/strict';
import {qaProspectusIssue,qaCoreDocumentIssue,qaCoreUploadIssue} from './project-qa.js';
import type {ProjectFileAsset,ProjectFileSource} from './project-file-workspace.js';
const asset:ProjectFileAsset={kind:'material',pin:{source_project_id:'p',material_id:'m',material_version:1,sha256:'a'.repeat(64)}};
const prospectus:ProjectFileSource={project_id:'p',version_id:'v',selection_revision:1,sequence:1,filename:'募集说明书.docx',asset};
test('answer requires adopted prospectus, exact selected version, distinct from questions',()=>{
 assert.match(qaProspectusIssue(null,[asset])!,/募集说明书/);
 assert.match(qaProspectusIssue(prospectus,[])!,/尚未选入/);
 assert.match(qaProspectusIssue(prospectus,[asset],asset)!,/不能同时/);
 assert.ok(qaProspectusIssue(prospectus,[{...asset,pin:{...asset.pin,material_version:2}}]));
 assert.equal(qaProspectusIssue(prospectus,[structuredClone(asset)]),null);
});

test('QA core documents require DOCX names and verified DOCX media, including saved selections',()=>{
 for(const kind of ['source','prospectus'] as const){
  for(const name of ['file.pdf','file.PDF','file.doc','file.xls','file.xlsx'])assert.match(qaCoreDocumentIssue(name,kind)!,/仅支持 Word（.docx）/);
  assert.equal(qaCoreDocumentIssue('中文.DOCX',kind),null);
  assert.match(qaCoreDocumentIssue('renamed.docx',kind,'application/pdf')!,/请勿仅修改/);
 }
 assert.match(qaProspectusIssue({...prospectus,filename:'旧募集书.pdf'},[asset])!,/PDF.*转换为 .docx/);
});

test('QA accepts matching DOC ingress while saved answer inputs still require DOCX',()=>{
 for(const kind of ['source','prospectus'] as const){
  assert.equal(qaCoreUploadIssue('original.DOC',kind,'application/msword'),null);
  assert.equal(qaCoreUploadIssue('converted.docx',kind,'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),null);
  assert.ok(qaCoreUploadIssue('renamed.docx',kind,'application/msword'));
  assert.ok(qaCoreUploadIssue('original.doc',kind,'application/pdf'));
  for(const name of ['file.pdf','file.xls','file.xlsx'])assert.ok(qaCoreUploadIssue(name,kind));
  assert.ok(qaCoreDocumentIssue('original.doc',kind,'application/msword'));
 }
});