import type {UsageBillingSnapshot} from '@bondbuddy/contracts';
import {UsageAdmissionFailure,priceUsage} from '@bondbuddy/contracts';
import type {ModelGatewayRequestShape} from './model-gateway.js';
/** Use the verified model hard context for every input, including hidden/image context.
 * The smaller user prepayment is separate; its excess remains platform-borne. */
export function usageRequestUpperBound(s:UsageBillingSnapshot,shape:ModelGatewayRequestShape|null){
 const limits=s.request_limits;
 if(!limits||!shape||shape.analysis!=='parsed'||shape.model!==s.rate.model_id||shape.max_output_tokens===null||shape.max_output_tokens>limits.output_tokens)throw new UsageAdmissionFailure('request_unverifiable');
 // Until the provider tokenizer bound is independently verified use the model hard context.
 const input=limits.context_tokens,output=shape.max_output_tokens;
 const max=(values:string[])=>values.reduce((a,b)=>{const units=(v:string)=>BigInt(v.split('.')[0])*10n**10n+BigInt((v.split('.')[1]??'').padEnd(10,'0'));return units(a)>=units(b)?a:b;});
 const prices={input:max([s.rate.peak.input,s.rate.off_peak.input,s.rate.peak.cached_input,s.rate.off_peak.cached_input]),cached_input:'0',output:max([s.rate.peak.output,s.rate.off_peak.output])};
 const rate={...s.rate,effective_from:s.rate.calendar.from+'T00:00:00+08:00',effective_until:s.rate.calendar.until+'T00:00:00+08:00',off_peak:prices,peak:prices};
 const p=priceUsage(rate,{provider:rate.provider,model_id:rate.model_id,dispatched_at:new Date().toISOString()},{input_tokens:input,cached_input_tokens:0,output_tokens:output});
 if(p.status!=='priced')throw new UsageAdmissionFailure('pricing_unavailable');return p.cost_units;
}
