// Synthetic provider and permission preflight for durable-journal ordering tests.
// This does not validate the OS sandbox or call any supplier.
import assert from 'node:assert/strict';
import {writeFileSync} from 'node:fs';
import {join} from 'node:path';
const args=process.argv.slice(2);
if(args.includes('sandbox')){
  writeFileSync('scratch/permission-result','ok');
  console.log('BB_FILE_PERMISSIONS_OK');
}else{
  assert.ok(args.includes('exec'));
  let prompt='';for await(const chunk of process.stdin)prompt+=chunk;
  assert.equal(prompt.trim(),'SCENARIO:file_done');
  const cwd=args[args.indexOf('--cd')+1];
  writeFileSync(join(cwd,'output/fixture.txt'),'synthetic file');
  console.log(JSON.stringify({type:'item.completed',item:{type:'agent_message',text:'Synthetic table repair complete.'}}));
  console.log(JSON.stringify({type:'turn.completed',usage:{input_tokens:10,output_tokens:5}}));
}
