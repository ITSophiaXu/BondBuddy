/** Independent of lossy UI progress. Callers stop execution on persistent failure/overflow. */
export function createExecutionEvidenceWriter(onFailure:(kind:string,seq:number,error?:unknown)=>void,options:{maxPending?:number;retryDelays?:number[]}={}) {
  let tail=Promise.resolve(),pending=0,closed=false;
  const delays=options.retryDelays??[100,500];const max=options.maxPending??2048;
  return {
    enqueue(kind:string,seq:number,write:()=>Promise<void>){
      if(closed||pending>=max){onFailure(kind,seq,Object.assign(Error('queue unavailable'),{code:'MODEL_EVIDENCE_QUEUE_OVERFLOW'}));return false;}
      pending++;tail=tail.then(async()=>{
        try{for(let n=0;;n++){try{await write();break;}catch(error){if(n>=delays.length){onFailure(kind,seq,error);break;}await new Promise(r=>setTimeout(r,delays[n]));}}}
        finally{pending--;}
      });return true;
    },
    async drain(){closed=true;await tail;},
  };
}
