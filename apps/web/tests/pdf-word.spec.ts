import {test,expect,type BrowserContext,type Route} from '@playwright/test';
import {fixtureJson,serveBehaviorTelemetry} from './billing-fixture-wire';
import type {PdfWordJob} from '@bondbuddy/contracts';
const origin=process.env.BB_E2E_BASE_URL??'http://127.0.0.1:5173';
const conversion='12345678-1234-4234-8234-123456789abc';
const project='project-synthetic',upload='98765432-1234-4234-8234-123456789abc';
function job(state:PdfWordJob['state']='ready'):PdfWordJob{return {billing:{required:true,quote_id:'quote-synthetic',price_version:'pdf-word-pages-10-20261218-v1',unit_points:10,total_points:3280,state:state==='completed'||state==='partial'?'settled':state==='processing'?'held':'quoted',held_points:state==='processing'?3280:0,charged_points:state==='completed'?3280:state==='partial'?3270:0,released_points:state==='partial'?10:0,refunded_points:0},conversion_id:conversion,filename:'合成审计报告.pdf',state,project_id:project,role:'audit',page_count:328,completed_pages:state==='completed'?328:state==='partial'?327:0,failed_pages:state==='partial'?[17]:[],error_code:state==='partial'?'PDF_WORD_PARTIAL':null,downloadable:state==='completed'||state==='partial',created_at:'2026-12-18T00:00:00Z',expires_at:'2027-01-18T00:00:00Z'};}
async function fixture(context:BrowserContext,items:PdfWordJob[]=[]){
 const state={items,starts:0,puts:0,creates:0,available:'10000',reuse:false};
 await context.addCookies([{name:'bb_csrf',value:'synthetic-csrf',url:origin}]);
 await context.route('**/api/v1/**',async(route:Route)=>{
  if(await serveBehaviorTelemetry(route))return;
  const request=route.request(),u=new URL(request.url()),path=u.pathname.replace('/api/v1',''),method=request.method();
  const json=(value:unknown,status=200)=>route.fulfill({status,contentType:'application/json',body:fixtureJson(route,value)});
  if(path==='/me'||path==='/auth/refresh')return json({user_id:'pdf-user',session_status:'active'});
  if(path==='/account')return json({user_id:'pdf-user',username:'synthetic',phone_masked:null,status:'active',created_at:'2026-12-01T00:00:00Z',accepted_terms_version:'v1',current_terms_version:'v1',password_updated_at:null,self_service_recovery:'unavailable',support_contact:null});
  if(path==='/credits/balance')return json({enabled:false,available:0,frozen:0});
  if(path==='/projects')return json({items:[],page:{next_cursor:null,has_more:false}});
  if(path==='/document-conversions/capability')return json({enabled:true,max_bytes:104857600,max_pages:500});
  if(path==='/document-conversions'&&method==='GET')return json({items:state.items});
  if(path==='/document-conversions'&&method==='POST'){state.creates++;const j=job(state.reuse?'completed':'uploading');j.filename=request.postDataJSON().filename;j.project_id=null;j.role=null;j.page_count=null;state.items=[j];return json(j,201);}
  if(path===`/document-conversions/${conversion}/bytes`){state.puts++;state.items[0].state='ready';return route.fulfill({status:204});}
  if(path===`/document-conversions/${conversion}/quote`)return json({quote_id:'quote-synthetic',page_count:328,unit_points:10,total_points:3280,price_version:'pdf-word-pages-10-20261218-v1',available_points:state.available,shortage_points:String(BigInt(state.available)<3280n?3280n-BigInt(state.available):0n)});
  if(path===`/document-conversions/${conversion}/start`){state.starts++;state.items[0].state='processing';state.items[0].billing!.state='held';state.items[0].billing!.held_points=3280;return json(state.items[0]);}
  if(path===`/document-conversions/${conversion}/cancel`){state.items[0].state='cancelled';return json(state.items[0]);}
  if(path===`/document-conversions/${conversion}/download`)return route.fulfill({status:200,contentType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',body:Buffer.from('PK synthetic UI download; real DOCX tested in worker integration')});
  if(path===`/document-conversions/${conversion}`)return json(state.items[0]);
  return route.fulfill({status:404,contentType:'application/json',body:JSON.stringify({code:'NOT_FOUND'})});
 });
 return state;
}
test('standalone upload prepares the file; only Start queues conversion',async({page,context})=>{
 const state=await fixture(context);await page.goto('/#/tools/pdf-word');
 await page.getByLabel('PDF 文件').setInputFiles({name:'synthetic.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF synthetic browser fixture')});
 await page.getByRole('button',{name:'上传文件',exact:true}).click();
 await expect(page.getByRole('button',{name:/开始全文转换/})).toBeEnabled();
 expect(state.creates).toBe(1);expect(state.puts).toBe(1);expect(state.starts).toBe(0);
 await expect(page.getByRole('checkbox')).toHaveCount(0);await expect(page.locator('[data-pdf-word-price]')).toContainText('3280 积分');await expect(page.getByLabel(/页码|指定页面/)).toHaveCount(0);await expect(page.locator('.pdf-word-page')).not.toContainText(/DeepSeek|deepseek|同意接入/);
 await page.getByRole('button',{name:/开始全文转换/}).click();await expect(page.getByRole('heading',{name:'正在转换',exact:true})).toBeVisible();expect(state.starts).toBe(1);
});
test('carried source starts without reupload and survives navigation/reload',async({page,context})=>{
 const state=await fixture(context,[job()]);await page.goto(`/#/tools/pdf-word?conversion=${conversion}`);
 await expect(page.getByRole('button',{name:/开始全文转换/})).toBeEnabled();
 await page.getByRole('button',{name:/开始全文转换/}).click();expect(state.puts).toBe(0);
 state.items=[job('completed')];await page.reload();
 await expect(page.getByRole('button',{name:'下载 Word',exact:true})).toBeVisible();expect(state.starts).toBe(1);
 const download=page.waitForEvent('download');await page.getByRole('button',{name:'下载 Word',exact:true}).click();expect((await download).suggestedFilename()).toBe('合成审计报告_转换稿.docx');
 await expect(page.getByRole('button',{name:/预览|在线编辑|确认并添加/})).toHaveCount(0);
 await expect(page.getByRole('link',{name:'返回原项目',exact:true})).toHaveAttribute('href',`#/projects/${project}?step=materials`);
});
test('scanned-upload offer carries the source; dismiss is not repeated',async({page,context})=>{
 await fixture(context,[job()]);await page.goto('/#/tools/pdf-word');await expect(page.getByRole('heading',{name:'PDF 转 Word',exact:true})).toBeVisible();
 const offer=()=>page.evaluate(({projectId,uploadId})=>window.dispatchEvent(new CustomEvent('bondbuddy:scanned-pdf',{detail:{projectId,uploadId}})),{projectId:project,uploadId:upload});
 await offer();await expect(page.getByRole('dialog')).toBeVisible();await page.getByRole('button',{name:'暂不处理',exact:true}).click();await offer();await expect(page.getByRole('dialog')).toHaveCount(0);
 await page.reload();await expect(page.getByRole('heading',{name:'PDF 转 Word',exact:true})).toBeVisible();await offer();
 await page.getByRole('link',{name:'去转换并带入文件',exact:true}).click();await expect(page).toHaveURL(new RegExp('conversion='+conversion));await expect(page.getByRole('button',{name:/开始全文转换/})).toBeVisible();
});
for(const width of [1440,390])test(`partial result has explicit gaps and no preview at ${width}px`,async({page,context})=>{
 await page.setViewportSize({width,height:960});await fixture(context,[job('partial')]);await page.goto(`/#/tools/pdf-word?conversion=${conversion}`);
 await expect(page.getByRole('heading',{name:'部分完成',exact:true})).toBeVisible();await expect(page.locator('.pdf-word-result')).toContainText('未完成页面：17');await expect(page.getByRole('button',{name:'下载部分工作稿',exact:true})).toBeVisible();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
 await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:`../../evidence/pdf-word-billing-20261218/implementation-${width}.png`,fullPage:true});
});


