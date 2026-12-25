// Accelerated observation windows for legacy fixtures; production durations have dedicated regressions.
import test from 'node:test';
import assert from 'node:assert/strict';
import {chromium} from 'playwright';
import {INTEGRITY_SITES} from '@bondbuddy/contracts';
import {collectInContext} from './integrity-browser.js';
import {challenge,visibleText} from './integrity-browser-page.js';
import {IntegrityCaptchaInterruption,resolveStaticGraphicCaptcha} from './integrity-captcha.js';
import {observeCaptchaImages} from './integrity-captcha-image.js';

const site=INTEGRITY_SITES.find(s=>s.id==='credit-china')!;
const subject={name:'河南验证码合成企业',kind:'company' as const,province:'河南',city:''};
const image=(code:string)=>'data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="160" height="60"><rect width="160" height="60" fill="white"/><text x="10" y="40" font-size="32">'+code+'</text></svg>');
const modal='<div class="vcodepop" style="position:fixed;z-index:99999;background:white;top:80px;padding:20px;display:none"><input id="vcode" placeholder="请输入验证码"><p class="errortip" style="display:none"></p><div class="vcodeimgbox"><img id="vcodeimg" src="'+image('A1b2')+'"><span>看不清? 换一张</span></div><div class="buttongroup"><a class="confirm">验证</a></div></div>';

