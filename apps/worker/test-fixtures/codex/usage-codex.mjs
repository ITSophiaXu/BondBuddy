// SYNTHETIC. Refuses all non-loopback hosts; never uses credentials.
let prompt='';for await(const b of process.stdin)prompt+=b;
const args=process.argv.slice(2),arg=args.find(x=>x.includes('.base_url='));
const base=JSON.parse(arg.slice(arg.indexOf('=')+1));
if(new URL(base).hostname!=='127.0.0.1')throw Error('LOCAL_SYNTHETIC_ONLY');
const out=x=>process.stdout.write(JSON.stringify(x)+'\n');
out({type:'thread.started',thread_id:'synthetic-usage-thread'});
const count=Number(prompt.match(/REQUESTS:(\d+)/)?.[1]??2);
for(let i=0;i<count;i++){
 const res=await fetch(base+'/responses',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({model:'synthetic',input:'synthetic document',max_output_tokens:10000})});
 await res.text();
 if(!res.ok){await new Promise(resolve=>setTimeout(resolve,30000));process.exit(1);}
}
out({type:'item.completed',item:{type:'agent_message',text:'{"answer":"synthetic","n":1}'}});
out({type:'turn.completed',usage:{input_tokens:100,output_tokens:10}});
