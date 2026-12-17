import { NAFMII_PROJECT_STAGES, NAFMII_STAGE_NOTES, NAFMII_EXTERNAL_CHECKS, editableNafmiiUpdate, resolveNafmiiUpdate, nafmiiUpdateLabel, type UpdateDetails, type NafmiiUpdate, type CurrentNafmiiUpdate } from '@bondbuddy/contracts';
type Draft={market:string|null;update_details?:UpdateDetails};
const esc=(v:unknown)=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]!));
const options=(v:boolean|null)=>`<option value="">未确定</option><option value="true"${v===true?' selected':''}>是</option><option value="false"${v===false?' selected':''}>否</option>`;
export function nafmiiUpdateFields(value:Draft):string{
 const v=editableNafmiiUpdate(value.update_details?.nafmii_update),p=v.plan,a=v.agencies;
 return `<div class="update-grid" data-nafmii-update${value.market==='nafmii'?'':' hidden'}>
 <div class="update-field full"><label for="nafmii-project-stage">本次注册项目阶段</label><select data-telemetry-id="nafmii-update-fields.select-stage" id="nafmii-project-stage" aria-label="本次注册项目阶段" name="nafmii_project_stage" aria-describedby="nafmii-stage-help"><option value="">请选择</option>${Object.entries(NAFMII_PROJECT_STAGES).map(([k,label])=>`<option value="${k}"${v.project_stage===k?' selected':''}>${label}</option>`).join('')}</select><p id="nafmii-stage-help" class="field-hint" data-nafmii-baseline></p></div>
 <div class="update-field full"><label for="nafmii-update-mode">更新方式</label><select data-telemetry-id="nafmii-update-fields.select-mode" id="nafmii-update-mode" aria-label="更新方式" name="nafmii_update_mode" aria-describedby="nafmii-mode-help"><option value="">请选择</option><option value="full"${v.update_mode==='full'?' selected':''}>全文更新</option><option value="chapter_eight"${v.update_mode==='chapter_eight'?' selected':''}>简易更新（新增第八章，补充最新一期）</option></select>
 <div id="nafmii-mode-help" class="field-hint nafmii-mode-help"><p><strong>全文更新：</strong>同步更新相关章节的数据与分析。适用于申报稿、反馈稿、封卷稿，以及取得批文后需要更新年度审计数据的情况。</p><p><strong>简易更新：</strong>已取得批文，仅补充一季报、中报或三季报时使用。保留原章节的历史财务口径，在第八章集中补充最新一期的经营、财务、资信及重大事项，并调整后续章节编号。需要更新年度审计数据时，应选择全文更新。</p></div>
 <p class="field-hint" role="status" aria-live="polite" data-nafmii-result></p></div>
 <div class="nafmii-input-sections"><details class="nafmii-input-section" data-nafmii-plan><summary data-telemetry-id="nafmii-update-fields.summary-plan">发行方案补充</summary><p class="field-hint">发行金额、债券安排及募集资金用途在下方对应栏目填写；以下选项按本次方案填写，未确定可保留待确认。</p><div class="update-grid">
 <div class="update-field"><label for="nafmii-innovative">是否创新品种</label><select data-telemetry-id="nafmii-update-fields.select-innovative" id="nafmii-innovative" name="nafmii_is_innovative">${options(p.is_innovative)}</select></div>
 <div class="update-field" data-nafmii-innovation><label for="nafmii-innovation-type">创新品种名称或安排</label><input data-telemetry-id="nafmii-update-fields.input-innovation" id="nafmii-innovation-type" name="nafmii_innovation_type" maxlength="1000" value="${esc(p.innovation_type)}"></div>
 <div class="update-field"><label for="nafmii-guarantee">是否有担保</label><select data-telemetry-id="nafmii-update-fields.select-guarantee" id="nafmii-guarantee" name="nafmii_has_guarantee">${options(p.has_guarantee)}</select></div>
 <div class="update-field" data-nafmii-guarantor><label for="nafmii-guarantor-name">担保人名称</label><input data-telemetry-id="nafmii-update-fields.input-guarantor" id="nafmii-guarantor-name" name="nafmii_guarantor_name" maxlength="1000" value="${esc(p.guarantor_name)}"></div>
 <div class="update-field full" data-nafmii-guarantor-audit><p class="field-hint">有担保时，下一步需在“担保人财务、评级及资质材料”上传本报告期审计报告（含附注），保存后再确认。</p></div>
 <div class="update-field"><label for="nafmii-staged">是否分期发行</label><select data-telemetry-id="nafmii-update-fields.select-staged" id="nafmii-staged" name="nafmii_is_staged">${options(p.is_staged)}</select></div>
 <div class="update-field full" data-nafmii-tranches><label for="nafmii-tranche-details">分期发行安排</label><textarea data-telemetry-id="nafmii-update-fields.textarea-tranches" id="nafmii-tranche-details" name="nafmii_tranche_details" maxlength="6000">${esc(p.tranche_details)}</textarea></div></div></details>
 <details class="nafmii-input-section"><summary data-telemetry-id="nafmii-update-fields.summary-agencies">中介机构与分工</summary><div class="update-grid">
<div class="update-field"><label for="nafmii-lead_underwriter">牵头主承销商</label><input data-telemetry-id="nafmii-update-fields.input-lead-underwriter" id="nafmii-lead_underwriter" name="nafmii_lead_underwriter" maxlength="1000" value="${esc(a.lead_underwriter)}"></div>
<div class="update-field"><label for="nafmii-joint_underwriters">联席主承销商</label><input data-telemetry-id="nafmii-update-fields.input-joint-underwriters" id="nafmii-joint_underwriters" name="nafmii_joint_underwriters" maxlength="1000" value="${esc(a.joint_underwriters)}"></div>
<div class="update-field"><label for="nafmii-bookrunner">簿记管理人</label><input data-telemetry-id="nafmii-update-fields.input-bookrunner" id="nafmii-bookrunner" name="nafmii_bookrunner" maxlength="1000" value="${esc(a.bookrunner)}"></div>
<div class="update-field"><label for="nafmii-ongoing_manager">存续期管理人</label><input data-telemetry-id="nafmii-update-fields.input-ongoing-manager" id="nafmii-ongoing_manager" name="nafmii_ongoing_manager" maxlength="1000" value="${esc(a.ongoing_manager)}"></div>
<div class="update-field"><label for="nafmii-law_firm">律师事务所</label><input data-telemetry-id="nafmii-update-fields.input-law-firm" id="nafmii-law_firm" name="nafmii_law_firm" maxlength="1000" value="${esc(a.law_firm)}"></div>
 </div><p class="field-hint">多家机构可用顿号分隔；同一家机构兼任的角色分别填写。会计师事务所信息在生成时从最新审计报告读取，无需重复填写。</p></details>
 <details class="nafmii-input-section"><summary data-telemetry-id="nafmii-update-fields.summary-external">外部核实事项</summary><p class="field-hint">全文更新将在开始生成后核实以下公开信息；简易更新可按本次变化勾选需核实的事项。填写选项不会发起联网查询。未查询到或无法核实的，不会写成“无变化”或“不存在”。</p>
 ${Object.entries(NAFMII_EXTERNAL_CHECKS).map(([key,label])=>`<label class="nafmii-checkbox"><input data-telemetry-id="nafmii-update-fields.input-external" type="checkbox" name="nafmii_external_check" value="${key}"${v.external_checks.includes(key as keyof typeof NAFMII_EXTERNAL_CHECKS)?' checked':''}>${label}</label>`).join('')}</details></div>
 </div>`;
}
export function readNafmiiUpdate(form:HTMLFormElement,prior?:NafmiiUpdate|null):NafmiiUpdate|null|undefined{
 const stage=form.querySelector<HTMLSelectElement>('[name="nafmii_project_stage"]');if(!stage)return prior;
 if(!stage.value&&!prior&&form.querySelector<HTMLSelectElement>('[name="market"]')?.value!=='nafmii')return undefined;
 const str=(name:string)=>form.querySelector<HTMLInputElement|HTMLSelectElement>('['+'name="nafmii_'+name+'"]')!.value.trim()||null;
 const bool=(name:string)=>str(name)==='true'?true:str(name)==='false'?false:null;
 const confirmed=editableNafmiiUpdate(prior);
 return {version:'nafmii-update-v2',project_stage:stage.value as CurrentNafmiiUpdate['project_stage']||null,update_mode:str('update_mode') as CurrentNafmiiUpdate['update_mode'],latest_baseline_confirmed:confirmed.latest_baseline_confirmed,
 plan:{is_innovative:bool('is_innovative'),innovation_type:str('innovation_type'),has_guarantee:bool('has_guarantee'),guarantor_name:str('guarantor_name'),guarantor_audit_confirmed:confirmed.plan.guarantor_audit_confirmed,is_staged:bool('is_staged'),tranche_details:str('tranche_details')},
 agencies:{lead_underwriter:str('lead_underwriter'),joint_underwriters:str('joint_underwriters'),bookrunner:str('bookrunner'),ongoing_manager:str('ongoing_manager'),law_firm:str('law_firm')},
 external_checks:[...form.querySelectorAll<HTMLInputElement>('[name="nafmii_external_check"]:checked')].map(i=>i.value as keyof typeof NAFMII_EXTERNAL_CHECKS)};
}
export function syncNafmiiUpdate(form:HTMLFormElement,value:Draft):void{
 const host=form.querySelector<HTMLElement>('[data-nafmii-update]');if(!host)return;
 const active=value.market==='nafmii',v=editableNafmiiUpdate(value.update_details?.nafmii_update);host.hidden=!active;
 const toggles:Record<string,boolean>={'data-nafmii-innovation':v.plan.is_innovative===true,'data-nafmii-guarantor':v.plan.has_guarantee===true,'data-nafmii-guarantor-audit':v.plan.has_guarantee===true,'data-nafmii-tranches':v.plan.is_staged===true};
 for(const [key,visible] of Object.entries(toggles))host.querySelector<HTMLElement>('['+key+']')!.hidden=!visible;
 host.querySelector<HTMLElement>('[data-nafmii-baseline]')!.textContent=v.project_stage?NAFMII_STAGE_NOTES[v.project_stage]:'请选择申报稿、反馈稿、封卷稿或发行备案稿；项目阶段和更新方式均需手动选择。';
 const result=resolveNafmiiUpdate(value.market,value.update_details);
 const awaitingBaseline=v.update_mode==='chapter_eight'&&v.project_stage==='filing'&&!value.update_details?.reporting_cutoff?.endsWith('-12-31')&&!v.latest_baseline_confirmed;
 host.querySelector<HTMLElement>('[data-nafmii-result]')!.textContent=awaitingBaseline?'已选择：第八章简易更新。下一步上传最新基准稿，并确认原稿已纳入应更新的最新年度审计数据。':result.plan?`本次采用：${nafmiiUpdateLabel(result.plan)}。${result.plan.reason}`:result.message;
 host.querySelectorAll<HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement>('input,select,textarea').forEach(control=>{control.disabled=!active||Object.entries(toggles).some(([key,visible])=>!visible&&!!control.closest('['+key+']'));});
 const oldAgencies=form.querySelector<HTMLElement>('[data-update-group="agencies"]');if(oldAgencies)oldAgencies.hidden=active;
}
export function renderNafmiiMaterialGuidance(details:UpdateDetails):string{
 const v=details.nafmii_update;if(!v)return '';
 const approved=v.project_stage&&['filing','approved_unissued','approved_issued'].includes(v.project_stage);
 const mode=v.version==='nafmii-update-v2'?v.update_mode:null;
 const source=approved?(mode==='full'?'全文更新：上传取得批文后最近一年审计报告对应的最新更新稿。':`${mode?'':'全文更新应上传最近一年审计报告对应的最新更新稿。简易更新时，'}刚取得批文尚未发行：上传本次批文对应封卷稿；已发行过：上传本次注册项下最新发行一期募集说明书。`):'按项目阶段上传最新申报稿、反馈稿或封卷稿。';
 return `<aside class="financial-upload-guidance" data-nafmii-material-guidance><strong>本次更新所需材料</strong><p>① 基准文件：${source}简易更新必须使用最新募集说明书。</p><p>② 财务数据：提供目标报告期的审计报告（含附注）或最新一期财务报表，请核对文件实际报告期与填写的目标报告期一致。</p>${v.version==='nafmii-update-v2'&&v.plan.has_guarantee?'<p>③ 担保条件材料：请在下方上传担保人本报告期审计报告（含附注）。</p>':''}</aside>`;
}

