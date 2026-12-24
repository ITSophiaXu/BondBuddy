// Installed beside a pinned copy of the existing verifier, never loaded from candidate Git.
import {readFileSync} from 'node:fs';
import {verifyReceipt} from './prospectus-quality-gate.mjs';
const {receipt, expected} = JSON.parse(readFileSync(0, 'utf8'));
verifyReceipt(receipt, expected);
process.stdout.write(JSON.stringify({status:'passed'}));
