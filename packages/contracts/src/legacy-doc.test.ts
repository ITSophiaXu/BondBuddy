import assert from 'node:assert/strict';
import {test} from 'node:test';
import {Value} from '@sinclair/typebox/value';
import {LegacyDocSourceSchema,materialUploadReceiptMatches,LEGACY_DOC_MEDIA_TYPE,CONVERTED_DOCX_MEDIA_TYPE} from './legacy-doc.js';
const source={filename:'原件.doc',media_type:LEGACY_DOC_MEDIA_TYPE,byte_size:120,sha256:'a'.repeat(64),converter_version:'legacy-docx-v1' as const};
const material={filename:'原件.docx',media_type:CONVERTED_DOCX_MEDIA_TYPE,byte_size:80,sha256:'b'.repeat(64),role:'audit',source_document:source};
const input={media_type:LEGACY_DOC_MEDIA_TYPE,byte_size:120,sha256:'a'.repeat(64),role:'audit'};
test('converted receipt binds the exact DOC and separates the derived identity',()=>{assert.equal(materialUploadReceiptMatches(input,material),true);assert.equal(materialUploadReceiptMatches({...input,media_type:CONVERTED_DOCX_MEDIA_TYPE},material),false);assert.equal(materialUploadReceiptMatches({...input,role:'historical'},material),false);});
test('wrong source digest, size, converter or result type cannot resolve an upload',()=>{
 for(const source_document of [{...source,sha256:'c'.repeat(64)},{...source,byte_size:121},{...source,converter_version:'unknown'}])assert.equal(materialUploadReceiptMatches(input,{...material,source_document} as typeof material),false);
 assert.equal(materialUploadReceiptMatches(input,{...material,media_type:'application/pdf'}),false);assert.equal(materialUploadReceiptMatches(input,{...material,filename:'原件.doc'}),false);
});
test('ordinary receipt keeps its identity; no private object key is public',()=>{assert.equal(materialUploadReceiptMatches({sha256:material.sha256,byte_size:80,media_type:CONVERTED_DOCX_MEDIA_TYPE},material),true);assert.equal(Value.Check(LegacyDocSourceSchema,source),true);assert.equal(Value.Check(LegacyDocSourceSchema,{...source,object_key:'private-object'}),false);});
test('XLS canonical receipts keep both identities and reject cross-format or forged sources',()=>{
 const raw={filename:'financials.xls',role:'other',media_type:'application/vnd.ms-excel',byte_size:123,sha256:'a'.repeat(64)},m={filename:'financials.xlsx',role:'other',media_type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',byte_size:456,sha256:'b'.repeat(64),source_document:{filename:raw.filename,media_type:raw.media_type,byte_size:raw.byte_size,sha256:raw.sha256,converter_version:'legacy-xlsx-v1'}};
 assert.equal(materialUploadReceiptMatches(raw,m as any),true);
 assert.equal(materialUploadReceiptMatches(raw,raw),false);
 for(const source of [{...m.source_document,sha256:'c'.repeat(64)},{...m.source_document,converter_version:'legacy-docx-v1'},{...m.source_document,filename:'renamed.doc'},{...m.source_document,media_type:'application/msword'}])assert.equal(materialUploadReceiptMatches(raw,{...m,source_document:source} as any),false);
 assert.equal(materialUploadReceiptMatches(raw,{...m,media_type:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'} as any),false);
});
