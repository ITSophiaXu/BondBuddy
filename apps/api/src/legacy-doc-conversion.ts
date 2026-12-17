import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {mkdtemp,mkdir,readdir,rm,stat} from 'node:fs/promises';
import {createReadStream} from 'node:fs';
import {createHash} from 'node:crypto';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import type {Pool,PoolClient} from 'pg';
import {LEGACY_DOC_MEDIA_TYPE,CONVERTED_DOCX_MEDIA_TYPE,LEGACY_DOC_CONVERTER_VERSION,M1_UPLOAD_LIMITS,LEGACY_XLS_MEDIA_TYPE,CONVERTED_XLSX_MEDIA_TYPE,LEGACY_XLS_CONVERTER_VERSION,type LegacyOfficeSource} from '@bondbuddy/contracts';
import {Problem,putBlobFile,readBlobToFile,transaction,type PrivateBlobs,type BlobDigest} from './data.js';
import {lockStorageObject} from './storage-object-lock.js';
import {inspectMaterialUploadFileDetailed,UploadSafetyError} from './upload-safety.js';
import {reserveSpool,spoolDirectory} from './upload-spool.js';
import type {PreparedUpload} from './complete-upload.js';

export type DocSource=LegacyOfficeSource&{object_key:string};
export type NormalizedDoc={filename:string;mediaType:typeof CONVERTED_DOCX_MEDIA_TYPE|typeof CONVERTED_XLSX_MEDIA_TYPE;objectKey:string;byteSize:number;sha256:string;sourceDocument:DocSource};
const execute=promisify(execFile),repo=resolve(fileURLToPath(new URL('../../../',import.meta.url)));
export async function convertLegacyDocFile(source:string,destination:string){
 try{
  const {stdout}=await execute(process.env.BB_LEGACY_DOC_PYTHON??process.env.BONDBUDDY_WORD_PYTHON??'python3',[join(repo,'python','bondbuddy_legacy_doc.py'),source,destination],
   {timeout:110000,killSignal:'SIGTERM',maxBuffer:8192,env:{PATH:process.env.PATH,PYTHONIOENCODING:'utf-8'}});
  if(JSON.parse(stdout.trim()).version!==LEGACY_DOC_CONVERTER_VERSION)throw Error('invalid converter receipt');
 }catch(error){
  let code='';try{code=JSON.parse(String((error as {stdout?:string}).stdout??'')).error;}catch{}
  if(code==='LEGACY_DOC_CONVERTER_UNAVAILABLE'||(error as {code?:string}).code==='ENOENT')throw new Problem(503,'DATA_UNAVAILABLE','Legacy Word conversion is temporarily unavailable');
  if(code==='LEGACY_DOC_ENCRYPTED')throw new Problem(422,'MATERIAL_ENCRYPTED','旧版 Word 文件已加密，请提供未加密副本。');
  throw new Problem(422,'MATERIAL_CONVERSION_FAILED','旧版 Word 自动转换未完成。请用 Word 或 WPS 打开文件，另存为 .docx 后重新上传；请勿仅修改后缀。');
 }
}
export async function convertLegacyXlsFile(source:string,destination:string){
 try{
  const {stdout}=await execute(process.env.BB_LEGACY_XLS_PYTHON??process.env.BB_LEGACY_DOC_PYTHON??process.env.BONDBUDDY_WORD_PYTHON??'python3',[join(repo,'python','bondbuddy_legacy_xls.py'),source,destination],{timeout:110000,killSignal:'SIGTERM',maxBuffer:8192,env:{PATH:process.env.PATH,PYTHONIOENCODING:'utf-8'}});
  if(JSON.parse(stdout.trim()).version!==LEGACY_XLS_CONVERTER_VERSION)throw Error('invalid converter receipt');
 }catch(error){
  let code='';try{code=JSON.parse(String((error as {stdout?:string}).stdout??'')).error;}catch{}
  if(code==='LEGACY_XLS_CONVERTER_UNAVAILABLE'||(error as {code?:string}).code==='ENOENT')throw new Problem(503,'DATA_UNAVAILABLE','Excel 转换服务暂不可用，请稍后重试。');
  if(code==='LEGACY_XLS_ENCRYPTED')throw new Problem(422,'MATERIAL_ENCRYPTED','旧版 Excel 文件已加密，请提供未加密副本。');
  throw new Problem(422,'MATERIAL_XLS_CONVERSION_FAILED',code==='LEGACY_XLS_DATA_CHANGED'?'旧版 Excel 转换后数据或公式发生变化，未采用转换稿。请用 Excel 或 WPS 打开原文件，另存为 .xlsx 后重新上传；请勿仅修改后缀。':'旧版 Excel 自动转换未完成。请用 Excel 或 WPS 打开文件，另存为 .xlsx 后重新上传；请勿仅修改后缀。');
 }
}
function spec(u:any){return u.declared_media_type===LEGACY_XLS_MEDIA_TYPE?{raw:LEGACY_XLS_MEDIA_TYPE,modern:CONVERTED_XLSX_MEDIA_TYPE,version:LEGACY_XLS_CONVERTER_VERSION,extension:'.xlsx',original:'.xls',convert:convertLegacyXlsFile}:{raw:LEGACY_DOC_MEDIA_TYPE,modern:CONVERTED_DOCX_MEDIA_TYPE,version:LEGACY_DOC_CONVERTER_VERSION,extension:'.docx',original:'.doc',convert:convertLegacyDocFile};}
function source(u:any):DocSource{return {filename:u.filename,media_type:spec(u).raw,byte_size:Number(u.byte_size),sha256:u.sha256.trim(),object_key:u.object_key,converter_version:spec(u).version} as DocSource;}
function normalize(u:any,key:string,proof:BlobDigest):NormalizedDoc{return {filename:u.filename.replace(/\.(doc|xls)$/i,spec(u).extension),mediaType:spec(u).modern,objectKey:key,byteSize:proof.byteSize,sha256:proof.sha256,sourceDocument:source(u)};}
/** Runs on the existing durable confirmation lane, outside the project transaction. */
export async function prepareConvertedDocUpload(pool:Pool,blobs:PrivateBlobs,u:any,b:{byte_size:number;sha256:string},beforeRead?:(m:any)=>Promise<void>):Promise<PreparedUpload>{
 const confirmation=(await pool.query('SELECT * FROM bb_upload_confirmations WHERE owner_user_id=$1 AND project_id=$2 AND upload_id=$3 AND state IN (\'queued\',\'verifying\')',[u.owner_user_id,u.project_id,u.id])).rows[0];
 if(!confirmation)throw new Problem(503,'DATA_UNAVAILABLE','Legacy Office uploads require the background confirmation lane');
 const format=spec(u);
 const release=reserveSpool(2*b.byte_size+2*M1_UPLOAD_LIMITS.fileBytes);let directory:string|undefined,connection:PoolClient|undefined,locked=false;
 try{
  connection=await pool.connect();
  // One bounded conversion globally; a busy slot returns to the leased retry queue.
  locked=(await connection.query("SELECT pg_try_advisory_lock(hashtextextended('bb-legacy-doc-conversion-v1',0)) AS locked")).rows[0].locked;
  if(!locked)throw new Problem(503,'DATA_UNAVAILABLE','Legacy Office conversion capacity is busy');
  await mkdir(spoolDirectory(),{recursive:true,mode:0o700});
  // Only the lock holder creates a conversion directory; stale crash leftovers
  // in this dedicated prefix can therefore be removed without touching a live job.
  for(const entry of await readdir(spoolDirectory(),{withFileTypes:true}))if(entry.name.startsWith('bb-doc-conversion-')&&entry.isDirectory())await rm(join(spoolDirectory(),entry.name),{recursive:true,force:true});
  directory=await mkdtemp(join(spoolDirectory(),'bb-doc-conversion-'));
  const raw=join(directory,'source'+format.original),proof=await readBlobToFile(blobs,u.object_key,raw,M1_UPLOAD_LIMITS.fileBytes);
  if(!proof||proof.sha256!==b.sha256||proof.byteSize!==b.byte_size)throw new Problem(422,'MATERIAL_CONTENT_MISMATCH','Stored original differs from the upload');
  const prepared:PreparedUpload={proofs:{[u.object_key]:proof},source:{objectKey:u.object_key,mediaType:format.raw,signatureAssessment:null,excepted:false}};
  const existing=(await pool.query("SELECT * FROM bb_material_versions WHERE owner_user_id=$1 AND project_id=$2 AND role=$3 AND deleted_at IS NULL AND source_document->>'sha256'=$4 AND source_document->>'converter_version'=$5 ORDER BY persisted_at,id LIMIT 1",[u.owner_user_id,u.project_id,u.role,b.sha256,format.version])).rows[0];
  if(existing){
   await beforeRead?.(existing);
   const saved=await readBlobToFile(blobs,existing.object_key,null,M1_UPLOAD_LIMITS.fileBytes);
   if(!saved||saved.sha256!==existing.sha256.trim()||saved.byteSize!==Number(existing.byte_size))throw new Problem(503,'DATA_UNAVAILABLE','Converted material is temporarily unavailable');
   prepared.proofs[existing.object_key]=saved;
   prepared.normalized={...normalize(u,existing.object_key,saved),filename:existing.filename,sourceDocument:existing.source_document};
   return prepared;
  }
  const cache=(await pool.query("SELECT c.conversion_result FROM bb_upload_confirmations c WHERE c.owner_user_id=$1 AND c.project_id=$2 AND c.sha256=$3 AND c.upload_identity->>'role'=$4 AND c.conversion_result->>'converter_version'=$5 AND NOT EXISTS(SELECT 1 FROM bb_storage_tombstones t WHERE t.object_key=c.conversion_result->>'object_key') AND NOT EXISTS(SELECT 1 FROM bb_material_versions m WHERE m.object_key=c.conversion_result->>'object_key' AND m.deleted_at IS NOT NULL) ORDER BY c.updated_at DESC,c.upload_id LIMIT 1",[u.owner_user_id,u.project_id,b.sha256,u.role,format.version])).rows[0]?.conversion_result;
  const key=cache?.object_key??u.object_key+'/converted-'+format.version+format.extension;
  await transaction(pool,async client=>{
   // Purge takes the same object lock. Never revive a queued/deleted cache object.
   await lockStorageObject(client,u.owner_user_id,key);
   if((await client.query('SELECT 1 FROM bb_storage_tombstones WHERE object_key=$1',[key])).rowCount)throw new Problem(503,'DATA_UNAVAILABLE','Conversion cache was retired; retry with a fresh object');
   await client.query("UPDATE bb_upload_confirmations SET canonical_object_keys=CASE WHEN $4=ANY(canonical_object_keys) THEN canonical_object_keys ELSE array_append(canonical_object_keys,$4) END WHERE owner_user_id=$1 AND project_id=$2 AND upload_id=$3 AND state IN ('queued','verifying')",[u.owner_user_id,u.project_id,u.id,key]);
  });
  let converted=await readBlobToFile(blobs,key,null,M1_UPLOAD_LIMITS.fileBytes);
  if(converted){
   if(!cache||cache.sha256!==converted.sha256||Number(cache.byte_size)!==converted.byteSize)throw new Problem(503,'DATA_UNAVAILABLE','Converted object identity is unavailable');
  }else{
   const path=join(directory,'converted'+format.extension);await format.convert(raw,path);
   const size=(await stat(path)).size;
   try{await inspectMaterialUploadFileDetailed(path,size,format.modern);}
   catch(error){
    if(error instanceof UploadSafetyError&&error.status<500)throw new Problem(422,format.raw===LEGACY_XLS_MEDIA_TYPE?'MATERIAL_XLS_CONVERSION_FAILED':'MATERIAL_CONVERSION_FAILED',format.raw===LEGACY_XLS_MEDIA_TYPE?'转换后的 Excel 未通过检查，请用 Excel 或 WPS 另存为 .xlsx 后重新上传；请勿仅修改后缀。':'转换后的 Word 未通过结构检查，请用 Word 或 WPS 另存为 .docx 后重新上传。');
    throw error;
   }
   const hash=createHash('sha256');for await(const chunk of createReadStream(path))hash.update(chunk);converted={sha256:hash.digest('hex'),byteSize:size};
   const metadata={object_key:key,sha256:converted.sha256,byte_size:converted.byteSize,converter_version:format.version};
   // Persist the intended output hash before writing bytes; recovery never trusts an unbound object.
   await pool.query("UPDATE bb_upload_confirmations SET conversion_result=$4::jsonb,updated_at=now() WHERE owner_user_id=$1 AND project_id=$2 AND upload_id=$3 AND state IN ('queued','verifying')",[u.owner_user_id,u.project_id,u.id,JSON.stringify(metadata)]);
   await putBlobFile(blobs,key,path,format.modern);
   const stored=await readBlobToFile(blobs,key,null,M1_UPLOAD_LIMITS.fileBytes);
   if(!stored||stored.sha256!==converted.sha256||stored.byteSize!==converted.byteSize)throw new Problem(503,'DATA_UNAVAILABLE','Converted document storage was not confirmed');
   converted=stored;
  }
  await pool.query("UPDATE bb_upload_confirmations SET conversion_result=$4::jsonb,updated_at=now() WHERE owner_user_id=$1 AND project_id=$2 AND upload_id=$3 AND state IN ('queued','verifying')",[u.owner_user_id,u.project_id,u.id,JSON.stringify({object_key:key,sha256:converted.sha256,byte_size:converted.byteSize,converter_version:format.version})]);
  prepared.normalized=normalize(u,key,converted);prepared.proofs[key]=converted;return prepared;
 }finally{
  if(connection){let failed=false;if(locked)try{await connection.query("SELECT pg_advisory_unlock(hashtextextended('bb-legacy-doc-conversion-v1',0))");}catch{failed=true;}connection.release(failed);}
  try{if(directory)await rm(directory,{recursive:true,force:true});}finally{release();}
 }
}
