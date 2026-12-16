import { Type, type Static } from '@sinclair/typebox';
export const LEGACY_DOC_MEDIA_TYPE = 'application/msword' as const;
export const CONVERTED_DOCX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' as const;
export const LEGACY_DOC_CONVERTER_VERSION = 'legacy-docx-v1' as const;
export const UPDATE_PROSPECTUS_WORD_MESSAGE = '历史／参考募集书支持 Word（.doc、.docx），旧版 .doc 会自动转换。请上传 Word 文件。';
export const UPDATE_PROSPECTUS_WORD_FIELD_ERROR = {field:'material_upload',code:'PROSPECTUS_WORD_REQUIRED',message:UPDATE_PROSPECTUS_WORD_MESSAGE} as const;
export const isUpdateProspectusWordFieldError = (value:unknown):boolean => Boolean(value&&typeof value==='object'&&(value as Record<string,unknown>).field==='material_upload'&&(value as Record<string,unknown>).code==='PROSPECTUS_WORD_REQUIRED');
export const LegacyDocSourceSchema = Type.Object({filename:Type.String({minLength:1}),media_type:Type.Literal(LEGACY_DOC_MEDIA_TYPE),byte_size:Type.Integer({minimum:1,maximum:104857600}),sha256:Type.String({pattern:'^[a-f0-9]{64}$'}),converter_version:Type.Literal(LEGACY_DOC_CONVERTER_VERSION)},{additionalProperties:false});
export type LegacyDocSource = Static<typeof LegacyDocSourceSchema>;
/** Both the raw upload and derived DOCX have their own immutable identity. */
export function materialUploadReceiptMatches(input:{sha256:string;byte_size:number;media_type?:string;role?:string},material:{sha256:string;byte_size:number;media_type:string;role?:string;filename?:string;source_document?:LegacyDocSource}):boolean{
 if(input.role!==undefined&&material.role!==input.role)return false;
 if(material.sha256===input.sha256&&material.byte_size===input.byte_size&&(input.media_type===undefined||material.media_type===input.media_type))return true;
 const source=material.source_document;
 return (input.media_type===undefined||input.media_type===LEGACY_DOC_MEDIA_TYPE)&&material.media_type===CONVERTED_DOCX_MEDIA_TYPE&&Boolean(source&&source.media_type===LEGACY_DOC_MEDIA_TYPE&&source.converter_version===LEGACY_DOC_CONVERTER_VERSION&&source.sha256===input.sha256&&source.byte_size===input.byte_size&&/\.doc$/i.test(source.filename)&&/\.docx$/i.test(material.filename??''));
}
