import test from 'node:test';
import assert from 'node:assert/strict';
import { dataOnlyEditPolicy } from './file-authoring-stage.js';
import type { UnifiedInput } from './unified-input.js';

const PIN={material_id:'src',material_version:1,sha256:'a'.repeat(64)};
const periods=(...ends:string[])=>ends.map(end=>({label:null,end}));

function makeInput(over:{relation?:string|null;market?:string|null;offering?:string|null;
  targetMarket?:string;targetOffering?:string;sourceEnds?:string[];targetEnds?:string[]}={}):UnifiedInput{
  return {manifest:{issuer_name:'中捷通用航空',market:over.targetMarket??'szse',offering:over.targetOffering??'private',
    update_details:{target_reporting_periods:periods(...(over.targetEnds??['2023-12-31','2024-12-31','2025-09-30']))},
    authoring:{previous_output:null,review_result:null,source_prospectuses:[{...PIN,
      relation:over.relation===undefined?'same_issuer':over.relation,
      market:over.market===undefined?'szse':over.market,
      offering:over.offering===undefined?'private':over.offering,
      reporting_periods:periods(...(over.sourceEnds??['2022-12-31','2023-12-31','2024-12-31']))}]}},
    materials:[]} as unknown as UnifiedInput;
}
const source={pin:PIN} as Parameters<typeof dataOnlyEditPolicy>[1];

test('same issuer, same market/offering window slide gets the data-only policy',()=>{
  const policy=dataOnlyEditPolicy(makeInput(),source);
  assert.ok(policy);
  assert.equal(policy.mode,'data_only');
  assert.deepEqual(policy.dropped_period_ends,['2022-12-31']);
  assert.deepEqual(policy.added_period_ends,['2025-09-30']);
});

test('cross-variety adaptation (interbank ppn source, szse private target) is exempt',()=>{
  assert.equal(dataOnlyEditPolicy(makeInput({market:'nafmii',offering:'ppn'}),source),null);
  assert.equal(dataOnlyEditPolicy(makeInput({market:'szse',offering:'public'}),source),null);
});

test('unknown source market or offering disables the policy instead of guessing',()=>{
  assert.equal(dataOnlyEditPolicy(makeInput({market:null}),source),null);
  assert.equal(dataOnlyEditPolicy(makeInput({offering:null}),source),null);
});

test('parent or subsidiary sources are never data-only',()=>{
  assert.equal(dataOnlyEditPolicy(makeInput({relation:'parent'}),source),null);
  assert.equal(dataOnlyEditPolicy(makeInput({relation:'subsidiary'}),source),null);
});

test('no period difference means no policy',()=>{
  assert.equal(dataOnlyEditPolicy(makeInput({sourceEnds:['2024-12-31'],targetEnds:['2024-12-31']}),source),null);
});
