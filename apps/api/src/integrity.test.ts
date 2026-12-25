import test from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import type {AddressInfo} from 'node:net';
import Fastify from 'fastify';
import {INTEGRITY_SELECTABLE_SITES, INTEGRITY_SITES, IntegrityDraftSchema, isManualOnlyIntegritySite, removeRetiredIntegritySites, type IntegrityDraft} from '@bondbuddy/contracts';
import {Value} from '@sinclair/typebox/value';
import {Problem} from './data.js';
import {registerIntegrity, validateIntegrityDraft} from './integrity.js';
import {resolveVisionEndpointUrl} from './integrity-captcha-vision.js';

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

test('resolveVisionEndpointUrl normalizes DeepSeek /v1 and /chat/completions suffixes while preserving custom host paths', () => {
  for (const input of [
    'https://api.deepseek.com',
    'https://api.deepseek.com/',
    'https://api.deepseek.com/v1',
    'https://api.deepseek.com/v1/',
    'https://api.deepseek.com/chat/completions',
    'https://api.deepseek.com/v1/chat/completions',
    'https://api.deepseek.com/responses',
  ]) {
    assert.equal(resolveVisionEndpointUrl(input, 'responses'), 'https://api.deepseek.com/responses', input);
  }
  assert.equal(resolveVisionEndpointUrl('https://api.deepseek.com/v1', 'chat_completions'), 'https://api.deepseek.com/v1/chat/completions');
  assert.equal(resolveVisionEndpointUrl('https://api.deepseek.com/v1/responses', 'chat_completions'), 'https://api.deepseek.com/v1/chat/completions');
  assert.equal(resolveVisionEndpointUrl('http://127.0.0.1:12345/v1', 'responses'), 'http://127.0.0.1:12345/v1/responses');
  assert.equal(resolveVisionEndpointUrl('http://127.0.0.1:12345/v1/chat/completions', 'responses'), 'http://127.0.0.1:12345/v1/responses');
  assert.equal(resolveVisionEndpointUrl('https://vision.example.com/compatible-mode/v1/', 'responses'), 'https://vision.example.com/compatible-mode/v1/responses');
});

const PNG_1X1_BASE64 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aL1sAAAAASUVORK5CYII=';
const JPEG_MIN_BASE64 = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0x00, 0x01, 0x01, 0x00, 0xff, 0xd9]).toString('base64');

function buildCaptchaApi(authenticated = true) {
  const app = Fastify();
  app.setErrorHandler(async (error, _request, reply) => {
    if (error instanceof Problem) return reply.code(error.status).send({code: error.code, message: error.message});
    if (error instanceof Error && 'validation' in error && error.validation) return reply.code(422).send({code: 'VALIDATION_FAILED'});
    return reply.code(500).send({code: 'DATA_UNAVAILABLE'});
  });
  registerIntegrity(
    app,
    () => { throw Error('db not expected'); },
    async () => {
      if (!authenticated) throw new Problem(401, 'UNAUTHENTICATED', 'Trusted session required');
      return 'synthetic-user';
    },
    () => { throw Error('blobs not expected'); },
  );
  return app;
}

test('POST /api/v1/integrity/captcha/recognize enforces auth, allowlist, image bounds, and fail-closed fallback', async () => {
  const prevUrl = process.env.BB_CAPTCHA_VISION_API_URL;
  const prevKey = process.env.BB_CAPTCHA_VISION_API_KEY;
  const prevModel = process.env.BB_CAPTCHA_VISION_MODEL;
  delete process.env.BB_CAPTCHA_VISION_API_URL;
  delete process.env.BB_CAPTCHA_VISION_API_KEY;
  delete process.env.BB_CAPTCHA_VISION_MODEL;
  const unauthApp = buildCaptchaApi(false);
  const app = buildCaptchaApi(true);
  try {
    const unauth = await unauthApp.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'credit-china', image_base64: PNG_1X1_BASE64}});
    assert.equal(unauth.statusCode, 401);

    // Slider / login sites rejected with 422.
    for (const site_id of ['csrc', 'judgments', 'unknown-site']) {
      const res = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id, image_base64: PNG_1X1_BASE64}});
      assert.equal(res.statusCode, 422, site_id);
    }

    // Non-image and oversized (>200KB decoded or >280000 base64 chars) rejected with 422.
    const nonImage = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'mofcom', image_base64: Buffer.from('plain text payload not an image').toString('base64')}});
    assert.equal(nonImage.statusCode, 422);
    const over200kb = Buffer.concat([Buffer.from(PNG_1X1_BASE64, 'base64'), Buffer.alloc(200 * 1024)]).toString('base64');
    const oversizedDecoded = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'mofcom', image_base64: over200kb}});
    assert.equal(oversizedDecoded.statusCode, 422);
    const overSchemaMax = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'mofcom', image_base64: 'A'.repeat(280004)}});
    assert.equal(overSchemaMax.statusCode, 422);

    // Unconfigured vision env returns 200 { configured: false, code: null } for all allowed static CAPTCHA sites.
    for (const [site_id, image_base64] of [['credit-china', PNG_1X1_BASE64], ['mofcom', JPEG_MIN_BASE64], ['customs-credit', PNG_1X1_BASE64], ['industry-credit', PNG_1X1_BASE64], ['execution', JPEG_MIN_BASE64]] as const) {
      const res = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id, image_base64}});
      assert.equal(res.statusCode, 200, site_id);
      assert.deepEqual(res.json(), {configured: false, code: null});
    }
  } finally {
    await Promise.all([unauthApp.close(), app.close()]);
    if (prevUrl === undefined) delete process.env.BB_CAPTCHA_VISION_API_URL; else process.env.BB_CAPTCHA_VISION_API_URL = prevUrl;
    if (prevKey === undefined) delete process.env.BB_CAPTCHA_VISION_API_KEY; else process.env.BB_CAPTCHA_VISION_API_KEY = prevKey;
    if (prevModel === undefined) delete process.env.BB_CAPTCHA_VISION_MODEL; else process.env.BB_CAPTCHA_VISION_MODEL = prevModel;
  }
});