export type NafmiiConfirmationKind='baseline'|'guarantor';
/** Only show an upload declaration after the corresponding file has a server receipt. */
export function renderNafmiiMaterialConfirmation(kind:NafmiiConfirmationKind,market:string|null,details:UpdateDetails,ready:boolean,editable:boolean):string{
 const v=details.nafmii_update;
 if(market!=='nafmii'||v?.version!=='nafmii-update-v2'||(kind==='baseline'?v.update_mode!=='chapter_eight':v.plan.has_guarantee!==true))return '';
 if(!ready)return `<div class="nafmii-material-confirmation"><p>${kind==='baseline'?'请先上传并保存最新基准募集书，保存后在此确认原稿及年度审计数据。':'先上传并保存担保人本报告期审计报告（含附注），之后在此确认。'}</p></div>`;
 const baseline=kind==='baseline',checked=baseline?v.latest_baseline_confirmed:v.plan.guarantor_audit_confirmed;
 const state=`${checked?' checked':''}${editable?'':' disabled'}`;
 const input=baseline?`<input data-telemetry-id="nafmii-update-fields.input-baseline" data-nafmii-material-confirmation="baseline" type="checkbox" name="nafmii_latest_baseline" aria-label="确认最新基准稿及年度审计数据"${state}>`:`<input data-telemetry-id="nafmii-update-fields.input-guarantor-audit" data-nafmii-material-confirmation="guarantor" type="checkbox" name="nafmii_guarantor_audit_confirmed" aria-label="确认担保人本报告期审计报告"${state}>`;
 return `<div class="nafmii-material-confirmation"><label>${input}${baseline?'我确认当前采用稿为本次批文对应的封卷稿或本次注册项下最新发行一期募集书，且已纳入应更新的最新年度审计数据。':'我确认已提供担保人本报告期审计报告（含附注）。'}</label><p>请根据已保存文件确认；系统未自动识别文件内容或报告期。</p></div>`;
}
