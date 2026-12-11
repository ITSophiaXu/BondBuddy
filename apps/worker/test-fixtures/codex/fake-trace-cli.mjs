// Synthetic permission handshake for the journal/trace test, not a sandbox security test.
import {writeFileSync} from 'node:fs';
if(process.argv.includes('sandbox')){writeFileSync('scratch/permission-result','ok');console.log('BB_FILE_PERMISSIONS_OK');}
else await import('./fake-codex.mjs');
