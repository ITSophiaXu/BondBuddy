import type {Page, Frame, Locator} from 'playwright';
import {STATIC_GRAPHIC_CAPTCHA_SITE_IDS, inferIntegrityRegion, type IntegrityDiagnostic,type IntegritySubject} from '@bondbuddy/contracts';

// Do not assume a DOMContentLoaded event means a portal's JavaScript form is ready.
const SEARCH_INPUT='input[type=search],input[name=q],input[name=qt],input[placeholder*="搜索"],input[placeholder*="查询"],input[placeholder*="检索"],input[placeholder*="名称"],input[placeholder*="企业"],input[placeholder*="姓名"],input[placeholder*="关键"],input[aria-label*="搜索"],input[aria-label*="查询"],input[aria-label*="检索"],input[id*=search i],input[name*=search i],input[id*=keyword i],input[name*=keyword i],input[id*=pName],input[name*=name i],input[id*=qname i],input[id*=iname i],input[id*=kw i],[role=searchbox]';
const SEARCH_ACTION=/^(搜\s*索|搜\s*一\s*搜|查\s*询|查\s*询\s*信\s*息|Search|检\s*索)$/i;
export const pageErrors=/\b50[234]\s+(bad gateway|service unavailable|gateway timeout)\b|网页无法访问|系统维护|服务不可用|访问过于频繁|访问受限|拒绝访问|已被拦截|请求已被阻断|access denied|403\s*Forbidden|^\s*Forbidden\b|GeoBL|^\s*50[234]\s*$/im;
export const ZERO_RESULTS_PATTERN=/未(?:检索|查询|搜索)到.{0,30}(结果|信息|记录|内容)|未能搜到您想要的内容|(?:没有|均?未)找到.{0,30}(结果|信息|记录|内容)|您搜索的内容不存在|无(?:搜索|查询|检索|相关)结果|无(?:匹配|相关|符合条件)的?(?:搜索|查询|检索)?结果|没有(?:相关)?数据|暂无(?:相关)?(?:数据|记录|信息|内容)|(?:共\s*(?:有|约|找到|检索到|查询到|搜索到)?|符合条件的有)\s*0\s*(?:条|个|项|篇)|(?:找到(?:相关[\u4e00-\u9fa5]{0,4})?约?|相关结果|结果数)[：:\s]*0\s*(?:条|个|项|篇)|(?:搜索|全部)结果\s*[（(]\s*0\s*[）)]|no results found/i;
export const POSITIVE_RESULTS_PATTERN=/(?:共|找到|检索到|查询到|搜索到|相关结果|符合条件的有)[\s\S]{0,12}?[1-9][\d,]*\s*(?:条|个|项|篇)|[1-9][\d,]*\s*条结果|(?:搜索|全部)结果\s*[（(]\s*[1-9][\d,]*\s*[）)]/;
export const CAPTCHA_REJECTION_PATTERN=/验证码(?:错误|不正确|无效|已失效|已过期|不能为空|输入错误)|请输入正确的验证码|图形验证码(?:错误|不正确|已失效|已过期)/;
export function pageFailure(text:string,status:number,phase:IntegrityDiagnostic['phase']):IntegrityDiagnostic{
 const denied=status===403||/Forbidden|access denied|GeoBL|访问受限|拒绝访问|已被拦截|请求已被阻断/i.test(text);
 const detail=text.split('\n').find(line=>pageErrors.test(line))?.trim().slice(0,500);
 return {code:denied?'access_denied':status>=400?'http_error':'page_error',phase,...(status>=400?{http_status:status}:{}),...(detail?{detail}:{} )};
}
export const loadingOnly=(text:string)=>!text.trim()||/^(加载中|正在加载|请稍候|请稍后|loading)[\s.。…!！]*$/i.test(text.trim());
export async function visibleFrames(page:Page):Promise<Frame[]>{
 const frames:Frame[]=[];
 for(const frame of page.frames()){
  if(frame===page.mainFrame()||await frame.frameElement().then(e=>e.isVisible()).catch(()=>false))frames.push(frame);
 }
 return frames;
}
export async function visibleText(page:Page){
 const text=[];for(const frame of await visibleFrames(page))text.push(await frame.locator('body').innerText({timeout:1000}).catch(()=>''));
 return text.join('\n').slice(0,120000);
}
/** Includes @import dependencies; an empty CSSStyleSheet does not prove a load succeeded. */
export async function activeStylesheet(frame:Frame,url:string){
 return frame.evaluate(url=>{
  const active=(media:string)=>!media||matchMedia(media).matches;
  if([...document.querySelectorAll<HTMLLinkElement>('link[rel~=stylesheet]')].some(link=>link.href===url&&!link.disabled&&active(link.media)))return true;
  const seen=new Set<CSSStyleSheet>();
  const visit=(sheet:CSSStyleSheet):boolean=>{
   if(seen.has(sheet)||sheet.disabled||!active(sheet.media.mediaText))return false;seen.add(sheet);
   if(sheet.href===url)return true;
   try{return [...sheet.cssRules].some(rule=>rule instanceof CSSImportRule&&active(rule.media.mediaText)&&(rule.href===url||!!rule.styleSheet&&visit(rule.styleSheet)));}
   catch{return true;} // An opaque active sheet may import the failed resource; do not assume it is optional.
  };
  return [...document.styleSheets,...document.adoptedStyleSheets].some(visit);
 },url).catch(()=>true);
}
export async function firstVisible(locator:Locator){
 for(let i=0;i<Math.min(await locator.count(),40);i++){const item=locator.nth(i);if(await item.isVisible()&&await item.isEnabled())return item;}
 return undefined;
}
export type StaticCaptchaControls={frame:Frame;popup:Locator;input:Locator;image:Locator;submit?:Locator;refresh:Locator;error:Locator};
/** Observed official modal: strong enough to identify before unrelated resources finish.
 * A bare/unstyled verification field (for example a feedback form) is not sufficient. */
