import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import { assertValid, loadSchema, validate } from '../lib/schema.mjs';

const directory = new URL('../schemas/', import.meta.url);
const exampleDirectory = new URL('examples/', directory);
const versions = [
  'core-metrics-v1', 'eval-case-v1', 'eval-launch-v1', 'eval-material-review-v1', 'eval-perf-baseline-v1',
  'eval-quality-baseline-v1', 'eval-run-v1', 'eval-scorecard-v1', 'expected-changes-v1',
  'ignore-v1', 'metric-set-v1', 'pricing-v1', 'waiver-v1',
];

function example(version) {
  return JSON.parse(readFileSync(new URL(version + '.json', exampleDirectory), 'utf8'));
}

function invalid(version, value) {
  const errors = validate(loadSchema(version), value);
  assert.ok(errors.length > 0, 'expected a validation error for ' + version);
  assert.throws(() => assertValid(loadSchema(version), value), /EVAL_SCHEMA_INVALID/);
  return errors;
}

test('the evaluation schema inventory and examples match the declared contracts', () => {
  const names = versions.map(version => version + '.json').sort();
  assert.deepEqual(readdirSync(directory).filter(name => name.endsWith('.json')).sort(), names);
  assert.deepEqual(readdirSync(exampleDirectory).sort(), names);
});

const invalidEdits = {
  'core-metrics-v1': value => { value.metrics[0].source.value = 2; },
  'eval-case-v1': value => { value.materials[0].role = 'gold'; },
  'eval-launch-v1': value => { delete value.checks.O6; },
  'eval-material-review-v1': value => { value.items[0].reason = '  '; },
  'eval-perf-baseline-v1': value => { value.cases[0].medians.exec_ms = -1; },
  'eval-quality-baseline-v1': value => { value.cases[0].items[0].stability = 'sometimes'; },
  'eval-run-v1': value => { value.tokens.cached_input = -1; },
  'eval-scorecard-v1': value => { value.states.number.changed_ok = -1; },
  'expected-changes-v1': value => { value.items[0].id = 'N-not-a-hash'; },
  'ignore-v1': value => { value.output_form_sha256 = 'f'.repeat(64); },
  'metric-set-v1': value => { value.metrics[0].period_kind = 'yearly'; },
  'pricing-v1': value => { value.entries[0].uncached_input_per_million = -1; },
  'waiver-v1': value => { value.scope.metric = 'core_metrics_all'; },
};

for (const version of versions) {
  test(version + ' accepts its synthetic example and rejects wrong version or malformed payload', () => {
    const schema = loadSchema(version);
    const value = example(version);
    assert.equal(schema.$schema, 'https://json-schema.org/draft/2020-12/schema');
    assert.equal(assertValid(schema, value), value);
    invalid(version, { ...value, version: 'wrong-version' });
    invalidEdits[version](value);
    invalid(version, value);
  });
}

test('public case metadata forbids private fields, including inside nested objects', () => {
  for (const edit of [
    value => { value.issuer = 'SHOULD_NOT_APPEAR'; },
    value => { value.materials[0].original_filename = 'SHOULD_NOT_APPEAR'; },
    value => { value.inputs.target.snippet = 'SHOULD_NOT_APPEAR'; },
    value => { value.tags.amount = 123; },
    value => { value.provenance.authorization_text = 'SHOULD_NOT_APPEAR'; },
    value => { value.gold.canary = 'SHOULD_NOT_APPEAR'; },
  ]) {
    const value = example('eval-case-v1');
    edit(value);
    assert.doesNotMatch(invalid('eval-case-v1', value).join(' '), /SHOULD_NOT_APPEAR/);
  }
  for (const ref of ['../leak.docx', 'file:///local/answer.docx', 'private://../answer',
    'private://cases/example/../answer', 'private://x/%2e%2e/y']) {
    const value = example('eval-case-v1');
    value.inputs.requirements_ref = ref;
    invalid('eval-case-v1', value);
  }
});

test('registration permits missing gold for legacy samples and null references before scoring', () => {
  const value = example('eval-case-v1');
  value.gold = null;
  assertValid(loadSchema('eval-case-v1'), value);
});

