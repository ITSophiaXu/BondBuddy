import test from 'node:test';
import assert from 'node:assert/strict';
import {isUsagePlatformFault,usageRequestBillable,USAGE_PLATFORM_FAULT_CODES} from './usage-billing.js';
test('only explicit platform failures qualify for a task refund',()=>{
 for(const code of ['MODEL_CANCELLED','MODEL_USAGE_ADMISSION_BLOCKED','USER_PAUSED','CREDITS_INSUFFICIENT','MODEL_USAGE_PENDING',null])assert.equal(isUsagePlatformFault(code),false,String(code));
 for(const code of USAGE_PLATFORM_FAULT_CODES)assert.equal(isUsagePlatformFault(code),true,code);
});
test('resumed tasks exempt one reread then bill new work; platform-failure repairs remain free',()=>{
 assert.equal(usageRequestBillable(false,1,1),true);assert.equal(usageRequestBillable(false,2,1),false);
 assert.equal(usageRequestBillable(false,2,2),true);assert.equal(usageRequestBillable(false,3,2),true);
 assert.equal(usageRequestBillable(true,1,1),false);assert.equal(usageRequestBillable(true,2,2),false);
});