test('automatic image verification continues only to confirmed website outcomes',{skip:!process.env.BB_TEST_INTEGRITY_BROWSER,timeout:120000},async t=>{
 const browser=await chromium.launch({headless:true,...(process.env.BB_TEST_CHROMIUM_EXECUTABLE?{executablePath:process.env.BB_TEST_CHROMIUM_EXECUTABLE}:{})});
 try{
  for(const mode of ['results','single_page','zero','open','wrong_then_valid','always_wrong','unreadable','changed','expired','slow','slow_model','pending_validation','no_result_after_accept','interrupted','aborted','slider','login'] as const)await t.test(mode,async()=>{
   const context=await browser.newContext();
   let recognitions=0;const submissions:string[]=[];const abort=new AbortController();
   await context.route('**/*',async route=>{
    const url=new URL(route.request().url());
    if(url.pathname==='/query')return route.fulfill({body:'queried'});
    if(url.pathname==='/verify'){
     const code=url.searchParams.get('code')!;submissions.push(code);
     if(mode==='pending_validation')return;
     if(mode==='slow')await new Promise(r=>setTimeout(r,500));
     return route.fulfill({body:mode!=='always_wrong'&&code===(mode==='wrong_then_valid'||mode==='changed'||mode==='expired'?'C3d4':'A1b2')?'accepted':'rejected'});
    }
    const entity='<ul id="companylists"><li class="company-item"><p class="company-name">'+subject.name+'</p><p class="company-messages">统一社会信用代码：123456789012345678 主体类型：企业法人</p></li></ul>';
    const script=[
     'let accepted=false;const popup=document.querySelector(".vcodepop"),err=document.querySelector(".errortip"),main=document.querySelector("main");',
     'const show=()=>{popup.style.display="block";'+(mode==='expired'?'err.textContent="验证码已失效";err.style.display="block";':'')+'};',
     'document.querySelector(".vcodeimgbox span").onclick=()=>{document.querySelector("#vcodeimg").src='+JSON.stringify(image('C3d4'))+';err.style.display="none";};',
     mode==='single_page'?'const results=()=>{main.innerHTML='+JSON.stringify(entity)+';};':'const results=()=>{main.textContent=document.querySelector("#search_input").value+'+JSON.stringify(mode==='zero'?' 共0条':mode==='no_result_after_accept'?' 加载中':' 共1条 企业主体信息')+';};',
     'document.querySelector("#search").onclick=async()=>{await fetch("/query?q="+encodeURIComponent(document.querySelector("#search_input").value));if(accepted)results();else show();};',
     'document.querySelector(".confirm").onclick=async()=>{const answer=await (await fetch("/verify?code="+encodeURIComponent(document.querySelector("#vcode").value))).text();if(answer==="accepted"){accepted=true;popup.style.display="none";'+(mode==='open'?'':'results();')+'}else{err.textContent="验证码错误";err.style.display="block";}};',
     mode==='open'?'show();':'',
    ].join('\n');
    const gate=mode==='slider'?'<p>请完成滑块验证，向右滑动</p>':mode==='login'?'<input type="password"><p>请先登录</p>':'';
    await route.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><meta charset="utf-8"><body><input id="search_input" placeholder="企业名称"><button id="search">搜索</button><main>请输入企业名称</main>'+gate+modal+'<script>'+script+'</script>'});
   });
   try{
    const options={resultStableMs:150,zeroConfirmMs:300,waitMs:mode==='slow_model'?2000:mode==='pending_validation'?1500:mode==='no_result_after_accept'?3500:9000,maxPages:1,attempts:1,screenCapture:async()=>Buffer.from('synthetic screenshot'),captchaRecognizer:async(input:{png:Buffer;sha256:string})=>{
     recognitions++;if(mode==='slow_model')await new Promise(r=>setTimeout(r,2500));assert.ok(input.png.length>100);assert.equal(input.sha256.length,64);
     if(mode==='interrupted')throw new IntegrityCaptchaInterruption({kind:'pause',stage:'provider_reconcile',reason:'provider_result_pending'});
     if(mode==='aborted'){abort.abort();abort.signal.throwIfAborted();}
     if(mode==='changed'&&recognitions===1){
      await context.pages()[0].locator('#vcodeimg').evaluate((e,src)=>(e as HTMLImageElement).src=src,image('C3d4'));return 'A1b2';
     }
     if(mode==='unreadable')return null;
     if(mode==='always_wrong'||mode==='wrong_then_valid'&&recognitions===1)return 'BAD0';
     return mode==='wrong_then_valid'||mode==='changed'||mode==='expired'?'C3d4':'A1b2';
    }};
    const work=collectInContext(context,{...site,links:[{...site.links[0],url:'https://www.creditchina.gov.cn/xinyongxinxi/index.html'}]},subject,abort.signal,options);
    if(mode==='interrupted'){await assert.rejects(work,IntegrityCaptchaInterruption);assert.equal(submissions.length,0);return;}
    if(mode==='aborted'){await assert.rejects(work,{name:'AbortError'});assert.equal(submissions.length,0);return;}
    const result=await work;
    if(['always_wrong','unreadable','pending_validation','slider','login'].includes(mode)){
     assert.equal(result.outcome,'blocked');assert.equal(result.captures.some(c=>c.kind==='result'),false);
     assert.equal(recognitions,mode==='slider'||mode==='login'?0:mode==='pending_validation'?1:2);
     assert.equal(submissions.length,mode==='always_wrong'?2:mode==='pending_validation'?1:0);
     assert.equal(result.diagnostic?.code,mode==='login'?'login_required':'captcha_required');
    }else if(mode==='no_result_after_accept'){
     assert.equal(result.outcome,'unverified');assert.equal(result.captures.some(c=>c.kind==='result'),false);
    }else{
     assert.equal(result.outcome,mode==='zero'?'no_results':'results');assert.equal(result.search_performed,true);
     assert.equal(result.captures[0]?.kind,'result');assert.doesNotMatch(result.captures[0]?.text??'',/请输入验证码/);
     assert.deepEqual(submissions,mode==='wrong_then_valid'?['BAD0','C3d4']:mode==='changed'||mode==='expired'?['C3d4']:['A1b2']);
    }
   }finally{await context.close();}
  });
 }finally{await browser.close();}
});

