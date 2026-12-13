import type {FastifyInstance} from 'fastify';
import type {Pool} from 'pg';
import {reconcilePendingUsageBilling} from './usage-billing.js';
export function installUsageBillingMaintenance(app:FastifyInstance,pool:Pool){
 let timer:ReturnType<typeof setInterval>|undefined,running:Promise<unknown>|undefined,stopping=false,lastCalendarDay='';
 const calendar=async()=>{
  const day=new Date(Date.now()+8*3600000).toISOString().slice(0,10);if(day===lastCalendarDay)return;
  const row=(await pool.query("SELECT min(usage_snapshot#>>'{rate,calendar,until}') until,clock_timestamp() sampled_at FROM bb_credit_reservations WHERE billing_policy='llm_usage_markup_v1' AND state='held'")).rows[0];
  let configured:string|undefined;
  if(process.env.BB_USAGE_BILLING_ENABLED==='1')try{configured=JSON.parse(process.env.BB_USAGE_BILLING_SNAPSHOT??'null')?.rate?.calendar?.until;}catch{console.error(JSON.stringify({kind:'usage_billing_calendar_config_invalid'}));}
  const until=[row.until,configured].filter((v):v is string=>typeof v==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(v)).sort()[0];
  if(until&&Date.parse(until+'T00:00:00+08:00')-new Date(row.sampled_at).getTime()<7*86400000)console.error(JSON.stringify({kind:'usage_billing_calendar_coverage_low',calendar_until:until}));
  lastCalendarDay=day;
 };
 const tick=()=>{
  if(stopping||running)return;
  running=(async()=>{
   await calendar().catch(()=>console.error(JSON.stringify({kind:'usage_billing_calendar_scan_failed'})));
   return reconcilePendingUsageBilling(pool);
  })().catch(()=>console.error(JSON.stringify({kind:'usage_billing_maintenance_failed',code:'USAGE_FINALIZATION_SCAN_FAILED'}))).finally(()=>{running=undefined;});
 };
 app.addHook('onListen',async()=>{tick();timer=setInterval(tick,10000);timer.unref();});
 app.addHook('onClose',async()=>{stopping=true;if(timer)clearInterval(timer);await running;});
}
