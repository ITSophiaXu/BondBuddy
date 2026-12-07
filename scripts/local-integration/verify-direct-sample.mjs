import assert from 'node:assert/strict';
import {chromium,expect} from '@playwright/test';
import {mkdirSync,readFileSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {Value} from '@sinclair/typebox/value';
import {schemas} from '@bondbuddy/contracts';
import {baseURL,runtime,directInstance} from './config.mjs';

const runId=process.env.BB_LOCAL_RUN_ID;
if(!directInstance||!/^[a-f0-9-]{36}$/.test(runId??''))throw Error('Explicit isolated local run required');
const accounts=JSON.parse(readFileSync(join(runtime,'test-accounts.json'),'utf8')).accounts;
const account=accounts.find(a=>a.username==='integration_user');
const directory=join(runtime,'evidence',runId);mkdirSync(directory,{recursive:true});
const proof={runId,baseURL,realBackend:true,model:'gpt-6-sol',provider:'copilot_enterprise',userAcceptance:'not_recorded',startedAt:new Date().toISOString()};
const save=()=>writeFileSync(join(directory,'browser-delivery.json'),JSON.stringify(proof,null,2));
const browser=await chromium.launch();const context=await browser.newContext({baseURL,acceptDownloads:true});const page=await context.newPage();
try{
 await page.goto('/');await page.getByLabel('用户名',{exact:true}).fill(account.username);await page.getByLabel('密码',{exact:true}).fill(account.password);
 await page.getByRole('button',{name:'登录',exact:true}).click();await expect(page.getByRole('link',{name:'任务进度与结果',exact:true})).toBeVisible();
 let run,last='';
 for(let i=0;i<240;i++){
  const response=await page.request.get(`/api/v1/runs/${runId}`);assert.equal(response.status(),200);run=await response.json();
  assert(Value.Check(schemas.RunResponse,run));
  if(last!==`${run.state}/${run.stage}`){last=`${run.state}/${run.stage}`;console.log(last);proof.lastState=last;save();}
  if(['succeeded','test_completed','failed','cancelled','rejected','paused'].includes(run.state))break;
  await page.waitForTimeout(5000);
 }
 assert(['succeeded','test_completed'].includes(run.state),`Run did not succeed: ${run.state}`);proof.run=run;
 const response=await page.request.get(`/api/v1/artifacts/${run.artifact_id}`);assert.equal(response.status(),200);const artifact=await response.json();
 assert(Value.Check(schemas.ArtifactResponse,artifact));proof.financialDelivery=artifact.word_delivery?.financial_delivery??null;
 assert(proof.financialDelivery,'Financial delivery projection missing');assert.equal(proof.financialDelivery.audit_bound,true);
 await page.goto(`/#/artifacts/${run.artifact_id}`);await expect(page.getByText('用户验收：未记录。',{exact:false})).toBeVisible();
 proof.files=[];proof.deliveryPolicy=artifact.word_delivery.delivery_policy;
 const variants=[['revision','下载修订版'],...(artifact.word_delivery.clean_artifact_id?[['clean','下载清洁版']]:[])];
 assert(variants.length===2||proof.deliveryPolicy==='generated_revision_v1','Missing clean file without an explicit single-revision policy');
 for(const [variant,label] of variants){
  const id=artifact.word_delivery[`${variant}_artifact_id`];assert(id);
  const metadata=await (await page.request.get(`/api/v1/artifacts/${id}`)).json();assert(Value.Check(schemas.ArtifactResponse,metadata));
  const event=page.waitForEvent('download');await page.getByRole('button',{name:label,exact:true}).click();const download=await event;
  const path=join(directory,variant+'.docx');await download.saveAs(path);const bytes=readFileSync(path);const hash=createHash('sha256').update(bytes).digest('hex');
  assert.equal(bytes.subarray(0,2).toString(),'PK');assert.equal(hash,metadata.sha256);
  proof.files.push({variant,id,path,bytes:bytes.length,sha256:hash});
 }
 await page.screenshot({path:join(directory,'results.png'),fullPage:true});
 await page.reload();await expect(page.getByRole('button',{name:variants.at(-1)[1],exact:true})).toBeVisible();proof.refreshRestoresDownloads=true;
 const low=accounts.find(a=>a.username==='integration_low');const isolated=await browser.newContext({baseURL});
 try{
  const login=await isolated.request.post('/api/v1/auth/login',{data:{username:low.username,password:low.password},headers:{origin:baseURL}});assert.equal(login.status(),200);
  const forbidden=await isolated.request.get(`/api/v1/artifacts/${run.artifact_id}`);assert.equal(forbidden.status(),404);proof.otherUserArtifactStatus=forbidden.status();
 }finally{await isolated.close();}
 proof.completedAt=new Date().toISOString();proof.passed=true;save();console.log(JSON.stringify({passed:true,runId,financialStatus:proof.financialDelivery.financial_status,directory}));
}catch(error){proof.error=String(error?.stack??error);save();await page.screenshot({path:join(directory,'failure.png'),fullPage:true}).catch(()=>{});throw error;}
finally{await browser.close();}