test('frozen automated rows keep missing evidence and cannot impersonate a person', () => {
  const version = 'core-metrics-v1';
  const value = example(version);
  assert.equal(value.metrics.length, 27);
  const position = value.metrics.findIndex(row => row.verification_status === 'unresolved');
  assert.ok(position >= 0);
  const missingReason = structuredClone(value);
  delete missingReason.metrics[position].reason;
  invalid(version, missingReason);
  const unsupportedValue = structuredClone(value);
  delete unsupportedValue.metrics[0].source;
  invalid(version, unsupportedValue);
  const noPosition = structuredClone(value);
  noPosition.metrics[0].positions = [];
  invalid(version, noPosition);
  invalid(version, { ...value, metrics: value.metrics.slice(1) });
  invalid(version, { ...value, confirmed_by: 'made-up-person' });
  assertValid(loadSchema(version), { ...value, confirmed_by: null, confirmed_at: null });
});

test('historical human provenance remains valid with recorded signer and timestamp', () => {
  const version = 'core-metrics-v1';
  const value = example(version);
  for (const row of value.metrics) {
    if (row.applicability === 'unresolved') row.applicability = 'not_applicable';
    delete row.verification_status;
  }
  delete value.verification_mode;
  value.confirmed_by = 'fixture-reviewer';
  value.confirmed_at = '2000-07-01T00:00:00Z';
  assertValid(loadSchema(version), value);
  delete value.confirmed_at;
  invalid(version, value);
});

test('the repository metric catalog rejects issuer-specific observations', () => {
  const value = example('metric-set-v1');
  assert.equal(value.metrics.length, 27);
  value.metrics[0].expected = '2.00';
  invalid('metric-set-v1', value);
});

test('each strict edit carries its corresponding endpoint values', () => {
  const version = 'expected-changes-v1';
  const value = example(version);
  delete value.items[0].new;
  invalid(version, value);
  value.items[0].expect = 'delete';
  assertValid(loadSchema(version), value);
  value.alignment.rate = 1.01;
  invalid(version, value);
});

test('unmeasured usage and an invalid failed run retain their original states', () => {
  const version = 'eval-run-v1';
  const value = example(version);
  value.status = 'failed';
  value.outputs = {};
  value.outputs_seal = null;
  value.perf_validity.status = 'invalid';
  value.perf_validity.checks.completed = false;
  value.perf_validity.reasons = ['not_completed'];
  assertValid(loadSchema(version), value);
  value.perf_validity.status = 'valid';
  value.perf_validity.reasons = [];
  invalid(version, value);
});

test('quality records and performance baselines reject fields from the other contract', () => {
  const perf = example('eval-perf-baseline-v1');
  perf.cases[0].core_metrics_sha256 = 'a'.repeat(64);
  invalid('eval-perf-baseline-v1', perf);
  const score = example('eval-scorecard-v1');
  score.tokens = { total: 0 };
  invalid('eval-scorecard-v1', score);
  const quality = example('eval-quality-baseline-v1');
  quality.cases[0].exec_ms = 25;
  invalid('eval-quality-baseline-v1', quality);
});

test('a document score keeps the highest-severity gate verdict', () => {
  const version = 'eval-scorecard-v1';
  const card = example(version);
  card.hard_gates.size_floor = 'not_run';
  invalid(version, card);
  card.verdict = 'incomplete';
  assertValid(loadSchema(version), card);
  card.hard_gates.structure_preserved = 'fail';
  invalid(version, card);
  card.verdict = 'fail';
  assertValid(loadSchema(version), card);
});

test('an erratum and an equivalence record encode different target scopes', () => {
  const version = 'ignore-v1';
  const value = example(version);
  value.decision = 'equivalent';
  value.corrected_expect = null;
  invalid(version, value);
  value.output_form_sha256 = 'a'.repeat(64);
  assertValid(loadSchema(version), value);
  value.pos_id = 'C001';
  invalid(version, value);
});

test('each published price has a source and an unknown price stays null', () => {
  const version = 'pricing-v1';
  const value = example(version);
  assert.equal(value.entries[0].uncached_input_per_million, null);
  value.entries[0].uncached_input_per_million = '0.01';
  invalid(version, value);
  value.entries[0].source_url = 'https://example.invalid/synthetic-pricing';
  assertValid(loadSchema(version), value);
});
