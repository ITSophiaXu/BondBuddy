import { PHONE_NUMBER_PATTERN, PHONE_CODE_DAILY_LIMIT, PASSWORD_POLICY, passwordValid } from '@bondbuddy/contracts';
import { ApiError, type ApiClient, type Dto } from './api';
import { PASSWORD_HELP, USERNAME_PATTERN, PHONE_DAILY_LIMIT_MESSAGE } from './register';
import './phone-verification.css';

const phoneValid=(phone:string)=>new RegExp(PHONE_NUMBER_PATTERN).test(phone);
const failure=(error:unknown)=>{
 if(!(error instanceof ApiError)||error.status===0)return '网络连接中断，请刷新核对结果后重试。';
 if(error.code===PHONE_CODE_DAILY_LIMIT)return PHONE_DAILY_LIMIT_MESSAGE;
 if(error.code==='CHALLENGE_INVALID')return '验证码错误、过期或已使用，请核对账号和绑定手机号，必要时重新获取。';
 if(error.code==='PASSWORD_INVALID')return '当前密码不正确，请重新输入。';
 if(error.status===409)return '手机号或当前账号已经绑定，不能重复绑定；如需帮助请联系客服。';
 if(error.status===429)return '操作过于频繁，请稍后再试。';
 if(error.status===503)return '短信验证服务暂时不可用，请稍后重试。';
 if(error.status===422)return '请检查账号、手机号、6 位验证码和密码是否符合要求。';
 return '暂时无法完成操作，请稍后重试。';
};
function bindForm(api:ApiClient,form:HTMLFormElement,reset:boolean,live:()=>boolean,done:()=>void|Promise<void>){
 const field=(name:string)=>form.elements.namedItem(name) as HTMLInputElement;
 const value=(name:string)=>field(name).value;
 const phone=()=>value('phone').trim();
 const key=()=>`${reset?value('username').trim().toLowerCase():''}:${phone().replace(/^\+86/,'')}`;
 const message=form.querySelector<HTMLElement>('[data-phone-message]')!,send=form.querySelector<HTMLButtonElement>('[data-phone-send]')!,submit=form.querySelector<HTMLButtonElement>('[type="submit"]')!;
 let challenge='',sentKey='',retryAt=0,sending=false,submitting=false;
 const current=()=>live()&&form.isConnected;
 const paint=()=>{
  if(!current())return;const seconds=Math.max(0,Math.ceil((retryAt-Date.now())/1000));
  send.disabled=sending||submitting||seconds>0;send.textContent=sending?'正在发送…':seconds?`${seconds} 秒后重发`:'获取验证码';
  if(seconds)setTimeout(paint,1000);
 };
 for(const name of reset?['username','phone']:['phone'])field(name).addEventListener('input',()=>{if(key()!==sentKey){challenge='';field('code').value='';}});
 send.addEventListener('click',async()=>{
  if(sending||submitting||Date.now()<retryAt)return;
  if(!phoneValid(phone())){message.textContent='请输入正确的中国大陆手机号。';return;}
  if(reset&&!new RegExp(`^${USERNAME_PATTERN}$`).test(value('username').trim())){message.textContent='请输入注册时设置的账号用户名。';return;}
  if(!reset&&!value('current_password')){message.textContent='请先输入当前密码。';return;}
  const requestedKey=key();challenge='';sending=true;paint();message.textContent='';
  try{
   const result=reset?await api.phoneRecoveryChallenge({username:value('username').trim(),phone:phone()}):await api.phoneBindChallenge({phone:phone(),current_password:value('current_password')});
   if(!current())return;retryAt=Date.now()+result.retry_after_seconds*1000;
   if(key()===requestedKey){challenge=result.challenge_id;sentKey=requestedKey;}
   message.textContent=reset?'如果账号与已绑定手机号匹配，验证码将发送至该号码。':'验证码已发送，5 分钟内有效。';
  }catch(error){if(current())message.textContent=failure(error);}
  finally{sending=false;paint();}
 });
 form.addEventListener('submit',async event=>{
  event.preventDefault();if(sending||submitting)return;
  if(!phoneValid(phone())){message.textContent='请输入正确的中国大陆手机号。';return;}
  if(!challenge||key()!==sentKey){message.textContent='请先获取对应手机号的验证码。';return;}
  if(!/^[0-9]{6}$/.test(value('code').trim())){message.textContent='请输入 6 位短信验证码。';return;}
  if(reset&&(!passwordValid(value('new_password')))){message.textContent=`新密码需要${PASSWORD_HELP}`;return;}
  if(reset&&value('new_password')!==value('confirm')){message.textContent='两次输入的新密码不一致。';return;}
  submitting=true;submit.disabled=true;paint();message.textContent='';
  try{
   const common={phone:phone(),challenge_id:challenge,code:value('code').trim()};
   if(reset)await api.phonePasswordReset({...common,username:value('username').trim(),new_password:value('new_password')});
   else await api.bindPhone({...common,current_password:value('current_password')});
   if(current()){form.reset();await done();}
  }catch(error){if(current())message.textContent=failure(error);}
  finally{submitting=false;if(current()){submit.disabled=false;paint();}}
 });
}
const phoneFields=`<label for="verify-phone">手机号</label><input data-telemetry-id="phone-verification.input-001" id="verify-phone" name="phone" type="tel" autocomplete="tel" maxlength="14" required/>
 <label for="verify-code">短信验证码</label><div class="phone-code-row"><input data-telemetry-id="phone-verification.input-002" id="verify-code" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" required/><button data-telemetry-id="phone-verification.button-003" class="button secondary" data-phone-send type="button">获取验证码</button></div>`;

