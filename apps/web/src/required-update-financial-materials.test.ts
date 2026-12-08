import assert from 'node:assert/strict';
import test from 'node:test';
import {UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR, UPDATE_FINANCIAL_MATERIALS_REQUIRED_MESSAGE} from '@bondbuddy/contracts';
import {parseApiError,friendlyError} from './api.js';

test('direct API financial-report rejection keeps the same actionable message as the disabled button',()=>{
  const error=parseApiError(422,{code:'INPUT_REQUIRED',field_errors:[UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR]});
  assert.equal(error.details.updateFinancialMaterialsRequired,true);
  assert.equal(friendlyError(error),UPDATE_FINANCIAL_MATERIALS_REQUIRED_MESSAGE);
});
