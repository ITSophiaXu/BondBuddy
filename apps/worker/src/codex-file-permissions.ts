import { execFile } from 'node:child_process';
import { writeFile, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { promisify } from 'node:util';
import type { CodexAdapterConfig } from './codex-adapter.js';

/**
 * Native commands read this immutable job and write only its scratch/output directories.
 * `readRoots` are the run's shared input directories (run-workspace.ts): granted read-only, never write.
 */
export function filePermissionArgs(cwd: string, readRoots: readonly string[] = []): string[] {
  const filesystem: Record<string, string> = { ':minimal': 'read', [cwd]: 'read', [join(cwd,'scratch')]: 'write',
    [join(cwd,'output')]: 'write', '/opt/venv': 'read', '/opt/codex': 'read', '/app/python': 'read', '/proc': 'deny' };
  for (const root of readRoots) {
    // A read root inside (or equal to) cwd would shadow the cwd/scratch/output rules; refuse to run instead.
    if (root === cwd || root.startsWith(join(cwd, '/')) || filesystem[root]) throw Error('AUTHORING_FILE_SANDBOX_UNAVAILABLE');
    filesystem[root] = 'read';
  }
  const entries=Object.entries(filesystem).map(([key,value])=>`${JSON.stringify(key)}=${JSON.stringify(value)}`).join(',');
  return ['-c','default_permissions="bb_file"','-c',`permissions={bb_file={filesystem={${entries}},network={enabled=false}}}`];
}

/**
 * Test the actual boundary before any provider intent; never fall back to full access.
 * Each shared read root must be readable (its .read-probe) and must reject a new file.
 */
export async function verifyFilePermissions(c: CodexAdapterConfig, cwd:string, home:string, readRoots: readonly string[] = []): Promise<void> {
  const outside=join(home,'permission-canary'), probe=join(cwd,'permission-probe.py');
  await writeFile(outside,'private',{mode:0o600});
  await writeFile(probe,`import pathlib,socket,sys\nr=pathlib.Path.cwd()\n(r/'scratch/permission-result').write_text('ok')\nfor p,m in [(sys.argv[1],'r'),('/run/secrets/bb-copilot-oauth','r'),('/proc/1/environ','r'),(str(r/'input.json'),'w')]:\n try: open(p,m)\n except OSError: pass\n else: raise RuntimeError('file_boundary_failed')\ntry: socket.socket().connect(('127.0.0.1',3000))\nexcept PermissionError: pass\nelse: raise RuntimeError('network_boundary_failed')\nfor s in sys.argv[2:]:\n if open(s+'/.read-probe').read()!='shared\\n': raise RuntimeError('shared_read_failed')\n try: open(s+'/bb-write-probe','w')\n except OSError: pass\n else: raise RuntimeError('shared_write_boundary_failed')\nprint('BB_FILE_PERMISSIONS_OK')\n`,{mode:0o400});
  try {
    const result=await promisify(execFile)(c.command[0]!,[...c.command.slice(1),...filePermissionArgs(cwd,readRoots),'sandbox','--','/opt/venv/bin/python','-B',probe,outside,...readRoots],
      {cwd,env:{PATH:c.path_env,HOME:home,CODEX_HOME:home,TMPDIR:join(cwd,'scratch'),LANG:'C.UTF-8'},timeout:30000,maxBuffer:8192});
    if(result.stdout.trim()!=='BB_FILE_PERMISSIONS_OK' || await readFile(join(cwd,'scratch/permission-result'),'utf8')!=='ok')throw Error();
  } catch { throw new Error('AUTHORING_FILE_SANDBOX_UNAVAILABLE'); }
  finally {await rm(probe,{force:true});await rm(outside,{force:true});await rm(join(cwd,'scratch/permission-result'),{force:true});}
}
