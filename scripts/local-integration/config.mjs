import {fileURLToPath} from 'node:url';
import {resolve, join} from 'node:path';
import {existsSync,readFileSync} from 'node:fs';
import {isolationProfile} from './isolation-profile.mjs';

export const repo=resolve(fileURLToPath(new URL('../..',import.meta.url)));
export const root=resolve(process.env.BB_LOCAL_RUNTIME_ROOT||resolve(repo,'..'));
export const instance=process.env.BB_LOCAL_INSTANCE||'20261012';
const profile=isolationProfile(instance,process.env.BB_LOCAL_PORT_BASE);
if(!profile.known&&!process.env.BB_LOCAL_RUNTIME_ROOT)throw Error('New validation instance requires an independent runtime root');
export const directInstance=profile.direct;
const update=instance==='update-20261020';
export const workerImage=`bondbuddy-local-worker:${instance}`;
export const runtime=join(root,`work/local-integration-runtime-${instance}`);
export const binaries=process.env.BB_LOCAL_DEPENDENCY_ROOT||join(root,'work/local-ux-runtime/node_modules');
export const pgBin=join(binaries,'@embedded-postgres/windows-x64/native/bin');
export const ports=profile.ports;
export const baseURL=`http://localhost:${ports.web}`;
export const databaseURL=`postgresql://bondbuddy_integration@127.0.0.1:${ports.postgres}/bb_integration_${instance.replaceAll('-','_')}`;
export const templateURL=databaseURL.replace('/bb_integration_','/bb_integration_template_');
export const terms=`local-integration-${instance}`;
export const blobConnection='DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;BlobEndpoint=http://127.0.0.1:10018/devstoreaccount1;'.replace(':10018/',`:${ports.blob}/`);
export function environment(){
  // Inherit host executable locations, never an ambient production connection or model credential.
  const e={...process.env};
  for(const k of Object.keys(e)) if(/^(BB_|DATABASE_URL$|AZURE_|DEEPSEEK_|OPENAI_|CODEX_HOME$)/i.test(k)) delete e[k];
  const accountFile=join(runtime,'test-accounts.json');
  const directPilot=directInstance&&existsSync(accountFile)
    ? JSON.parse(readFileSync(accountFile,'utf8')).accounts?.find(account=>account.username==='integration_user')?.owner:null;
  const directSlots=directInstance?process.env.BB_LOCAL_DIRECT_UPDATE_SLOTS??'1':null;
  if(directSlots!==null&&!['1','2'].includes(directSlots))throw Error('Local direct update slots must be 1 or 2');
  return {...e,BB_LOCAL_INSTANCE:instance,BB_LOCAL_RUNTIME_ROOT:root,BB_LOCAL_DEPENDENCY_ROOT:binaries,...(!profile.known?{BB_LOCAL_PORT_BASE:String(ports.web)}:{}),NODE_ENV:'development',DATABASE_URL:databaseURL,AZURE_STORAGE_CONNECTION_STRING:blobConnection,
    HOST:'127.0.0.1',PORT:String(ports.api),BB_ALLOWED_ORIGIN:baseURL,BB_TERMS_VERSION:terms,
    BB_API_PROXY_TARGET:`http://127.0.0.1:${ports.api}`,BB_RUN_RUNTIME_ENABLED:'1',BB_PAID_AUTHORING_ENABLED:'1',BB_PAID_REVIEW_ENABLED:'1',
    BB_DEPLOYMENT_TIER:'local',BB_TRIAL_GUARD:'off',BB_WORKER_GROUP:'local-integration',BB_WORKER_CONCURRENCY:'1',BB_WORKER_PARSE_SLOTS:'1',
    ...(directPilot?{BB_DIRECT_DOCX_ENABLED:'1',BB_DIRECT_DOCX_ALLOW_USERS:directPilot,BB_DIRECT_DOCX_WORKER_GROUP:'local-integration-linux'}:{}),
    ...(directSlots?{BB_LOCAL_DIRECT_UPDATE_SLOTS:directSlots}:{}),
    BB_PARSE_CACHE_OCR_VERSION:'local-ocr-disabled-v1',BB_PARSE_CACHE_BASIS_VERSION:'local-native-v1',
    BB_REPO_ROOT:repo,BB_PYTHON:join(process.env.USERPROFILE,'/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'),
    BB_PYTHON_BIN:join(process.env.USERPROFILE,'/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'),
    BB_PARSE_STAGING_DIR:join(runtime,'data/parse'),BB_CODEX_WORK_ROOT:join(runtime,'data/model'),
    BB_UPLOAD_SPOOL_DIR:join(runtime,'data/spool'),BB_LOG_NDJSON_PATH:join(runtime,'worker-events.ndjson'),
    BB_CODEX_AUTHORING_TIMEOUT_MS:'18000000'};
}
