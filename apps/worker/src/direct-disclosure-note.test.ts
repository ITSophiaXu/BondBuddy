import assert from 'node:assert/strict';
import test from 'node:test';
import {disclosureNote} from './direct-disclosure-note.js';

test('delivery note carries each qualified determination and each documentary gap separately',()=>{
  const pending=[
    {location:'docx/p/4',id:'ob-1',action:'business_confirmation',label:'质押债券',
      disclosure:'质押债券占比待核对质押明细和同期分母。'},
    {location:'docx/p/4',id:'ob-1',action:'business_confirmation',label:'受限存款',
      disclosure:'受限存款余额待核对受限明细。'},
    {location:'docx/p/7',id:'ob-2',action:'disclosed_source_gap',label:'净利润',period:'2030-09-30',
      reason:'current_field_unverified'},
  ];
  const note=disclosureNote({ok:true,checked:4,issues:[],documentary_gap_count:1,pending,source_issues:[]},[],14);
  for(const row of pending.slice(0,2))assert.equal(note.split(row.disclosure!).length,2);
  assert.match(note,/净利润/);
  assert.match(note,/2030-09-30/);
  assert.match(note,/1 个材料缺口/);
  assert.match(note,/2 项业务判断待确认/);
});
