import type {FastifyInstance} from 'fastify';
import type {Pool} from 'pg';
import {reconcilePendingUsageBilling} from './usage-billing.js';
export function installUsageBillingMaintenance(app:FastifyInstance,pool:Pool){
 let timer:ReturnType<typeof setInterval>|undefined,running:Promise<unknown>|undefined,stopping=false;
 const tick=()=>{if(stopping||running)return;running=reconcilePendingUsageBilling(pool).catch(()=>undefined).finally(()=>{running=undefined;});};
 app.addHook('onListen',async()=>{tick();timer=setInterval(tick,10000);timer.unref();});
 app.addHook('onClose',async()=>{stopping=true;if(timer)clearInterval(timer);await running;});
}
