import type {Page} from 'playwright';
import {STATIC_GRAPHIC_CAPTCHA_SITE_IDS} from '@bondbuddy/contracts';
import {creditChinaVerificationControls,hasRenderedSearchOutcome,staticGraphicCaptchaControls,type StaticCaptchaControls} from './integrity-browser-page.js';
import {readCaptchaImage,type CaptchaImageObserver,type CaptchaImageVersion,type CaptchaImageFailure} from './integrity-captcha-image.js';
import type {ModelImageInput} from './model-image-input.js';
import type {StageOutcome} from './run-pipeline.js';

export type IntegrityCaptchaRecognizer=(image:ModelImageInput)=>Promise<string|null>;
/** Model cancellation, reconciliation and storage failures must never become site observations. */
export class IntegrityCaptchaInterruption extends Error{
 constructor(readonly outcome:Exclude<StageOutcome,{kind:'done'}>){super('INTEGRITY_CAPTCHA_INTERRUPTED');}
}
export type IntegrityCaptchaSession={recognize?:IntegrityCaptchaRecognizer;attempts:number;imageRefreshes:number};
type Resolution={status:'absent'|'passed'|'blocked'}|CaptchaImageFailure;
const readErrorText=async(controls:StaticCaptchaControls)=>(await controls.error.allInnerTexts().catch(()=>[])).join(' ');
const readImageSrc=async(controls:StaticCaptchaControls)=>controls.image.evaluate(e=>(e as HTMLImageElement).currentSrc||(e as HTMLImageElement).src).catch(()=>'');
const logCaptchaAttempt=(siteId:string,attempt:number,codeLen:number,hasSubmitBtn:boolean,submitted:boolean,outcome:string)=>{
 console.warn(JSON.stringify({event:'integrity_captcha_attempt',siteId,attempt,codeLen,hasSubmitBtn,submitted,outcome}));
};
export async function resolveStaticGraphicCaptcha(page:Page,siteId:string,session:IntegrityCaptchaSession,signal:AbortSignal,waitMs:number,images:CaptchaImageObserver):Promise<Resolution>{
 if(!STATIC_GRAPHIC_CAPTCHA_SITE_IDS.has(siteId))return {status:'absent'};
 // A persistent top-bar CAPTCHA input on a page that already shows completed results is not a gate.
 if(siteId!=='credit-china'&&await hasRenderedSearchOutcome(page))return {status:'absent'};
 const findControls=()=>siteId==='credit-china'?creditChinaVerificationControls(page):staticGraphicCaptchaControls(page);
 let controls=await findControls();
 if(!controls)return {status:'absent'};
 let previous:CaptchaImageVersion|undefined;
 const refresh=async(version:CaptchaImageVersion)=>{
  if(await controls!.refresh.count()<1)return false;
  await controls!.refresh.first().click({timeout:2000,noWaitAfter:true});previous=version;return true;
 };
 const image=async()=>{
  let value=await readCaptchaImage(controls!,images,signal,waitMs,previous);
  // One image reload across collection attempts. Loading failures spend no model calls.
  if(value.status==='image_failed'&&value.retryable&&session.imageRefreshes<1){
   session.imageRefreshes++;
   if(await refresh(value.version))value=await readCaptchaImage(controls!,images,signal,waitMs,previous);
  }
  previous=undefined;return value;
 };
 while(session.attempts<2){
  signal.throwIfAborted();
  let value=await image();
  if(value.status==='image_failed')return value;
  if(value.status==='gone')return {status:'passed'};
  if(!session.recognize)return {status:'blocked'};
  if(/已失效|已过期/.test(await readErrorText(controls))){
   if(!await refresh(value.version))return {status:'blocked'};
   value=await image();
   if(value.status==='image_failed')return value;
   if(value.status==='gone')return {status:'passed'};
  }
  session.attempts++;
  const code=await session.recognize({png:value.png,sha256:value.version.sha256});
  const codeLen=code?code.length:0;
  signal.throwIfAborted();
  controls=await findControls();
  if(!controls){logCaptchaAttempt(siteId,session.attempts,codeLen,false,false,'passed_before_submit');return {status:'passed'};}
  const hasSubmitBtn=!!(controls.submit&&await controls.submit.isVisible().catch(()=>false));
  const current=await readCaptchaImage(controls,images,signal,waitMs);
  if(current.status==='image_failed'){logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,false,'image_failed');return current;}
  if(current.status==='gone'){logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,false,'passed_before_submit');return {status:'passed'};}
  // Request identity also catches a changed challenge served at the same image URL.
  if(value.version.src!==current.version.src||value.version.sequence!==current.version.sequence||value.version.sha256!==current.version.sha256){
   logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,false,'image_changed');continue;
  }
  if(!code||!/^[a-zA-Z0-9]{4}$/.test(code)){
   logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,false,'invalid_code');
   if(session.attempts<2)await refresh(current.version);continue;
  }
  if(/已失效|已过期/.test(await readErrorText(controls))){
   logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,false,'expired');
   if(session.attempts<2)await refresh(current.version);continue;
  }
  await controls.input.fill(code,{timeout:2000});
  await controls.input.blur({timeout:1000}).catch(()=>{});
  if(hasSubmitBtn){
   await controls.submit!.click({timeout:2000,noWaitAfter:true});
  }else{
   await controls.input.press('Enter',{timeout:2000,noWaitAfter:true});
  }
  const acceptedUntil=Date.now()+Math.min(waitMs,5000);
  let rejected=false;
  while(Date.now()<acceptedUntil){
   signal.throwIfAborted();await page.waitForTimeout(100);
   controls=await findControls();
   if(!controls){logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,true,'passed');return {status:'passed'};}
   // Check rendered search outcome BEFORE image src/sequence change: portals with a persistent
   // header search bar issue a fresh CAPTCHA image on the completed results page.
   if(siteId!=='credit-china'&&await hasRenderedSearchOutcome(page)){
    logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,true,'passed');
    return {status:'passed'};
   }
   const latestSrc=await readImageSrc(controls);
   const latestSeq=images.get(controls.frame,latestSrc)?.sequence??0;
   if(latestSrc&&latestSrc!==value.version.src||latestSeq!==value.version.sequence){rejected=true;break;}
   if(/错误|不正确|失败|已失效|已过期|重新输入/.test(await readErrorText(controls))){rejected=true;break;}
  }
  // A slow validation response is not a rejection: never send a duplicate request.
  if(!rejected){logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,true,'unconfirmed_blocked');return {status:'blocked'};}
  logCaptchaAttempt(siteId,session.attempts,codeLen,hasSubmitBtn,true,'rejected');
  if(session.attempts<2){
   const latestSrc=await readImageSrc(controls!);
   const latestSeq=images.get(controls!.frame,latestSrc)?.sequence??0;
   if(latestSrc===value.version.src&&latestSeq===value.version.sequence)await refresh(current.version);
  }
 }
 return {status:'blocked'};
}
export async function resolveCreditChinaCaptcha(page:Page,session:IntegrityCaptchaSession,signal:AbortSignal,waitMs:number,images:CaptchaImageObserver):Promise<Resolution>{
 return resolveStaticGraphicCaptcha(page,'credit-china',session,signal,waitMs,images);
}
