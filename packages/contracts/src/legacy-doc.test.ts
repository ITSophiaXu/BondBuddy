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