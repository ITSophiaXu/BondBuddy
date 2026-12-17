import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Value } from '@sinclair/typebox/value';
import { emptyUpdateDetails, UpdateDetailsSchema } from './update-project.js';
import { emptyNafmiiUpdate, resolveNafmiiUpdate, type NafmiiUpdate } from './nafmii-update.js';
const decision = (patch: Partial<NafmiiUpdate>, cutoff = '2026-09-30') => resolveNafmiiUpdate('nafmii', {reporting_cutoff:cutoff,nafmii_update:{...emptyNafmiiUpdate(),...patch}});
test('all pre-approval stages require full update regardless of interim selection', () => {
  for (const project_stage of ['application','feedback','sealing'] as const)
    assert.equal(decision({project_stage,financial_update:'interim'}).plan?.mode,'full');
});
test('annual update is full after approval; interim requires a latest annual baseline declaration', () => {
  for (const project_stage of ['approved_unissued','approved_issued'] as const) {
    assert.equal(decision({project_stage,financial_update:'annual'}).plan?.mode,'full');
    assert.equal(decision({project_stage,financial_update:'interim'}).plan,null);
    assert.equal(decision({project_stage,financial_update:'interim',latest_baseline_confirmed:true}).plan?.mode,'chapter_eight');
  }
});
test('missing declarations and annual target versus interim selection never silently choose a mode', () => {
  assert.equal(resolveNafmiiUpdate('nafmii',{}).plan,null);
  assert.equal(decision({project_stage:'approved_issued'}).plan,null);
  assert.match(decision({project_stage:'approved_issued',financial_update:'interim',latest_baseline_confirmed:true},'2026-12-31').message,/年末/);
});
test('exchange targets ignore retained association declarations and legacy draft schemas remain valid', () => {
  assert.deepEqual(resolveNafmiiUpdate('sse',{}),{plan:null,message:''});
  assert.equal(Value.Check(UpdateDetailsSchema,emptyUpdateDetails()),true);
  const details={...emptyUpdateDetails(),nafmii_update:emptyNafmiiUpdate()};
  assert.equal(Value.Check(UpdateDetailsSchema,details),true);
  assert.equal(Value.Check(UpdateDetailsSchema,{...details,nafmii_update:{...details.nafmii_update,mode:'chapter_eight'}}),false);
});