export function mountPhoneBinding(api:ApiClient,target:HTMLElement,account:Dto<'AccountResponse'>,live:()=>boolean,changed:()=>Promise<void>){
 target.className='phone-binding';
 if(!account.phone_verification_available){target.innerHTML='<h3>手机号验证</h3><p>短信验证暂未开放。已登记的手机号尚不能用于找回密码；新用户赠分将在完成验证后发放。日常请使用账号密码登录。</p>';return;}
 if(account.phone_verified){target.innerHTML='<p>手机号已验证，可用于忘记密码时重置密码。日常仍使用账号密码登录。</p>';return;}
 if(!account.username){target.innerHTML='<p>旧手机号账号请通过原核验渠道联系平台处理，不能仅凭新号码验证码接管。</p>';return;}
 target.innerHTML=`<h3>绑定手机号</h3><p class="settings-note">新用户赠分需验证并绑定唯一手机号后才能领取。日常使用账号密码登录，不发送登录验证码；绑定号码也可用于重置忘记的密码。</p><form data-telemetry-id="phone-verification.form-004" novalidate>
 <label for="verify-current-password">验证当前登录密码</label><input data-telemetry-id="phone-verification.input-005" id="verify-current-password" name="current_password" type="password" autocomplete="current-password" maxlength="512" required/>
 ${phoneFields}<p class="settings-note">使用中国大陆手机号。每个手机号只能绑定一个账号，注销后不能换账号重复领取新用户权益。</p><p data-phone-message class="form-message" role="status"></p><button data-telemetry-id="phone-verification.button-006" class="button primary" type="submit">验证并绑定手机号</button></form>`;
 bindForm(api,target.querySelector('form')!,false,live,async()=>{target.innerHTML='<p role="status">手机号已绑定。以后仍用账号密码登录；忘记密码时可用已绑定手机号重置。</p>';await changed();});
}
export function renderPhonePasswordReset(api:ApiClient,root:HTMLElement,live:()=>boolean,manual:()=>void){
 root.innerHTML=`<main id="main" class="closed-layout" tabindex="-1"><section class="panel form-panel"><a data-telemetry-id="phone-verification.a-007" class="brand" href="#/">BondBuddy</a><h1>用绑定手机号重置密码</h1><p class="muted">仅可使用事先验证并绑定的手机号。重置密码后需重新使用账号密码登录。</p>
 <form data-telemetry-id="phone-verification.form-008" class="phone-reset-form" novalidate><label for="verify-username">账号用户名</label><input data-telemetry-id="phone-verification.input-009" id="verify-username" name="username" autocomplete="username" required maxlength="32"/>
 ${phoneFields}<label for="verify-new-password">新密码</label><input data-telemetry-id="phone-verification.input-010" id="verify-new-password" name="new_password" type="password" autocomplete="new-password" required minlength="${PASSWORD_POLICY.minLength}" maxlength="${PASSWORD_POLICY.maxLength}"/><p class="settings-note">${PASSWORD_HELP}</p>
 <label for="verify-confirm">确认新密码</label><input data-telemetry-id="phone-verification.input-011" id="verify-confirm" name="confirm" type="password" autocomplete="new-password" required maxlength="${PASSWORD_POLICY.maxLength}"/><p data-phone-message class="form-message" role="status"></p><button data-telemetry-id="phone-verification.button-012" class="button primary" type="submit">重置密码</button></form>
 <p><button data-telemetry-id="phone-verification.button-013" class="text-button" id="phone-recovery-manual" type="button">没有可用的绑定手机号？查看人工找回方式</button></p><a data-telemetry-id="phone-verification.a-014" class="back-link" href="#/">返回登录</a></section></main>`;
 root.querySelector('#phone-recovery-manual')!.addEventListener('click',manual);
 bindForm(api,root.querySelector('form')!,true,live,()=>{root.querySelector('section')!.innerHTML='<h1>密码已重置</h1><p role="status">所有旧登录会话已退出。请使用账号和新密码重新登录。</p><a data-telemetry-id="phone-verification.a-015" class="button primary" href="#/">返回登录</a>';});
}