type PortalFixture={id:string;url:string;redirectUrl?:string;formHtml:(imgSrc:string)=>string;inputSel:string;imgSel:string;errSel:string;submitSel:string};
const PORTAL_FIXTURES:PortalFixture[]=[
 {
  id:'credit-china',
  url:'https://www.creditchina.gov.cn/xinyongxinxi/index.html',
  formHtml:imgSrc=>`<div class="vcodepop" style="position:fixed;z-index:99999;background:white;top:80px;padding:20px"><input id="vcode" placeholder="请输入验证码"><p class="errortip" style="display:none"></p><div class="vcodeimgbox"><img id="vcodeimg" width="120" height="40" src="${imgSrc}"><span>看不清? 换一张</span></div><div class="buttongroup"><a class="confirm">验证</a></div></div>`,
  inputSel:'#vcode',imgSel:'#vcodeimg',errSel:'.errortip',submitSel:'.confirm',
 },
 {
  id:'mofcom',
  url:'https://www.mofcom.gov.cn/',
  redirectUrl:'https://search.mofcom.gov.cn/allSearch/',
  formHtml:imgSrc=>`<form id="captchaForm"><label>验证码</label><input id="captchaValue" name="captchaValue" placeholder="请输入验证码"><img id="captchaImg" width="120" height="40" src="${imgSrc}"><p class="errortip" style="display:none"></p><button type="submit" id="captchaSubmit">搜索</button></form>`,
  inputSel:'#captchaValue',imgSel:'#captchaImg',errSel:'.errortip',submitSel:'#captchaSubmit',
 },
 {
  id:'customs-credit',
  url:'http://credit.customs.gov.cn/',
  formHtml:imgSrc=>`<form id="customsForm"><input type="text" placeholder="请输入验证码"><img src="${imgSrc}" alt="验证码" width="120" height="40"><span class="error" style="display:none"></span><button type="submit">查询</button></form>`,
  inputSel:'input[placeholder*="请输入验证码"]',imgSel:'img[alt="验证码"]',errSel:'.error',submitSel:'button[type="submit"]',
 },
 {
  id:'industry-credit',
  url:'https://www.bcp12312.org.cn/yzm_so.jsp',
  formHtml:imgSrc=>`<form id="yzmForm"><input name="yzm" maxlength="4"><img src="${imgSrc}" id="yzm_img" width="120" height="40"><div id="errorMsg" style="display:none"></div><input type="image" id="imgSubmit" src="${imgSrc}" alt="提交" width="40" height="20"></form>`,
  inputSel:'input[name="yzm"]',imgSel:'#yzm_img',errSel:'#errorMsg',submitSel:'#imgSubmit',
 },
 {
  id:'execution',
  url:'https://zxgk.court.gov.cn/zhzxgk/',
  formHtml:imgSrc=>`<form id="execForm"><input id="yzm" placeholder="验证码"><img id="captchaImg" src="${imgSrc}" width="120" height="40"><span class="tip" style="display:none"></span><input type="button" id="searchButton" value="查询"></form>`,
  inputSel:'#yzm',imgSel:'#captchaImg',errSel:'.tip',submitSel:'#searchButton',
 },
];

