import type {Pool} from 'pg';
import type {DirectRouteTally} from '@bondbuddy/contracts';
import {directCommandCategory} from './direct-command-metrics.js';

type Route = Pick<DirectRouteTally,'route'|'reasoning_effort'>;
type Config = {model_provider:string;model_id:string;reasoning_effort:string|null;direct_reasoning_effort?:string};
type Inventory = {'update-inventory.json':{items:{id:string;type:string;priority?:string|null}[]};
  'worklist-state.json':{items:Record<string,{disposition?:string}>}};
type TypeUsage = {requests:number;resolved_items:number;requests_per_resolved_item:number|null};

export function effectiveDirectRoute(config:Config):Route {
  const provider=config.model_provider==='copilot_enterprise'?'copilot':config.model_provider;
  return {route:provider+'/'+config.model_id,reasoning_effort:config.direct_reasoning_effort??config.reasoning_effort??''};
}

/** Count an upstream request once. Share a mixed batch equally among its distinct item IDs. */
export class ActiveRouteRequests {
  private active=new Set<string>();
  private counts=new Map<string,number>();
  private total=0;
  constructor(private readonly route:Route) {}
  request() {
    this.total++;
    for(const id of this.active)this.counts.set(id,(this.counts.get(id)??0)+1/this.active.size);
  }
  tool(item:Record<string,unknown>) {
    if(item.type!=='command_execution'||item.exit_code!==0||typeof item.command!=='string')return;
    const category=directCommandCategory(item.command);
    if(!['bb_read:next_batch','bb_read:item','bb_decide'].includes(category))return;
    let data;
    try{data=JSON.parse(String(item.aggregated_output));}catch{this.active.clear();return;}
    if(category==='bb_decide'){
      if(Array.isArray(data?.accepted)){for(const id of data.accepted)this.active.delete(id);}
      else this.active.clear();
      return;
    }
    const ids:unknown[]=category==='bb_read:next_batch'&&Array.isArray(data?.items)
      ?data.items.map((row:{item?:unknown}|null)=>row?.item)
      :category==='bb_read:item'?[item.command.match(/--item(?:\s+|=)['"]?(I\d+)\b/)?.[1]]:[];
    this.active=new Set(ids.filter((id):id is string=>typeof id==='string'&&/^I\d{1,12}$/.test(id)));
  }
  snapshot():DirectRouteTally {return {...this.route,requests:this.total,by_item:Object.fromEntries(this.counts)};}
}

export function finishRouteObservation(route:Route,runId:string,files:Inventory,tallies:DirectRouteTally[]) {
  // The trusted inventory assigns types. Unread/unknown/host IDs cannot become observations.
  const items=files['update-inventory.json'].items.filter(i=>!!i.priority);
  const state=files['worklist-state.json'].items;
  const counts=new Map<string,number>();
  let total=0;
  for(const sample of tallies){
    if(sample.route!==route.route||sample.reasoning_effort!==route.reasoning_effort)continue;
    total+=sample.requests;
    for(const [id,n] of Object.entries(sample.by_item))counts.set(id,(counts.get(id)??0)+n);
  }
  const byType:Record<string,TypeUsage>={};
  const incomplete=new Set<string>();
  let assigned=0;
  for(const item of items){
    const type=byType[item.type]??={requests:0,resolved_items:0,requests_per_resolved_item:null};
    const count=counts.get(item.id)??0;
    type.requests+=count;
    assigned+=count;
    const disposition=state[item.id]?.disposition;
    if(disposition && disposition!=='pending' && disposition!=='host_final'){
      type.resolved_items++;
      if(count===0)incomplete.add(item.type);
    }
  }
  for(const [kind,bucket] of Object.entries(byType)){
    if(bucket.resolved_items && !incomplete.has(kind))
      bucket.requests_per_resolved_item=bucket.requests/bucket.resolved_items;
  }
  return {...route,run_id:runId,requests:total,unattributed_requests:Math.max(0,total-assigned),by_type:byType};
}

export async function recentDirectRuns(pool:Pool,route:Route,currentRun:string){
  const res=await pool.query(`SELECT observation FROM (
    SELECT DISTINCT ON (r.id) r.id,r.updated_at,j.checkpoint#>'{stages,word_delivery_pair,route_observation}' observation
    FROM bb_runs r JOIN bb_jobs j ON j.run_id=r.id AND j.owner_user_id=r.owner_user_id
    WHERE r.state IN ('succeeded','test_completed') AND r.id<>$1
      AND j.checkpoint#>>'{stages,word_delivery_pair,route_observation,route}'=$2
      AND j.checkpoint#>>'{stages,word_delivery_pair,route_observation,reasoning_effort}'=$3
    ORDER BY r.id,j.updated_at DESC,j.id DESC
  ) completed ORDER BY updated_at DESC,id DESC LIMIT 5`,[currentRun,route.route,route.reasoning_effort]);
  return res.rows.map(row=>row.observation);
}

export async function observedDirectRequests(pool:Pool,owner:string,run:string,files:Inventory,route:Route) {
  // Each persisted runtime is unique by attempt_id. Read it again on a delivery retry.
  const {rows}=await pool.query(`SELECT direct_docx_budget->'route_tally' AS tally FROM bb_model_call_attempt_runtime
    WHERE owner_user_id=$1 AND run_id=$2 AND direct_docx_budget ? 'route_tally'`,[owner,run]);
  const summary=finishRouteObservation(route,run,files,rows.map(row=>row.tally));
  return summary.requests?summary:undefined;
}