for(const width of [1440,390])test(`insufficient balance shows exact full-document quote and recharge at ${width}px`,async({page,context})=>{
 await page.setViewportSize({width,height:1050});
 const state=await fixture(context,[job()]);state.available='80';await page.goto(`/#/tools/pdf-word?conversion=${conversion}`);
 await expect(page.locator('[data-pdf-word-price]')).toContainText('还差 3200 积分');await expect(page.getByRole('button',{name:/开始全文转换/})).toBeDisabled();
 await expect(page.getByRole('link',{name:'前往充值',exact:true})).toHaveAttribute('href','#/account');expect(state.starts).toBe(0);
 await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:`../../evidence/pdf-word-billing-20261218/insufficient-${width}.png`,fullPage:true});
 state.available='10000';await page.getByRole('button',{name:'刷新',exact:true}).click();await expect(page.getByRole('button',{name:/开始全文转换/})).toBeEnabled();
 await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:`../../evidence/pdf-word-billing-20261218/quote-${width}.png`,fullPage:true});
 await page.getByRole('button',{name:/开始全文转换/}).click();await expect(page.locator('[data-pdf-word-price]')).toContainText('已冻结 3280 积分');expect(state.starts).toBe(1);
});
test('existing identical-file result skips upload and never creates another paid start',async({page,context})=>{
 const state=await fixture(context);state.reuse=true;await page.goto('/#/tools/pdf-word');await page.getByLabel('PDF 文件').setInputFiles({name:'same.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF synthetic existing-result fixture')});await page.getByRole('button',{name:'上传文件',exact:true}).click();
 await expect(page.getByRole('button',{name:'下载 Word',exact:true})).toBeVisible();await expect(page.locator('.pdf-word-page')).toContainText('不重复收费');expect(state.puts).toBe(0);expect(state.starts).toBe(0);
});