test('POST /api/v1/integrity/captcha/recognize uses canonical Responses API with strict JSON schema and explicit wire selector', async () => {
  const requests: Array<{url: string; body: Record<string, unknown>}> = [];
  const replies: unknown[] = [
    {output_text: JSON.stringify({code: '4R3X'})},
    {output: [{type: 'message', content: [{type: 'output_text', text: JSON.stringify({code: ''})}]}]},
    {output_text: 'malformed-not-json'},
    {choices: [{message: {content: JSON.stringify({code: 'Ab7K'})}}]},
  ];
  const server = createServer((req, res) => {
    let raw = '';
    req.on('data', chunk => { raw += chunk; });
    req.on('end', () => {
      requests.push({url: req.url ?? '', body: JSON.parse(raw) as Record<string, unknown>});
      res.setHeader('Content-Type', 'application/json');
      res.end(JSON.stringify(replies.shift() ?? {}));
    });
  });
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve));
  const prevUrl = process.env.BB_CAPTCHA_VISION_API_URL;
  const prevKey = process.env.BB_CAPTCHA_VISION_API_KEY;
  const prevModel = process.env.BB_CAPTCHA_VISION_MODEL;
  const prevWire = process.env.BB_CAPTCHA_VISION_WIRE_API;
  const warnings: string[] = [];
  const origWarn = console.warn;
  console.warn = (...args: unknown[]) => { warnings.push(args.map(String).join(' ')); };
  const app = buildCaptchaApi(true);
  try {
    const port = (server.address() as AddressInfo).port;
    process.env.BB_CAPTCHA_VISION_API_URL = `http://127.0.0.1:${port}/v1`;
    process.env.BB_CAPTCHA_VISION_API_KEY = 'synthetic-api-secret';
    process.env.BB_CAPTCHA_VISION_MODEL = 'deepseek-flash';
    delete process.env.BB_CAPTCHA_VISION_WIRE_API;

    // Default wire_api='responses': valid {"code":"4R3X"} via output_text.
    const ok = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'execution', image_base64: PNG_1X1_BASE64}});
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(ok.json(), {configured: true, code: '4R3X'});
    assert.equal(requests[0]?.url, '/v1/responses');
    assert.equal((requests[0]?.body.text as {format?: {type?: string}})?.format?.type, 'json_schema');

    // Unreadable {"code":""} via output[].content[].text returns null cleanly with no miss warning.
    const unreadable = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'mofcom', image_base64: JPEG_MIN_BASE64}});
    assert.equal(unreadable.statusCode, 200);
    assert.deepEqual(unreadable.json(), {configured: true, code: null});
    assert.equal(warnings.length, 0);

    // Malformed non-JSON returns null and logs one sanitized warning without secrets or image bytes.
    const malformed = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'industry-credit', image_base64: PNG_1X1_BASE64}});
    assert.equal(malformed.statusCode, 200);
    assert.deepEqual(malformed.json(), {configured: true, code: null});
    assert.equal(warnings.length, 1);
    assert.ok(!warnings[0].includes('synthetic-api-secret'));
    assert.ok(!warnings[0].includes(PNG_1X1_BASE64));

    // Explicit wire_api='chat_completions' sends structured JSON schema to /chat/completions.
    process.env.BB_CAPTCHA_VISION_WIRE_API = 'chat_completions';
    const chatRes = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'customs-credit', image_base64: PNG_1X1_BASE64}});
    assert.equal(chatRes.statusCode, 200);
    assert.deepEqual(chatRes.json(), {configured: true, code: 'Ab7K'});
    assert.equal(requests[3]?.url, '/v1/chat/completions');
    assert.equal((requests[3]?.body.response_format as {type?: string})?.type, 'json_schema');

    // Invalid wire_api fails closed without network calls.
    process.env.BB_CAPTCHA_VISION_WIRE_API = 'invalid_protocol';
    const badWire = await app.inject({method: 'POST', url: '/api/v1/integrity/captcha/recognize', payload: {site_id: 'mofcom', image_base64: PNG_1X1_BASE64}});
    assert.equal(badWire.statusCode, 200);
    assert.deepEqual(badWire.json(), {configured: false, code: null});
    assert.equal(requests.length, 4);
  } finally {
    console.warn = origWarn;
    await app.close();
    await new Promise<void>(resolve => server.close(() => resolve()));
    if (prevUrl === undefined) delete process.env.BB_CAPTCHA_VISION_API_URL; else process.env.BB_CAPTCHA_VISION_API_URL = prevUrl;
    if (prevKey === undefined) delete process.env.BB_CAPTCHA_VISION_API_KEY; else process.env.BB_CAPTCHA_VISION_API_KEY = prevKey;
    if (prevModel === undefined) delete process.env.BB_CAPTCHA_VISION_MODEL; else process.env.BB_CAPTCHA_VISION_MODEL = prevModel;
    if (prevWire === undefined) delete process.env.BB_CAPTCHA_VISION_WIRE_API; else process.env.BB_CAPTCHA_VISION_WIRE_API = prevWire;
  }
});
