/** Request-local CNY pricing. No live supplier prices or commercial defaults are seeded. */
export const USAGE_COST_SCALE = 10n ** 16n;
export const USAGE_BILLING_POLICY = 'llm_usage_markup_v1' as const;
export type UsageCounts = {input_tokens: number|string|null; cached_input_tokens: number|string|null; output_tokens: number|string|null; reasoning_tokens?: number|string|null};
export type UsagePrices = {input: string; cached_input: string; output: string};
export type UsageRateCard = {
  version: string; provider: string; model_id: string; currency: 'CNY';
  effective_from: string; effective_until: string; verified_source_ref: string;
  calendar: {version: string; from: string; until: string; workdays: string[]};
  peak_windows: [number, number][]; off_peak: UsagePrices; peak: UsagePrices;
};
export type PricedUsage = {status:'priced'; cost_units:string; slot:'peak'|'off_peak'; rate_version:string} | {status:'unknown'; reason:string};
const MAX=9223372036854775807n;
export function usageInteger(v:unknown):bigint {
  if(typeof v==='number'){if(!Number.isSafeInteger(v)||v<0)throw Error('USAGE_INTEGER_INVALID');v=String(v);}
  if(typeof v!=='string'||!/^(0|[1-9][0-9]{0,18})$/.test(v)||BigInt(v)>MAX)throw Error('USAGE_INTEGER_INVALID');
  return BigInt(v);
}
function priceUnits(v:unknown):bigint {
  if(typeof v!=='string'||! /^(0|[1-9][0-9]{0,13})(\.[0-9]{1,10})?$/.test(v))throw Error('USAGE_PRICE_INVALID');
  const [whole,fraction='']=v.split('.');return BigInt(whole)*10n**10n+BigInt(fraction.padEnd(10,'0'));
}
function instant(v:string):number {
  if(typeof v!=='string'||!/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/.test(v)||!Number.isFinite(Date.parse(v)))throw Error('USAGE_TIME_INVALID');
  return Date.parse(v);
}
const day=(v:string)=>typeof v==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(v)&&new Date(v+'T00:00:00Z').toISOString().slice(0,10)===v;
export function validateUsageRate(card:UsageRateCard):void {
  if(!card||card.currency!=='CNY'||![card.version,card.provider,card.model_id,card.verified_source_ref,card.calendar?.version].every(v=>typeof v==='string'&&v.trim().length>0))throw Error('USAGE_RATE_UNVERIFIED');
  if(instant(card.effective_until)<=instant(card.effective_from))throw Error('USAGE_RATE_INTERVAL_INVALID');
  const c=card.calendar;
  if(!day(c.from)||!day(c.until)||c.until<=c.from||!Array.isArray(c.workdays)||new Set(c.workdays).size!==c.workdays.length||c.workdays.some(d=>!day(d)||d<c.from||d>=c.until))throw Error('USAGE_CALENDAR_INVALID');
  if(!Array.isArray(card.peak_windows)||card.peak_windows.some(([a,b])=>!Number.isInteger(a)||!Number.isInteger(b)||a<0||b>1440||a>=b))throw Error('USAGE_WINDOWS_INVALID');
  for(const p of [card.peak,card.off_peak])for(const field of ['input','cached_input','output'] as const)priceUnits(p[field]);
}
export function priceUsage(card:UsageRateCard,identity:{provider:string;model_id:string;dispatched_at:string},usage:UsageCounts|null):PricedUsage {
  try {
    validateUsageRate(card);
    if(identity.provider!==card.provider||identity.model_id!==card.model_id)return {status:'unknown',reason:'rate_identity_mismatch'};
    const at=instant(identity.dispatched_at);
    if(at<instant(card.effective_from)||at>=instant(card.effective_until))return {status:'unknown',reason:'rate_out_of_range'};
    // Beijing has no DST; explicit UTC+08 avoids dependence on the process timezone.
    const local=new Date(at+8*60*60*1000),date=local.toISOString().slice(0,10),minute=local.getUTCHours()*60+local.getUTCMinutes();
    if(date<card.calendar.from||date>=card.calendar.until)return {status:'unknown',reason:'calendar_out_of_range'};
    const peak=card.calendar.workdays.includes(date)&&card.peak_windows.some(([a,b])=>minute>=a&&minute<b),slot=peak?'peak':'off_peak',p=card[slot];
    if(!usage)return {status:'unknown',reason:'usage_missing'};
    const input=usageInteger(usage.input_tokens),output=usageInteger(usage.output_tokens);
    const cached=usage.cached_input_tokens===null&&p.input===p.cached_input?0n:usageInteger(usage.cached_input_tokens);
    if(cached>input||usage.reasoning_tokens!=null&&usageInteger(usage.reasoning_tokens)>output)throw Error('USAGE_COUNTS_CONFLICT');
    // Rates have scale 10^10, and per-million normalization adds 10^6.
    const cost=(input-cached)*priceUnits(p.input)+cached*priceUnits(p.cached_input)+output*priceUnits(p.output);
    return {status:'priced',cost_units:cost.toString(),slot,rate_version:card.version};
  }catch{return {status:'unknown',reason:'usage_or_rate_invalid'};}
}
export function usagePoints(costUnits:string,multiplierBps:string,capPoints:string|null=null):bigint {
  if(!/^(0|[1-9][0-9]{0,79})$/.test(costUnits))throw Error('USAGE_COST_INVALID');
  const k=usageInteger(multiplierBps),cap=capPoints===null?null:usageInteger(capPoints);
  if(k===0n)throw Error('USAGE_MULTIPLIER_REQUIRED');
  const n=BigInt(costUnits)*k*100n,d=USAGE_COST_SCALE*10000n,points=(n+d-1n)/d;
  return cap===null||points<cap?points:cap;
}
export function usageCostCny(costUnits:string):string {
  if(!/^(0|[1-9][0-9]{0,79})$/.test(costUnits))throw Error('USAGE_COST_INVALID');
  const digits=costUnits.padStart(17,'0');return (digits.slice(0,-16)+'.'+digits.slice(-16)).replace(/0+$/,'').replace(/\.$/,'');
}
