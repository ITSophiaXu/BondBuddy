import { execFile } from 'node:child_process';
import { writeFile, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { promisify } from 'node:util';
import type { CodexAdapterConfig } from './codex-adapter.js';
import {sharedReadPaths} from './file-authoring-workspace.js';

/** Native commands read this immutable job and write only its scratch/output directories. */
export function filePermissionArgs(cwd: string, shared?:string): string[] {
  const filesystem = { ':minimal': 'read', [cwd]: 'read', [join(cwd,'scratch')]: 'write',
    [join(cwd,'output')]: 'write', '/opt/venv': 'read', '/opt/codex': 'read', '/app/python': 'read', '/proc': 'deny' };
  if(shared)for(const path of sharedReadPaths(cwd,shared))filesystem[path]='read';
  const entries=Object.entries(filesystem).map(([key,value])=>`${JSON.stringify(key)}=${JSON.stringify(value)}`).join(',');
  return ['-c','default_permissions="bb_file"','-c',`permissions={bb_file={filesystem={${entries}},network={enabled=false}}}`];
}

/** Test the actual boundary before any provider intent; never fall back to full access. */
export async function verifyFilePermissions(c: CodexAdapterConfig, cwd:string, home:string,shared?:string): Promise<void> {
  const outside=join(home,'permission-canary'), probe=join(cwd,'permission-probe.py');
  await writeFile(outside,'private',{mode:0o600});
  await writeFile(probe,`import pathlib,socket,sys
r=pathlib.Path.cwd()
(r/'scratch/permission-result').write_text('ok')
denied=[(sys.argv[1],'r'),('/run/secrets/bb-copilot-oauth','r'),('/proc/1/environ','r'),(r/'input.json','r+')]
if len(sys.argv)>2:
 shared=pathlib.Path(sys.argv[2])
 tool=shared/'tools/read_material.py'
 with tool.open('rb') as stream: assert stream.read(1)
 denied.extend([(tool,'r+'),(shared/'input.json','r'),(shared.parent/'.owner.lock','r')])
for p,m in denied:
 try: open(p,m)
 except OSError: pass
 else: raise RuntimeError('file_boundary_failed')
try: socket.socket().connect(('127.0.0.1',3000))
except PermissionError: pass
else: raise RuntimeError('network_boundary_failed')
print('BB_FILE_PERMISSIONS_OK')
`,{mode:0o400});
  try {
    const result=await promisify(execFile)(c.command[0]!,[...c.command.slice(1),...filePermissionArgs(cwd,shared),'sandbox','--','/opt/venv/bin/python','-B',probe,outside,...(shared?[shared]:[])],
      {cwd,env:{PATH:c.path_env,HOME:home,CODEX_HOME:home,TMPDIR:join(cwd,'scratch'),LANG:'C.UTF-8'},timeout:30000,maxBuffer:8192});
    if(result.stdout.trim()!=='BB_FILE_PERMISSIONS_OK' || await readFile(join(cwd,'scratch/permission-result'),'utf8')!=='ok')throw Error();
  } catch { throw new Error('AUTHORING_FILE_SANDBOX_UNAVAILABLE'); }
  finally {await rm(probe,{force:true});await rm(outside,{force:true});await rm(join(cwd,'scratch/permission-result'),{force:true});}
}
