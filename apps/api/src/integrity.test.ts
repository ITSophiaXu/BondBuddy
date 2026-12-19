import test from 'node:test';
import assert from 'node:assert/strict';
import {INTEGRITY_SELECTABLE_SITES, INTEGRITY_SITES, IntegrityDraftSchema, isManualOnlyIntegritySite, removeRetiredIntegritySites, type IntegrityDraft} from '@bondbuddy/contracts';
import {Value} from '@sinclair/typebox/value';
import {validateIntegrityDraft} from './integrity.js';

const retired = ['credit-china', 'execution-dishonest', 'execution-debtor', 'execution-restriction'];
const manualCustomerSites = [
  {id: 'baidu-negative', url: 'https://www.baidu.com/', queryTerms: ['负面']},
  {id: 'shcpe', url: 'https://disclosure.shcpe.com.cn/#/notice/noticeTicket/vip'},
  {id: 'industry-credit', url: 'http://www.bcp12312.org.cn/'},
  {id: 'execution', url: 'http://zxgk.court.gov.cn/zhzxgk/'},
  {id: 'judgments', url: 'http://wenshu.court.gov.cn/'},
];
const draft = (site_ids: string[]): IntegrityDraft => ({subjects: [{id: 'company', kind: 'company', name: '合成测试企业', identifier: '', role: '发行人', province: '北京', city: '北京市'}], site_ids, notes: ''});

test('new saves and checks reject each retired item, including mixed active scopes', () => {
  for (const id of retired) for (const start of [false, true]) {
    assert.throws(() => validateIntegrityDraft(draft(['tax', id]), start), {status: 422, code: 'VALIDATION_FAILED'});
  }
});

test('54 current items remain executable, including the 5 customer manual-assisted sites; empty and unknown scopes still fail', () => {
  assert.equal(INTEGRITY_SELECTABLE_SITES.length, 54);
  for (const expected of manualCustomerSites) {
    const found = INTEGRITY_SELECTABLE_SITES.find(site => site.id === expected.id);
    assert.ok(found, `expected ${expected.id} to be selectable`);
    assert.equal(isManualOnlyIntegritySite(found), true);
    assert.equal(found.links[0]?.url, expected.url);
    assert.doesNotThrow(() => new URL(found.links[0]!.url));
    if (expected.queryTerms) assert.deepEqual(found.queryTerms, expected.queryTerms);
  }
  assert.doesNotThrow(() => validateIntegrityDraft(draft(INTEGRITY_SELECTABLE_SITES.map(site => site.id)), true));
  assert.doesNotThrow(() => validateIntegrityDraft(draft(manualCustomerSites.map(site => site.id)), true));
  assert.throws(() => validateIntegrityDraft(draft([]), true), {code: 'INPUT_REQUIRED'});
  assert.throws(() => validateIntegrityDraft(draft(['unknown']), true), {code: 'VALIDATION_FAILED'});
});

test('retirement filters new preparation without mutating historical scope or metadata', () => {
  const historical = draft([...retired, 'tax', 'gsxt', 'nfra']);
  const original = structuredClone(historical);
  assert.deepEqual(removeRetiredIntegritySites(historical.site_ids), ['tax', 'gsxt', 'nfra']);
  assert.deepEqual(historical, original);
  assert.ok(Value.Check(IntegrityDraftSchema, historical));
  for (const id of retired) {
    assert.ok(INTEGRITY_SITES.find(site => site.id === id)?.links.length);
    assert.ok(!INTEGRITY_SELECTABLE_SITES.some(site => site.id === id));
  }
  assert.doesNotThrow(() => validateIntegrityDraft(draft(['gsxt', 'execution', 'judgments', 'food-drug']), true));
});