export async function creditChinaVerificationControls(page:Page):Promise<StaticCaptchaControls|undefined>{
 for(const frame of await visibleFrames(page)){
  let host='';try{host=new URL(frame.url()).hostname;}catch{continue;}
  if(!['www.creditchina.gov.cn','creditchina.gov.cn'].includes(host))continue;
  const popup=frame.locator('.vcodepop:visible').filter({has:frame.locator('input#vcode:visible')});
  if(await popup.count()!==1)continue;
  if(!await popup.evaluate(e=>{const style=getComputedStyle(e);return style.position==='fixed'&&Number(style.zIndex)>0;}))continue;
  if(!await popup.locator('#vcodeimg:visible').count()||!await popup.locator('.buttongroup .confirm:visible').filter({hasText:/^验证$/}).count())continue;
  return {frame,popup,input:popup.locator('input#vcode'),image:popup.locator('#vcodeimg'),submit:popup.locator('.buttongroup .confirm').filter({hasText:/^验证$/}),refresh:popup.locator('.vcodeimgbox span').filter({hasText:/换一张/}),error:popup.locator('.errortip:visible')};
 }
 return undefined;
}
export async function creditChinaVerification(page:Page){return !!await creditChinaVerificationControls(page);}
const STATIC_CAPTCHA_INPUT=':is(input#captchaValue,input#yzm,input[name*="captcha" i],input[id*="captcha" i],input[id*="yzm" i],input[name*="yzm" i],input[id*="vcode" i],input[name*="vcode" i],input[name="code" i],input[id="code" i],input[placeholder*="验证码"]):not([type="hidden"]):not([type="password"]):not([type="submit"]):not([type="button"]):not([type="image"]):not([type="checkbox"]):not([type="radio"])';
const STATIC_CAPTCHA_IMAGE='img#captchaImg,img[id*="captcha" i],img[src*="captcha" i],img[id*="yzm" i],img[src*="yzm" i],img[src*="code" i],img[src*="verify" i],img[alt*="验证码"]';
const STATIC_CAPTCHA_SUBMIT=/^(确\s*定|确\s*认|提\s*交|验\s*证|搜\s*索|查\s*询|继\s*续|Search|Submit|OK)$/i;
const STATIC_CAPTCHA_NON_SUBMIT=/高级搜索|高级查询|重置|取消|关闭/;
async function findCaptchaSubmit(scope:Locator|Frame,insideForm=false):Promise<Locator|undefined>{
 return await firstVisible(scope.locator('button[type="submit"],input[type="submit"],input[type="image"]').filter({hasNotText:STATIC_CAPTCHA_NON_SUBMIT}))
  ??await firstVisible(scope.locator('button,a,[class*="submit" i],[class*="confirm" i],[class*="btn" i],[id*="submit" i],[id*="search" i]').filter({hasText:STATIC_CAPTCHA_SUBMIT,hasNotText:STATIC_CAPTCHA_NON_SUBMIT}))
  ??await firstVisible(scope.locator('input[type="button"][value*="查"],input[type="button"][value*="搜"],input[type="button"][value*="确"],input[type="button"][value*="提"],input[type="button"][value*="验"],#searchButton'))
  ??(insideForm?await firstVisible(scope.locator('#search,[id="searchBtn" i],[class*="search-btn" i],button').filter({hasNotText:STATIC_CAPTCHA_NON_SUBMIT})):undefined);
}
/** Generic static 4-char graphic CAPTCHA form matcher for MOFCOM, Customs Credit,
 * Industry Credit, and Court Execution portals. Excludes login/password walls and sliders. */
