/** Shared official rich-layout tool client. No chat model or alternate base URL. */
const LIMIT=16*1024*1024;
export function validOcrReceipt(value:any){return value&&!value.error&&value.object==='ocr.result'&&value.page_count===1&&Array.isArray(value.pages)&&value.pages.length===1&&value.pages[0].index===0&&typeof value.pages[0].text==='string'&&['stop','length'].includes(value.pages[0].finish_reason);}
// Keep the existing transport error codes stable for QA callers and cached logs.
export async function recognizePdfPage(bytes:Buffer,key:string,signal:AbortSignal|undefined,fetcher:typeof fetch=fetch){
 if(!bytes.length||bytes.length>100*1024*1024)throw Error('QA_OCR_INPUT_LIMIT');
 const form=new FormData();form.set('purpose','rich_layout_recognition');form.set('file',new Blob([new Uint8Array(bytes)],{type:'application/pdf'}),'page.pdf');
 const timeout=AbortSignal.timeout(180000);
 const response=await fetcher('https://api.deepseek.com/v1/tools/ocr',{method:'POST',headers:{Authorization:`Bearer ${key}`},body:form,redirect:'error',signal:signal?AbortSignal.any([signal,timeout]):timeout});
 if(!response.ok||!response.body)throw Error('QA_OCR_HTTP_FAILED');
 const reader=response.body.getReader(),chunks:Uint8Array[]=[];let size=0;
 try{while(true){const {value,done}=await reader.read();if(done)break;size+=value.byteLength;if(size>LIMIT)throw Error('QA_OCR_RESPONSE_LIMIT');chunks.push(value);}}
 finally{await reader.cancel().catch(()=>{});}
 const value=JSON.parse(Buffer.concat(chunks).toString('utf8'));
 if(!validOcrReceipt(value))throw Error('QA_OCR_RESPONSE_INVALID');
 return value as {id?:string;object:string;page_count:1;pages:Array<{index:0;text:string;finish_reason:'stop'|'length'}>;usage?:unknown};
}
