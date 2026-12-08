import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {resolve} from 'node:path';
import {M1_UPLOAD_MATERIAL_ROLES} from '@bondbuddy/contracts';
import {directDocxRuleList,DIRECT_DOCX_RULE_LIST_VERSION} from './direct-docx-rules.js';
import {directDocxRuleList as legacy} from './direct-docx-rules-legacy.js';
const root=resolve(fileURLToPath(import.meta.url),'../../../..');
const hash=(b:Buffer)=>createHash('sha256').update(b.toString('utf8').replace(/\r\n/g,'\n')).digest('hex');
test('scope policy covers upload roles without enabling original/reference/other',async()=>{
 const p=JSON.parse((await readFile(resolve(root,'python/bondbuddy_file_authoring/scope-policy.json'))).toString());
 assert.deepEqual(p.rules.map((r:any)=>r.role),M1_UPLOAD_MATERIAL_ROLES);
 for(const role of ['historical','reference','other'])assert.deepEqual(p.rules.find((r:any)=>r.role===role).topic_codes,[]);
 for(const role of ['audit','financial','interimFinancial','notes','accountDetails'])
   assert.deepEqual(p.rules.find((r:any)=>r.role===role).topic_codes,['financial_data','financial_link','financial_analysis']);
 for(const r of p.rules)for(const code of r.topic_codes)assert.ok(p.topics[code]?.sections.length);
 assert.deepEqual(p.form_fields.issuance_amount,['issue_terms']);
 assert.deepEqual(p.form_fields.other_information,[]);
});
test('new prompt replaces conflicting instructions, leaves old source bytes intact',async()=>{
 const current=(await readFile(resolve(root,'python/bondbuddy_file_authoring/direct-task-scope-v1.md'))).toString();
 for(const phrase of ['同企业原稿的历史事实仍须按目标期间核对','已由材料证实的风险事实仍应正常披露','确需在正文披露的事实缺口按适用披露要求','知识用于判断本次需要更新的内容和披露口径'])
   assert.ok(!current.includes(phrase),phrase);
 assert.match(current,/新披露要求不能扩大/);assert.match(current,/新报告期分析/);
 assert.equal(hash(await readFile(resolve(root,'python/bondbuddy_file_authoring/direct-task.md'))),'aaab0dfd9660abde1c3a360b2ed9390592c74269172a59299ef3ed15f55ba402');
 assert.equal(hash(await readFile(resolve(root,'apps/worker/src/direct-docx-rules-legacy.ts'))),'1b5b607f6fa348813ee7c0afb4ab0282147e98ba980f638ab43f88a1c3acac2e');
});
test('all markets/offerings use the new scope; old v1/v2 are byte-identical renderings',()=>{
 const pairs=[['sse','private'],['sse','public'],['sse','public_all'],['szse','private'],['szse','public'],['szse','public_all'],
 ['nafmii','ppn'],['nafmii','mtn'],['nafmii','cp'],['nafmii','scp'],['nafmii','dfi']] as const;
 assert.equal(DIRECT_DOCX_RULE_LIST_VERSION,'direct-docx-rules-v3');
 for(const [m,o] of pairs){
  const current=directDocxRuleList(m,o)!;
  assert.match(current,/空表单字段不放开修改/);assert.match(current,/对应非财务材料/);
  for(const version of ['direct-docx-rules-v1','direct-docx-rules-v2'])
   assert.equal(directDocxRuleList(m,o,version),legacy(m,o,version));
 }
});