export async function staticGraphicCaptchaControls(page:Page):Promise<StaticCaptchaControls|undefined>{
 for(const frame of await visibleFrames(page)){
  if(await frame.locator('input[type="password"]:visible').count())continue;
  const frameText=await frame.locator('body').innerText({timeout:500}).catch(()=>'');
  if(/向右滑动|拖动.{0,12}(滑块|验证)/.test(frameText))continue;
  const input=await firstVisible(frame.locator(STATIC_CAPTCHA_INPUT));
  if(!input)continue;
  const form=input.locator('xpath=ancestor::form[1]');
  const inForm=await form.count()>0;
  const container=inForm?form:input.locator('xpath=ancestor::*[.//img][1]');
  const hasContainer=await container.count()>0;
  let image=hasContainer?await firstVisible(container.locator(STATIC_CAPTCHA_IMAGE)):undefined;
  if(!image&&hasContainer){
   const nearby=container.locator('img:visible');
   for(let i=0;i<Math.min(await nearby.count(),10);i++){
    const candidate=nearby.nth(i);
    const fits=await candidate.evaluate(el=>{const img=el as HTMLImageElement;return !img.complete||(img.naturalWidth>0&&img.naturalWidth<=500&&img.naturalHeight>0&&img.naturalHeight<=200);}).catch(()=>false);
    if(fits){image=candidate;break;}
   }
  }
  if(!image)image=await firstVisible(frame.locator(STATIC_CAPTCHA_IMAGE));
  if(!image)continue;
  const scope=hasContainer?container:frame;
  let submit=await findCaptchaSubmit(scope,inForm);
  if(!submit&&hasContainer){
   const modal=input.locator('xpath=ancestor::*[contains(@class,"modal") or contains(@class,"dialog") or contains(@class,"pop") or contains(@class,"layer") or contains(@class,"captcha") or contains(@id,"captcha")][1]');
   if(await modal.count())submit=await findCaptchaSubmit(modal);
  }
  if(!submit&&hasContainer&&!inForm){
   const formHost=input.locator('xpath=ancestor::*[.//form][1]');
   if(await formHost.count())submit=await findCaptchaSubmit(formHost.locator('form').first(),true);
  }
  if(!submit&&hasContainer){
   const actionHost=input.locator('xpath=ancestor::*[.//button or .//a or .//input[@type="submit" or @type="button" or @type="image"]][1]');
   if(await actionHost.count())submit=await findCaptchaSubmit(actionHost);
  }
  const refreshLink=await firstVisible(scope.locator('a,button,span').filter({hasText:/换一张|更换|刷新|看不清/}));
  const error=scope.locator('.errortip:visible,.error:visible,.tip:visible,[class*="error" i]:visible,[class*="msg" i]:visible,[id*="error" i]:visible,[id*="tip" i]:visible');
  return {frame,popup:input,input,image,submit,refresh:refreshLink??image,error};
 }
 return undefined;
}
export async function staticGraphicCaptchaVerification(page:Page,siteId:string){
 if(!STATIC_GRAPHIC_CAPTCHA_SITE_IDS.has(siteId))return false;
 return !!await (siteId==='credit-china'?creditChinaVerificationControls(page):staticGraphicCaptchaControls(page));
}
/** Poll readiness so a visible verification gate can interrupt a stalled deferred script. */
export async function domReady(frame:Page|Frame){
 try{await frame.waitForLoadState('domcontentloaded',{timeout:50});return true;}
 catch(error){if(error instanceof Error&&error.name==='TimeoutError')return false;throw error;}
}
/** True when the page already renders search results or an explicit empty-result statement
 * without a captcha rejection error or blocking modal/slider/login overlay. */
