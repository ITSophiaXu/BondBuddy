import assert from 'node:assert/strict';
import test from 'node:test';
import {isFileAuthoringRecoveryCallId} from './recovery-capture.js';

test('bounded recovery accepts supported authoring calls including table repair',()=>{
  for(const id of ['file-authoring-v1','file-authoring-size-repair-1','file-authoring-size-repair-123',
    'file-authoring-direct-financial-repair-v1','file-authoring-direct-table-repair-v1'])
    assert.equal(isFileAuthoringRecoveryCallId(id),true,id);
});

test('recovery identity remains narrow and matches the entire value',()=>{
  for(const id of [null,undefined,123,{},'review-v1','file-authoring-size-repair-0','file-authoring-size-repair-01',
    'file-authoring-direct-other-repair-v1','file-authoring-direct-table-repair-v2',
    'file-authoring-direct-table-repair-v1-suffix','file-authoring-direct-table-repair-v1\n',
    'file-authoring-direct-table-repair-v1\r\n','prefix-file-authoring-v1','file-authoring-v1 ',
    'file-authoring-size-repair-'+ '1'.repeat(128)])
    assert.equal(isFileAuthoringRecoveryCallId(id),false,String(id));
});