test('exhaustive static graphic CAPTCHA coverage across all 5 portals + slider/login exclusion',{skip:!process.env.BB_TEST_INTEGRITY_BROWSER,timeout:120000},async t=>{
 const browser=await chromium.launch({headless:true,...(process.env.BB_TEST_CHROMIUM_EXECUTABLE?{executablePath:process.env.BB_TEST_CHROMIUM_EXECUTABLE}:{})});
 try{
  for(const fixture of PORTAL_FIXTURES){
   for(const mode of ['solve','wrong_then_solve','two_failures_blocked'] as const){
    await t.test(`${fixture.id}:${mode}`,async()=>{
     const context=await browser.newContext();
     const images=observeCaptchaImages(context);
     const submissions:string[]=[];
     let recognitions=0;
     const targetUrl=fixture.redirectUrl??fixture.url;
     await context.route('**/*',async route=>{
      const url=new URL(route.request().url());
      if(url.pathname==='/verify'){
       const code=url.searchParams.get('code')??'';
       submissions.push(code);
       const expected=mode==='wrong_then_solve'?'C3d4':'4R3X';
       const ok=mode!=='two_failures_blocked'&&code===expected;
       return route.fulfill({contentType:'text/plain',body:ok?'accepted':'rejected'});
      }
      const script=[
       `const input=document.querySelector(${JSON.stringify(fixture.inputSel)});`,
       `const img=document.querySelector(${JSON.stringify(fixture.imgSel)});`,
       `const err=document.querySelector(${JSON.stringify(fixture.errSel)});`,
       `const btn=document.querySelector(${JSON.stringify(fixture.submitSel)});`,
       `const form=document.querySelector('form,.vcodepop');`,
       `img.onclick=()=>{img.src=${JSON.stringify(image('C3d4'))};err.style.display='none';};`,
       `const span=document.querySelector('.vcodeimgbox span');if(span)span.onclick=img.onclick;`,
       `const handle=async(e)=>{if(e)e.preventDefault();const ans=await (await fetch('/verify?code='+encodeURIComponent(input.value))).text();if(ans==='accepted'){form.remove();document.querySelector('main').textContent='查询结果 共1条 ${subject.name}';}else{err.textContent='验证码错误';err.style.display='block';img.src=${JSON.stringify(image('C3d4'))};}};`,
       `btn.addEventListener('click',handle);`,
       `if(form&&form.tagName==='FORM')form.addEventListener('submit',handle);`,
      ].join('\n');
      await route.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><meta charset="utf-8"><body>${fixture.formHtml(image('4R3X'))}<main>待验证</main><script>${script}</script></body>`});
     });
     try{
      const page=await context.newPage();
      await page.goto(targetUrl,{waitUntil:'domcontentloaded'});
      const session={
       attempts:0,
       imageRefreshes:0,
       recognize:async(input:{png:Buffer;sha256:string})=>{
        recognitions++;
        assert.ok(input.png.length>33);
        assert.equal(input.sha256.length,64);
        if(mode==='two_failures_blocked')return 'BAD0';
        if(mode==='wrong_then_solve')return recognitions===1?'BAD0':'C3d4';
        return '4R3X';
       },
      };
      const outcome=await resolveStaticGraphicCaptcha(page,fixture.id,session,new AbortController().signal,6000,images);
      if(mode==='two_failures_blocked'){
       assert.equal(outcome.status,'blocked');
       assert.equal(recognitions,2);
       assert.deepEqual(submissions,['BAD0','BAD0']);
      }else{
       assert.equal(outcome.status,'passed');
       assert.deepEqual(submissions,mode==='wrong_then_solve'?['BAD0','C3d4']:['4R3X']);
      }
     }finally{
      images.close();
      await context.close();
     }
    });
   }
  }

  // Phase === 'results' redirect test for MOFCOM (www.mofcom.gov.cn -> search.mofcom.gov.cn/#captchaValue).
  await t.test('mofcom:redirect_to_captcha_on_results_phase',async()=>{
   const mofcomSite=INTEGRITY_SITES.find(s=>s.id==='mofcom')!;
   const context=await browser.newContext();
   let recognitions=0;
   const submissions:string[]=[];
   await context.route('**/*',async route=>{
    const url=new URL(route.request().url());
    if(url.hostname==='www.mofcom.gov.cn'){
     return route.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><meta charset="utf-8"><body><input id="search_input" placeholder="搜索"><button id="search_btn">搜索</button><script>document.querySelector('#search_btn').onclick=()=>{location.href='https://search.mofcom.gov.cn/allSearch/?q='+encodeURIComponent(document.querySelector('#search_input').value);};</script></body>`});
    }
    if(url.pathname==='/verify'){
     const code=url.searchParams.get('code')??'';
     submissions.push(code);
     return route.fulfill({contentType:'text/plain',body:code==='4R3X'?'accepted':'rejected'});
    }
    const q=url.searchParams.get('q')??'';
    return route.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><meta charset="utf-8"><body><form id="mofcomCaptcha"><input id="captchaValue" placeholder="请输入验证码"><img id="captchaImg" width="120" height="40" src="${image('4R3X')}"><button type="submit" id="captchaSubmit">搜索</button></form><main>请先完成验证码</main><script>document.querySelector('#mofcomCaptcha').addEventListener('submit',async e=>{e.preventDefault();const ans=await (await fetch('/verify?code='+encodeURIComponent(document.querySelector('#captchaValue').value))).text();if(ans==='accepted'){document.querySelector('#mofcomCaptcha').remove();document.querySelector('main').textContent=${JSON.stringify(q)}+' 共1条 商务部公告';}});</script></body>`});
   });
   try{
    const result=await collectInContext(context,mofcomSite,subject,new AbortController().signal,{
     resultStableMs:150,zeroConfirmMs:300,waitMs:9000,maxPages:1,attempts:1,
     screenCapture:async()=>Buffer.from('synthetic screenshot'),
     captchaRecognizer:async()=>{recognitions++;return '4R3X';},
    });
    assert.equal(result.outcome,'results');
    assert.equal(recognitions,1);
    assert.deepEqual(submissions,['4R3X']);
   }finally{
    await context.close();
   }
  });

  // Modal-div dialog without <form>: .captcha-row holds input+img, sibling .modal-footer holds <a href="javascript:;">确定</a>.
  // Also verifies sanitized integrity_captcha_attempt log never leaks the recognized code.
  await t.test('mofcom:modal_div_submit_and_sanitized_attempt_log',async()=>{
   const context=await browser.newContext();
   const images=observeCaptchaImages(context);
   const submissions:string[]=[];
   const warnings:string[]=[];
   const origWarn=console.warn;
   console.warn=(...args:unknown[])=>{warnings.push(args.map(String).join(' '));};
   await context.route('**/*',async route=>{
    const url=new URL(route.request().url());
    if(url.pathname==='/verify'){
     const code=url.searchParams.get('code')??'';
     submissions.push(code);
     return route.fulfill({contentType:'text/plain',body:code==='9K2Q'?'accepted':'rejected'});
    }
    const html=`<!doctype html><meta charset="utf-8"><body><div class="captcha-modal"><div class="modal-body"><div class="captcha-row"><input id="captchaValue" placeholder="请输入验证码"><img id="captchaImg" width="120" height="40" src="${image('9K2Q')}"></div></div><div class="modal-footer"><a href="javascript:;" id="modalOk">确定</a></div></div><script>document.querySelector('#modalOk').onclick=async()=>{const ans=await (await fetch('/verify?code='+encodeURIComponent(document.querySelector('#captchaValue').value))).text();if(ans==='accepted')document.querySelector('.captcha-modal').remove();};</script></body>`;
    await route.fulfill({contentType:'text/html; charset=utf-8',body:html});
   });
   try{
    const page=await context.newPage();
    await page.goto('https://search.mofcom.gov.cn/allSearch/',{waitUntil:'domcontentloaded'});
    const outcome=await resolveStaticGraphicCaptcha(page,'mofcom',{attempts:0,imageRefreshes:0,recognize:async()=>'9K2Q'},new AbortController().signal,6000,images);
    assert.equal(outcome.status,'passed');
    assert.deepEqual(submissions,['9K2Q']);
    const parsed=warnings.map(line=>JSON.parse(line) as {event:string;siteId:string;attempt:number;codeLen:number;hasSubmitBtn:boolean;submitted:boolean;outcome:string}).find(e=>e.event==='integrity_captcha_attempt');
    assert.deepEqual(parsed,{event:'integrity_captcha_attempt',siteId:'mofcom',attempt:1,codeLen:4,hasSubmitBtn:true,submitted:true,outcome:'passed'});
    assert.ok(warnings.every(line=>!line.includes('9K2Q')),'attempt log must never leak captcha code');
   }finally{
    console.warn=origWarn;
    images.close();
    await context.close();
   }
  });

  // External #captchaValue outside <form id="searchForm"> with onblur -> #captchaHidden and sibling <span id="search"> submit (excluding 高级搜索 button).
  await t.test('mofcom:external_captcha_onblur_hidden_sync_and_sibling_form_search_span',async()=>{
   const context=await browser.newContext();
   const images=observeCaptchaImages(context);
   const submissions:string[]=[];
   let advancedClicked=false;
   await context.route('**/*',async route=>{
    const url=new URL(route.request().url());
    if(url.pathname==='/verify'){
     const code=url.searchParams.get('captcha')??'';
     submissions.push(code);
     return route.fulfill({contentType:'text/plain',body:code==='M7pQ'?'accepted':'rejected'});
    }
    if(url.pathname==='/advanced'){
     advancedClicked=true;
     return route.fulfill({contentType:'text/plain',body:'wrong-button'});
    }
    const html=`<!doctype html><meta charset="utf-8"><body>
     <div class="search-row s-pd-0 f-mt50">
      <div class="tso-search f-cb">
       <div class="st-input">
        <form action="/allSearch/" id="searchForm">
         <input type="hidden" name="keyWordType" id="keyWordType" value="title">
         <input type="hidden" name="siteId" id="siteId" value="0">
         <input type="hidden" name="captcha" id="captchaHidden" value="">
         <input type="text" name="acSuggest" id="lib-search" placeholder="请输入关键字" value="合成测试企业">
         <span id="search" style="display:inline-block;width:28px;height:28px;background:#333;cursor:pointer"></span>
        </form>
       </div>
       <button class="new-btn-search m-hide" onclick="fetch('/advanced')">高级搜索</button>
      </div>
      <p class="yzm-row-01">
       <label>验证码</label>
       <input class="ipt-yzm" type="text" id="captchaValue" onblur="document.getElementById('captchaHidden').value = this.value;">
       <img class="img-yzm" id="captchaImg" width="120" height="40" src="${image('M7pQ')}">
       <a class="a-yzm" href="javascript:void(0);">更换验证码</a>
      </p>
     </div>
     <script>
      document.querySelector('#search').onclick=async()=>{
       const hidden=document.querySelector('#captchaHidden').value;
       const ans=await (await fetch('/verify?captcha='+encodeURIComponent(hidden))).text();
       if(ans==='accepted')document.querySelector('.yzm-row-01').remove();
      };
     </script>
    </body>`;
    await route.fulfill({contentType:'text/html; charset=utf-8',body:html});
   });
   try{
    const page=await context.newPage();
    await page.goto('https://search.mofcom.gov.cn/allSearch/',{waitUntil:'domcontentloaded'});
    const outcome=await resolveStaticGraphicCaptcha(page,'mofcom',{attempts:0,imageRefreshes:0,recognize:async()=>'M7pQ'},new AbortController().signal,6000,images);
    assert.equal(outcome.status,'passed');
    assert.equal(advancedClicked,false,'must never click 高级搜索');
    assert.deepEqual(submissions,['M7pQ']);
   }finally{
    images.close();
    await context.close();
   }
  });

  // Persistent top-bar CAPTCHA stays visible with a fresh #captchaImg on the completed empty-result page.
  await t.test('mofcom:persistent_header_captcha_passes_on_attempt_1_and_not_blocked',async()=>{
   const mofcomSite=INTEGRITY_SITES.find(s=>s.id==='mofcom')!;
   const context=await browser.newContext();
   let recognitions=0;
   const submissions:string[]=[];
   await context.route('**/*',async route=>{
    const url=new URL(route.request().url());
    if(url.hostname==='www.mofcom.gov.cn'){
     return route.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><meta charset="utf-8"><body><input id="search_input" placeholder="搜索"><button id="search_btn">搜索</button><script>document.querySelector('#search_btn').onclick=()=>{location.href='https://search.mofcom.gov.cn/allSearch/?acSuggest='+encodeURIComponent(document.querySelector('#search_input').value);};</script></body>`});
    }
    const q=url.searchParams.get('acSuggest')??'';
    const captcha=url.searchParams.get('captcha')??'';
    if(captcha)submissions.push(captcha);
    const solved=captcha==='GCRP';
    const imgSrc=solved?image('NEXT'):image('GCRP');
    const resultHtml=solved
     ?`<main>很抱歉，没有找到相关结果。请您检查是否已输入有效的搜索词。</main>`
     :`<main>请先输入验证码进行查询</main>`;
    const html=`<!doctype html><meta charset="utf-8"><body>
     <div class="search-row">
      <div class="tso-search">
       <form action="/allSearch/" id="searchForm">
        <input type="hidden" name="captcha" id="captchaHidden" value="">
        <input type="text" name="acSuggest" id="lib-search" value=${JSON.stringify(q)}>
        <span id="search" style="display:inline-block;width:28px;height:28px;background:#333;cursor:pointer"></span>
       </form>
       <button class="new-btn-search">高级搜索</button>
      </div>
      <p class="yzm-row-01">
       <label>验证码</label>
       <input class="ipt-yzm" type="text" id="captchaValue" onblur="document.getElementById('captchaHidden').value = this.value;">
       <img class="img-yzm" id="captchaImg" width="120" height="40" src="${imgSrc}">
       <a class="a-yzm" href="javascript:void(0);">更换验证码</a>
      </p>
     </div>
     ${resultHtml}
     <script>
      document.querySelector('#search').onclick=()=>{
       const hidden=document.querySelector('#captchaHidden').value;
       const kw=document.querySelector('#lib-search').value;
       location.href='https://search.mofcom.gov.cn/allSearch/?keyWordType=title&siteId=0&captcha='+encodeURIComponent(hidden)+'&acSuggest='+encodeURIComponent(kw);
      };
     </script>
    </body>`;
    return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
   });
   try{
    // Direct resolver + blocker check: passes in 1 call and challenge() is undefined on the completed page.
    const images=observeCaptchaImages(context);
    const page=await context.newPage();
    await page.goto('https://search.mofcom.gov.cn/allSearch/?acSuggest='+encodeURIComponent(subject.name),{waitUntil:'domcontentloaded'});
    const direct=await resolveStaticGraphicCaptcha(page,'mofcom',{attempts:0,imageRefreshes:0,recognize:async()=>{recognitions++;return 'GCRP';}},new AbortController().signal,6000,images);
    assert.equal(direct.status,'passed');
    assert.equal(recognitions,1,'must pass on attempt 1 without wasting attempt 2');
    assert.equal(await challenge(page,await visibleText(page)),undefined,'completed results page with persistent top-bar CAPTCHA must not be classified as captcha_required');
    images.close();
    await page.close();

    // End-to-end collectInContext check: full homepage -> search redirect -> 1 solve -> no_results capture.
    recognitions=0;submissions.length=0;
    const result=await collectInContext(context,mofcomSite,subject,new AbortController().signal,{
     resultStableMs:150,zeroConfirmMs:300,waitMs:9000,maxPages:1,attempts:1,
     screenCapture:async()=>Buffer.from('synthetic screenshot'),
     captchaRecognizer:async()=>{recognitions++;return 'GCRP';},
    });
    assert.equal(result.outcome,'no_results');
    assert.equal(recognitions,1);
    assert.deepEqual(submissions,['GCRP']);
    assert.equal(result.captures[0]?.kind,'result');
   }finally{
    await context.close();
   }
  });

  // Strictly reject slider (csrc) and login wall (judgments) with 0 recognize() calls.
  for(const [blockedId,blockedUrl,bodyHtml] of [
   ['csrc','https://neris.csrc.gov.cn/shixinchaxun/',`<p>请完成滑块验证，向右滑动</p><input id="captchaValue"><img id="captchaImg" src="${image('4R3X')}">`],
   ['judgments','https://wenshu.court.gov.cn/',`<form><input type="password"><input id="captchaValue"><img id="captchaImg" src="${image('4R3X')}"></form>`],
  ] as const){
   await t.test(`exclude:${blockedId}`,async()=>{
    const context=await browser.newContext();
    const images=observeCaptchaImages(context);
    let recognitions=0;
    await context.route('**/*',route=>route.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><meta charset="utf-8"><body>${bodyHtml}</body>`}));
    try{
     const page=await context.newPage();
     await page.goto(blockedUrl,{waitUntil:'domcontentloaded'});
     const outcome=await resolveStaticGraphicCaptcha(page,blockedId,{attempts:0,imageRefreshes:0,recognize:async()=>{recognitions++;return '4R3X';}},new AbortController().signal,4000,images);
     assert.equal(outcome.status,'absent');
     assert.equal(recognitions,0);
    }finally{
     images.close();
     await context.close();
    }
   });
  }
 }finally{await browser.close();}
});