export async function hasRenderedSearchOutcome(page:Page,text?:string):Promise<boolean>{
 const body=text??await visibleText(page);
 if(!body.trim()||CAPTCHA_REJECTION_PATTERN.test(body))return false;
 if(/请完成.{0,8}验证|向右滑动|拖动.{0,12}(滑块|验证)|verify you are human/i.test(body))return false;
 if(await creditChinaVerificationControls(page))return false;
 for(const frame of await visibleFrames(page)){
  if(await frame.locator('input[type="password"]:visible,iframe[src*="captcha"]:visible,iframe[src*="verify"]:visible').count())return false;
 }
 if(ZERO_RESULTS_PATTERN.test(body)||POSITIVE_RESULTS_PATTERN.test(body)||/共\s*(?:[2-9]|[1-9]\d+)\s*页/.test(body))return true;
 for(const frame of await visibleFrames(page)){
  if(await frame.locator('.search-result-header .result-header-title a[href]:visible,#companylists > li.company-item:visible').count())return true;
 }
 return false;
}
export async function challenge(page:Page,text:string){
 // A footer login link, a help article mentioning captcha, or a WAF error is not an authentication gate.
 const hardCaptcha=/请完成.{0,8}验证|向右滑动|拖动.{0,12}(滑块|验证)|verify you are human/i.test(text);
 let captcha=hardCaptcha||/请(?:输入|填写).{0,8}验证码/i.test(text);
 let hardIframe=false;
 let login=/请完成.{0,8}登录|请先登录|登录后.{0,10}(查询|查看)|sign in to continue/i.test(text);
 for(const frame of await visibleFrames(page)){
  hardIframe ||= !!await frame.locator('iframe[src*="captcha"]:visible,iframe[src*="verify"]:visible').count();
  captcha ||= hardIframe||!!await frame.locator('input[placeholder*="验证码"]:visible,input[id*=captcha i]:visible,input[name*=captcha i]:visible,input[id=yzm]:visible,input[id=yzmInput]:visible,input[id=j_captcha]:visible').count();
  login ||= !!await frame.locator('input[type=password]:visible').count();
 }
 // A persistent top-bar CAPTCHA input on a page that already renders completed search results
 // or an explicit empty-result statement (with no captcha rejection error) is not a blocker.
 if(captcha&&!login&&!hardCaptcha&&!hardIframe&&await hasRenderedSearchOutcome(page,text))captcha=false;
 return captcha&&login?'authentication_required':captcha?'captcha_required':login?'login_required':undefined;
}
export async function searchInputs(page:Page){
 const ranked:{frame:Frame;input:Locator;score:number;order:number}[]=[];
 let order=0;
 for(const frame of await visibleFrames(page)){
  if(!await frame.locator('body').evaluate(()=>document.readyState!=='loading').catch(()=>false))continue;
  const primary=frame.locator(SEARCH_INPUT);
  const candidates=(await primary.count())?primary:frame.getByRole('searchbox').or(frame.getByRole('textbox',{name:/搜索|查询|检索|关键词|名称|企业|search|query/i}));
  const limit=Math.min(await candidates.count(),40);
  for(let i=0;i<limit;i++){
   const item=candidates.nth(i);
   if(!await item.isVisible().catch(()=>false)||!await item.isEnabled().catch(()=>false))continue;
   const score=await item.evaluate(el=>{
    const inp=el as HTMLInputElement;
    if(['password','email','tel'].includes(inp.type))return -1000;
    const meta=[inp.id,inp.name,inp.placeholder,inp.getAttribute('aria-label'),inp.className].filter(Boolean).join(' ');
    const near=(inp.closest('form,[class*=search],[class*=query]')?.textContent??'').slice(0,80);
    if(/验证码|captcha|yzm|密码|登录|手机|邮箱|账号|留言/i.test(meta))return -1000;
    let s=0;
    const rect=inp.getBoundingClientRect();
    if(inp.closest('header,nav,[class*=header],[class*=top]'))s+=20;
    if(rect.top>=0&&rect.top<260)s+=15;
    if(inp.type==='search')s+=10;
    if(/全站|站内/i.test(meta+' '+near))s+=15;
    if(/搜索|检索|查询|关键|企业|信用|search|query|keyword/i.test(meta))s+=10;
    if(inp.closest('footer'))s-=40;
    if(/事项清单|办事指南|政务服务/i.test(meta+' '+near))s-=25;
    return s;
   }).catch(()=>0);
   if(score<=-500)continue;
   ranked.push({frame,input:item,score,order:order++});
  }
 }
 ranked.sort((a,b)=>b.score-a.score||a.order-b.order);
 return ranked.map(({frame,input})=>({frame,input}));
}
export async function searchInput(page:Page):Promise<{frame:Frame;input:Locator}|undefined>{
 return (await searchInputs(page))[0];
}
export async function fillSearchInput(input:Locator,query:string){
 await input.fill(query);
 await input.evaluate(el=>{
  for(const type of ['compositionend','input','change'])el.dispatchEvent(new Event(type,{bubbles:true}));
 }).catch(()=>{});
}
export async function resultsLoading(page:Page){
 for(const frame of await visibleFrames(page))if(await frame.locator('[aria-busy=true]:visible,.loading:visible,.el-loading-mask:visible,.ant-spin-spinning:visible,[role=progressbar]:visible').count())return true;
 return false;
}
/** Observe result content, including same-count replacements, without portal clocks/footers/banners. */
export async function resultAreaText(page:Page,fallback:string){
 const parts:string[]=[];
 for(const frame of await visibleFrames(page)){
  const text=await frame.locator('#results:visible,#result:visible,#companylists:visible,.search-results:visible,.search-result-list:visible,.default-result-list:visible,.result-list:visible,[class*="search-result"]:visible,[class*="result-box"]:visible,[class*="result-wrap"]:visible,main:visible').evaluateAll(nodes=>nodes.filter(n=>!nodes.some(parent=>parent!==n&&parent.contains(n))).map(n=>(n as HTMLElement).innerText).join('\n'));
  if(text.trim())parts.push(text);
 }
 if(parts.length)return parts.join('\n');
 const bodyWithoutChrome:string[]=[];
 for(const frame of await visibleFrames(page)){
  const text=await frame.evaluate(()=>{
   const skip=(el:Element)=>el.matches('header,nav,footer,[class*="header"],[class*="banner"],[class*="carousel"],[class*="swiper"],[class*="marquee"]');
   const lines:string[]=[];
   const walk=(el:Element)=>{
    if(skip(el))return;
    const style=getComputedStyle(el);if(style.display==='none'||style.visibility==='hidden')return;
    for(const child of el.childNodes){
     if(child.nodeType===3){const t=child.textContent?.trim();if(t)lines.push(t);}
     else if(child.nodeType===1)walk(child as Element);
    }
   };
   if(document.body)walk(document.body);
   return lines.join('\n');
  }).catch(()=>'');
  if(text.trim())bodyWithoutChrome.push(text);
 }
 return bodyWithoutChrome.length?bodyWithoutChrome.join('\n'):fallback;
}
export async function searchSubmitTargets(frame:Frame,input?:Locator){
 const targets:Locator[]=[];
 const inputHandle=input?await input.elementHandle({timeout:500}).catch(()=>null):null;
 const isDistinct=async(candidate:Locator)=>{
  if(!await candidate.isVisible().catch(()=>false)||!await candidate.isEnabled().catch(()=>false))return false;
  if(!inputHandle)return true;
  // Never pick a wrapper element that contains the input itself (e.g. ElementUI .search-btn.el-input).
  return candidate.evaluate((el,inp)=>el!==inp&&!el.contains(inp as Node),inputHandle).catch(()=>false);
 };
 const collectFirst=async(locator:Locator)=>{
  const limit=Math.min(await locator.count(),24);
  for(let i=0;i<limit;i++){const item=locator.nth(i);if(await isDistinct(item)){targets.push(item);return;}}
 };
 try{
  if(input){
   let container=input;
   for(let depth=0;depth<3;depth++){
    container=container.locator('xpath=..');
    // Prefer real button/submit controls before generic class/icon triggers, including
    // immediate sibling <button> controls inside the same search input wrapper.
    await collectFirst(container.locator('button[type=submit],input[type=submit],button[id*=search i],button[onclick*=search i],button[onclick*=jiansuo i],input[type=button][onclick*=search i]').or(container.getByRole('button',{name:SEARCH_ACTION})).or(depth===0?container.locator(':scope > button'):container.locator('button[type=submit]')));
    await collectFirst(container.locator('img[onclick*="search" i],img[onclick*="query" i],[class*=search-btn i],[class*=search_btn i],[class*=searchBtn],[id=query_btn],.icon-search,[class*=el-icon-search],[class*=anticon-search],[class*=search-icon i],[class*=icon_search i],[role=button][aria-label*="搜索"],[role=button][aria-label*="查询"],[role=button][aria-label*="检索"]'));
    if(targets.length>=2)break;
   }
   // Adjacent visual submit fallback (within ~80px to the right of the input) for Vue/ElementUI/AntDesign triggers.
   const box=await input.boundingBox().catch(()=>null);
   if(box){
    const triggers=container.locator('button,a,span,i,svg,img,[role=button]');
    const limit=Math.min(await triggers.count(),24);
    for(let i=0;i<limit;i++){
     const el=triggers.nth(i);
     if(!await isDistinct(el))continue;
     const tb=await el.boundingBox().catch(()=>null);
     if(!tb||tb.width<8||tb.height<8)continue;
     const dx=tb.x-(box.x+box.width),dy=Math.abs((tb.y+tb.height/2)-(box.y+box.height/2));
     if(dx<-24||dx>80||dy>32)continue;
     const clickable=await el.evaluate(n=>{const tag=n.tagName;return tag==='BUTTON'||tag==='A'||n.getAttribute('role')==='button'||getComputedStyle(n).cursor==='pointer';}).catch(()=>false);
     if(clickable){targets.push(el);break;}
    }
   }
  }
  await collectFirst(frame.getByRole('button',{name:SEARCH_ACTION}).or(frame.getByRole('link',{name:SEARCH_ACTION})).or(frame.getByRole('img',{name:SEARCH_ACTION})));
  await collectFirst(frame.locator('a,span,div,[role=button]').filter({hasText:SEARCH_ACTION}));
  return targets;
 }finally{
  await inputHandle?.dispose().catch(()=>{});
 }
}
export async function searchButton(frame:Frame,input?:Locator){
 return (await searchSubmitTargets(frame,input))[0];
}
export async function companyNameCondition(frame:Frame){
 const selects=frame.locator('select');
 for(let i=0;i<await selects.count();i++){
  const select=selects.nth(i);if(!await select.isVisible()||!await select.isEnabled())continue;
  const option=select.locator('option').filter({hasText:/^企业名称$/});
  if(await option.count()===1)await select.selectOption({label:'企业名称'});
 }
}
export async function queryReflected(page:Page,query:string,text:string,subjectName?:string){
 const targets=subjectName&&subjectName!==query?[query,subjectName]:[query];
 for(const frame of await visibleFrames(page)){
  if(await frame.locator('input:visible,[role=searchbox]:visible').evaluateAll((nodes,qs)=>nodes.some(n=>{
   const v=((n as HTMLInputElement).value??n.textContent??'').replace(/\s+/g,' ').trim();
   return qs.some(q=>v===q||v.includes(q));
  }),targets).catch(()=>false))return true;
  try{if([...new URL(frame.url()).searchParams.values()].some(v=>{const nv=v.replace(/\s+/g,' ').trim();return targets.some(q=>nv===q||nv.includes(q));}))return true;}catch{/* about:blank */}
 }
 return targets.some(q=>text.includes(q));
}
export async function courtRegion(page:Page,subject:Pick<IntegritySubject,'name'|'kind'|'province'|'city'>){
 const region=inferIntegrityRegion(subject);
 for(const frame of await visibleFrames(page)){
  const selects=frame.locator('select');
  for(let i=0;i<await selects.count();i++){
   const select=selects.nth(i);if(!await select.isVisible()||!await select.isEnabled())continue;
   const options=await select.locator('option').evaluateAll(nodes=>nodes.map(n=>({label:(n.textContent??'').trim(),value:(n as HTMLOptionElement).value,disabled:(n as HTMLOptionElement).disabled})));
   // Recognize province controls by their actual options, not a guessed numeric province code.
   if(options.filter(o=>/河南|河北|北京|上海/.test(o.label)).length<2)continue;
   const all=options.find(o=>!o.disabled&&/^(全国|全国法院|全部|全部省份|全部法院|所有省份)$/.test(o.label.replace(/^[-—\s]+|[-—\s]+$/g,'')));
   const selected=all??options.find(o=>!o.disabled&&region.province&&o.label.replace(/省$|市$/,'')===region.province);
   if(selected){await select.selectOption({value:selected.value});return all?'全国':selected.label;}
  }
 }
 return '';
}
