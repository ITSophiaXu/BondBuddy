import assert from 'node:assert/strict';
import test from 'node:test';
import {hasUpdateFinancialMaterials, isUpdateFinancialMaterialsRequiredFieldError, UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR} from './update-financial-materials.js';

test('update requires a saved audit or financial report, not only historical manuscripts or supporting schedules', () => {
  for (const role of ['audit', 'financial', 'interimFinancial']) {
    assert.equal(hasUpdateFinancialMaterials([{role}]), true);
    assert.equal(hasUpdateFinancialMaterials([{role, state:'persisted'}]), true);
    assert.equal(hasUpdateFinancialMaterials([{role, state:'uploading'}]), false);
    assert.equal(hasUpdateFinancialMaterials([{role, deleted_at:'2026-12-08T00:00:00Z'}]), false);
    assert.equal(hasUpdateFinancialMaterials([{role, internal_template:true}]), false);
  }
  assert.equal(hasUpdateFinancialMaterials([]), false);
  assert.equal(hasUpdateFinancialMaterials(['historical','reference','notes','accountDetails','other','bankFacilities'].map(role=>({role}))), false);
});

test('financial report requirement has a stable public field error', () => {
  assert.equal(isUpdateFinancialMaterialsRequiredFieldError(UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR), true);
  for (const value of [null, {}, {field:'materials',code:'OTHER'}, {field:'other',code:'UPDATE_FINANCIAL_MATERIALS_REQUIRED'}])
    assert.equal(isUpdateFinancialMaterialsRequiredFieldError(value), false);
});
