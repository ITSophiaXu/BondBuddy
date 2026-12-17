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
export function materialUploadReceiptMatches(input:{sha256:string;byte_size:number;media_type?:string;role?:string},material:{sha256:string;byte_size:number;media_type:string;role?:string;filename?:string;source_document?:LegacyOfficeSource}):boolean{
 if(input.role!==undefined&&material.role!==input.role)return false;
 if(input.media_type!==LEGACY_XLS_MEDIA_TYPE&&material.sha256===input.sha256&&material.byte_size===input.byte_size&&(input.media_type===undefined||material.media_type===input.media_type))return true;
 const source=material.source_document;
 const xls=source?.media_type===LEGACY_XLS_MEDIA_TYPE,raw=xls?LEGACY_XLS_MEDIA_TYPE:LEGACY_DOC_MEDIA_TYPE,modern=xls?CONVERTED_XLSX_MEDIA_TYPE:CONVERTED_DOCX_MEDIA_TYPE,version=xls?LEGACY_XLS_CONVERTER_VERSION:LEGACY_DOC_CONVERTER_VERSION;
 return (input.media_type===undefined||input.media_type===raw)&&material.media_type===modern&&Boolean(source&&source.media_type===raw&&source.converter_version===version&&source.sha256===input.sha256&&source.byte_size===input.byte_size&&(xls?/\.xls$/i:/\.doc$/i).test(source.filename)&&(xls?/\.xlsx$/i:/\.docx$/i).test(material.filename??''));
}

export const LEGACY_XLS_MEDIA_TYPE = 'application/vnd.ms-excel' as const;
export const CONVERTED_XLSX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' as const;
export const LEGACY_XLS_CONVERTER_VERSION = 'legacy-xlsx-v1' as const;
export const LegacyXlsSourceSchema = Type.Object({...LegacyDocSourceSchema.properties,media_type:Type.Literal(LEGACY_XLS_MEDIA_TYPE),converter_version:Type.Literal(LEGACY_XLS_CONVERTER_VERSION)},{additionalProperties:false});
export const LegacyOfficeSourceSchema = Type.Union([LegacyDocSourceSchema,LegacyXlsSourceSchema]);
export type LegacyOfficeSource = Static<typeof LegacyOfficeSourceSchema>;
export const legacyUploadConverts = (media:string,kind:string,target?:string|null):boolean => media===LEGACY_XLS_MEDIA_TYPE || media===LEGACY_DOC_MEDIA_TYPE&&(target==='docx'||['update','qa'].includes(kind));
export const legacyConversionStatus = (media:string) => media===LEGACY_XLS_MEDIA_TYPE?'文件已上传，正在转换旧版 Excel 为 XLSX 并核对数据…':media===LEGACY_DOC_MEDIA_TYPE?'文件已上传，正在转换旧版 Word 为 DOCX…':undefined;
