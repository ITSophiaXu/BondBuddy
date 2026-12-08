import assert from 'node:assert/strict';
import test from 'node:test';
import {UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR} from '@bondbuddy/contracts';
import {assertUpdateFinancialMaterials} from './unified-authoring.js';
import {Problem, publicProblem} from './data.js';

test('missing report produces an actionable shared public error; saved report roles pass', () => {
  for (const materials of [[],[{role:'historical'}],[{role:'notes'},{role:'accountDetails'}]]) {
    assert.throws(()=>assertUpdateFinancialMaterials(materials),error=>{
      assert.ok(error instanceof Problem);assert.equal(error.status,422);assert.equal(error.code,'INPUT_REQUIRED');
      assert.deepEqual(publicProblem(error,'synthetic-financial-required').field_errors,[UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR]);return true;
    });
  }
  for (const role of ['audit','financial','interimFinancial'])assert.doesNotThrow(()=>assertUpdateFinancialMaterials([{role}]));
});
