import {constants} from 'node:fs';
import {chmod,copyFile,lstat,mkdir,readdir,readFile,realpath,writeFile} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {digest} from '@bondbuddy/api/data';

const entries=['read_material','word_patch','pdf_pages','direct_batch','financial_occurrences'];
/** Preserve package ancestry and discover every trusted runtime module, including
 * dependencies in sibling BondBuddy packages. Task inputs never select code. */
export async function copyDirectAuthoringHelpers(pythonRoot:string,cwd:string,originals:Map<string,string>):Promise<void>{
  const base=resolve(pythonRoot);
  async function copy(relative:string):Promise<void>{
    const source=join(base,relative),stat=await lstat(source);
    if(stat.isSymbolicLink()||await realpath(source)!==resolve(source))throw Error('WORD_OUTPUT_UNSAFE');
    const target=join(cwd,relative);
    if(stat.isDirectory()){
      await mkdir(target,{mode:0o700});
      for(const entry of (await readdir(source)).sort()){
        if(entry==='__pycache__')continue;
        await copy(relative+'/'+entry);
      }
    }else if(stat.isFile()&&/\.(py|json)$/.test(relative)){
      if(stat.nlink!==1)throw Error('WORD_OUTPUT_UNSAFE');
      await copyFile(source,target,constants.COPYFILE_EXCL);await chmod(target,0o400);
      originals.set(relative,digest(await readFile(target)));
    }else if(!stat.isFile())throw Error('WORD_OUTPUT_UNSAFE');
  }
  for(const name of (await readdir(base)).sort()){
    if(!/^bondbuddy_[a-z0-9_]+$/.test(name))continue;
    await copy(name);
  }
  // Retain documented root CLI/import names while executing in the package.
  for(const name of entries){
    const content=Buffer.from(`"""Task compatibility entry; implementation stays in its package."""\nif __name__ == '__main__':\n    import runpy\n    runpy.run_module('bondbuddy_file_authoring.${name}', run_name='__main__')\nelse:\n    from bondbuddy_file_authoring.${name} import *\n`);
    const path=name+'.py';await writeFile(join(cwd,path),content,{flag:'wx',mode:0o400});originals.set(path,digest(content));
  }
}