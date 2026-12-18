import assert from 'node:assert/strict';
import test from 'node:test';
import {Value} from '@sinclair/typebox/value';
import {PdfWordCreateSchema,PdfWordJobSchema,PdfWordStartSchema,pdfWordOpenApiPaths} from './pdf-word.js';
const id='12345678-1234-4234-8234-123456789abc';
test('conversion contract is browser-valid without a UUID format registry and has no OCR consent field',()=>{
 const request={request_id:id,filename:'audit.pdf',byte_size:123,sha256:'a'.repeat(64)};
 assert.ok(Value.Check(PdfWordCreateSchema,request));assert.equal(Value.Check(PdfWordCreateSchema,{...request,deepseek_consent:true}),false);
 const job={conversion_id:id,filename:'audit.pdf',state:'ready',project_id:null,role:null,page_count:null,completed_pages:0,failed_pages:[],error_code:null,downloadable:false,created_at:'2026-12-18T00:00:00Z',expires_at:'2026-12-25T00:00:00Z'};
 assert.ok(Value.Check(PdfWordJobSchema,job));assert.equal(Value.Check(PdfWordJobSchema,{...job,conversion_id:'invalid'}),false);
});
test('conversion API documents staged bytes, explicit start, cancellation and private downloads',()=>{
 for(const path of ['','/capability','/{conversion_id}','/{conversion_id}/bytes','/{conversion_id}/quote','/{conversion_id}/start','/{conversion_id}/cancel','/{conversion_id}/download','/{conversion_id}/source'])assert.ok(pdfWordOpenApiPaths['/api/v1/document-conversions'+path]);
});

test('paid conversion start accepts a server quote identity and rejects client prices or page ranges',()=>{
 assert.equal(Value.Check(PdfWordStartSchema,{quote_id:id}),true);
 for(const field of [{points:1},{page_count:1},{pages:[1,2]},{unit_points:0}])assert.equal(Value.Check(PdfWordStartSchema,{quote_id:id,...field}),false);
});
