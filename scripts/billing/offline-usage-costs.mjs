// Read-only, local input only. Never contacts a model, wallet or supplier account.
import {readFileSync,writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {priceUsage,usageCostCny} from '../../packages/contracts/dist/usage-pricing.js';
export function summarizeUsage(records,card){
 const seen=new Map(),runs=new Map();let known=0n,unknown=0,duplicates=0,conflicts=0;
 for(const row of records){
  const key=row.attempt_id&&Number.isInteger(row.seq)?row.attempt_id+':'+row.seq:null;
  if(!key){unknown++;continue;}
  const fingerprint=JSON.stringify(row);
  if(seen.has(key)){if(seen.get(key)===fingerprint)duplicates++;else {conflicts++;throw Error('Conflicting request identity: '+key);}continue;}seen.set(key,fingerprint);
  const run=runs.get(row.run_id)??{run_id:row.run_id,requests:0,priced:0,unknown:0,cost_units:0n};run.requests++;
  const result=row.upstream_attempted===true&&row.usage_parse==='ok'&&row.dispatched_at
   ?priceUsage(card,{provider:row.provider,model_id:row.model_id,dispatched_at:row.dispatched_at},row)
   :{status:'unknown',reason:'unverified_request_or_dispatch'};
  if(result.status==='priced'){known+=BigInt(result.cost_units);run.cost_units+=BigInt(result.cost_units);run.priced++;}else{unknown++;run.unknown++;}
  runs.set(row.run_id,run);
 }
 return {version:'usage-shadow-v1',supplier_invoice:false,input_rows:records.length,unique_requests:seen.size,unknown_requests:unknown,duplicate_rows:duplicates,conflicts,
  known_cost_cny:usageCostCny(String(known)),cost_complete:unknown===0,
  runs:[...runs.values()].map(v=>({...v,cost_units:String(v.cost_units),known_cost_cny:usageCostCny(String(v.cost_units))})),
  notice:'Historical dispatch/rate/usage gaps stay unknown. This is measured usage times the supplied tariff, not an invoice, successful-delivery benchmark, or profit validation.'};
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 const [usagePath,cardPath,outputPath]=process.argv.slice(2);if(!usagePath||!cardPath||!outputPath)throw Error('Usage: node offline-usage-costs.mjs local-records.json local-card.json local-report.json');
 const usage=readFileSync(usagePath),rates=readFileSync(cardPath),records=JSON.parse(usage),card=JSON.parse(rates);
 if(!Array.isArray(records))throw Error('Expected request array');
 const report={...summarizeUsage(records,card),rate_version:card.version,input_sha256:createHash('sha256').update(usage).digest('hex'),rate_sha256:createHash('sha256').update(rates).digest('hex')};
 writeFileSync(outputPath,JSON.stringify(report,null,2)+'\n',{flag:'wx'});
 console.log(JSON.stringify({unique_requests:report.unique_requests,unknown_requests:report.unknown_requests,cost_complete:report.cost_complete}));
}
