import {UsageBillingSummarySchema,UsageBillingOfferSchema} from './usage-billing.js';
import {LegacyOfficeSourceSchema} from './legacy-doc.js';
import {Type,type Static} from '@sinclair/typebox';
import {ProjectFileAssetSchema,ProjectFileSourceSchema,ProjectFileTextSchema,type ProjectFileAsset,type ProjectFileSource} from './project-file-workspace.js';
import {OutcomePriceVersionSchema,CommerceMetadataFields} from './commerce.js';

export const QA_HISTORY_CAPABILITY={header:'x-bb-qa-history',value:'answer-sequence-v1'} as const;
export const LEGACY_PROJECT_QA_PRICE={points:60,version:'project-qa-question-60-v1'} as const;
export const PROJECT_QA_PRICE={points:12000,version:'project-qa-task-12000-v1'} as const;
export const PROJECT_QA_LIST_PRICE={points:12000,version:'project-qa-list-12000-v1'} as const;
const obj=<T extends Parameters<typeof Type.Object>[0]>(p:T)=>Type.Object(p,{additionalProperties:false});
const id=Type.String({minLength:1,maxLength:128}),short=Type.String({maxLength:250}),text=Type.String({maxLength:16000});
const hash=Type.String({pattern:'^[a-f0-9]{64}$'}),nullable=<T extends import('@sinclair/typebox').TSchema>(s:T)=>Type.Union([s,Type.Null()]);
const qaPriceVersion=Type.Union([Type.Literal(PROJECT_QA_LIST_PRICE.version),Type.Literal(PROJECT_QA_PRICE.version),Type.Literal(LEGACY_PROJECT_QA_PRICE.version),OutcomePriceVersionSchema]);
export const QaQuestionSchema=obj({id,start:Type.Integer({minimum:0}),end:Type.Integer({minimum:0}),question:Type.String({minLength:1,maxLength:16000})});
export type QaQuestion=Static<typeof QaQuestionSchema>;
export const QaCaseContentSchema=obj({title:Type.String({minLength:1,maxLength:250}),url:Type.String({minLength:1,maxLength:4096}),topic:Type.String({minLength:1,maxLength:250}),question:Type.String({minLength:1,maxLength:16000}),answer:Type.String({minLength:1,maxLength:16000}),approach:Type.String({minLength:1,maxLength:16000}),evidence_requirements:text});
export const QaCaseSchema=obj({id,revision:Type.Integer({minimum:1}),content:QaCaseContentSchema,sha256:hash,status:Type.Union(['pending','approved','withdrawn'].map(x=>Type.Literal(x))),review_note:text,created_at:short});
export type QaCase=Static<typeof QaCaseSchema>;
export const QaCitationSchema=obj({asset_index:Type.Integer({minimum:0}),span_id:id,quote:Type.String({minLength:1,maxLength:4000})});
export const QaAnswerSchema=obj({question_id:id,answer:Type.String({minLength:1,maxLength:16000}),status:Type.Union([Type.Literal('draft'),Type.Literal('missing')]),missing_materials:Type.Array(Type.String({minLength:1,maxLength:2000}),{maxItems:30}),citations:Type.Array(QaCitationSchema,{maxItems:200}),case_ids:Type.Array(id,{uniqueItems:true,maxItems:8}),approach:text});
export type QaAnswer=Static<typeof QaAnswerSchema>;
export const QaAssetSchema=obj({filename:short,asset:ProjectFileAssetSchema,source_document:Type.Optional(LegacyOfficeSourceSchema)});
export const QaDraftSchema=obj({included_followup_of:Type.Optional(id),source:Type.Optional(ProjectFileAssetSchema),preparation_id:nullable(id),questions:Type.Array(QaQuestionSchema,{maxItems:200}),materials:Type.Array(ProjectFileAssetSchema,{maxItems:50}),requirements:text,use_knowledge:Type.Boolean()});
export type QaDraft=Static<typeof QaDraftSchema>;
export const QaInputSchema=obj({...CommerceMetadataFields,included_followup_of:Type.Optional(id),use_knowledge:Type.Optional(Type.Boolean()),version:Type.Literal('project-qa-v1'),operation:Type.Union([Type.Literal('prepare'),Type.Literal('answer')]),project_name:short,source:QaAssetSchema,prospectus:Type.Optional(ProjectFileSourceSchema),preparation_id:nullable(id),questions:Type.Array(QaQuestionSchema,{maxItems:200}),materials:Type.Array(QaAssetSchema,{maxItems:50}),requirements:text,cases:Type.Array(QaCaseSchema,{maxItems:40}),price_version:qaPriceVersion,points:Type.Integer({minimum:0,maximum:100000000})});
export type QaInput=Static<typeof QaInputSchema>;
export const QaDocumentSchema=obj({key:Type.String({maxLength:4096}),sha256:hash,byte_size:Type.Integer({minimum:1,maximum:104857600})});
export const QaEvidenceTextSchema=obj({...ProjectFileTextSchema.properties,format:Type.Union(['docx','pdf','doc','xlsx','unreadable'].map(x=>Type.Literal(x)))});
export const QaResultSchema=obj({version:Type.Literal('project-qa-result-v1'),input_hash:hash,document:QaDocumentSchema,snapshot:ProjectFileTextSchema,questions:Type.Array(QaQuestionSchema,{maxItems:200}),answers:Type.Array(QaAnswerSchema,{maxItems:200}),warnings:Type.Array(text,{maxItems:300}),evidence:Type.Array(obj({filename:short,snapshot:QaEvidenceTextSchema}),{maxItems:50})});
export type QaResult=Static<typeof QaResultSchema>;
// sequence is the immutable task order; answer_sequence counts only answer attempts across the full project history.
export const QaRunSchema=obj({usage:Type.Optional(UsageBillingSummarySchema),...CommerceMetadataFields,run_id:id,sequence:Type.Integer({minimum:1}),answer_sequence:Type.Optional(Type.Integer({minimum:1})),operation:Type.Union([Type.Literal('prepare'),Type.Literal('answer')]),state:short,stage:nullable(short),error_code:Type.Optional(nullable(short)),created_at:short,manifest:QaInputSchema,result:nullable(QaResultSchema),artifact_id:nullable(id),reserved_points:Type.Integer({minimum:0}),charged_points:Type.Integer({minimum:0})});
export type QaRun=Static<typeof QaRunSchema>;
export const QaWorkspaceSchema=obj({usage_billing_available:Type.Optional(Type.Boolean()),draft:QaDraftSchema,revision:Type.Integer({minimum:0}),runs:Type.Array(QaRunSchema),materials:Type.Array(QaAssetSchema),prospectus:Type.Optional(nullable(ProjectFileSourceSchema)),price:obj({...CommerceMetadataFields,points:Type.Integer({minimum:0}),version:qaPriceVersion})});
export type QaWorkspace=Static<typeof QaWorkspaceSchema>;
/** Old snapshots remain readable; every new answer must pin the adopted project prospectus. */
export function qaSameAsset(a:ProjectFileAsset,b:ProjectFileAsset):boolean {
 return a.kind===b.kind&&a.pin.source_project_id===b.pin.source_project_id&&a.pin.sha256===b.pin.sha256&&
  (a.kind==='material'&&b.kind==='material'?a.pin.material_id===b.pin.material_id&&a.pin.material_version===b.pin.material_version:
   a.kind==='artifact'&&b.kind==='artifact'&&a.pin.artifact_id===b.pin.artifact_id&&a.pin.artifact_version===b.pin.artifact_version);
}
/** Core QA inputs require DOCX; historical manifests and supplementary PDFs remain readable. */
export function qaCoreUploadIssue(filename:string,kind:'source'|'prospectus',mediaType?:string):string|null {
 if(/\.doc$/i.test(filename)&&(!mediaType||mediaType==='application/msword'))return null;
 if(/\.docx$/i.test(filename)&&(!mediaType||mediaType==='application/vnd.openxmlformats-officedocument.wordprocessingml.document'))return null;
 return (kind==='source'?'问题清单':'募集说明书')+'支持 Word（.doc、.docx），旧版 .doc 会自动转换；暂不支持 PDF 或 Excel。请转换为 .docx 后上传，并核对文字、表格和排版；请勿仅修改文件名后缀。';
}
export function qaCoreDocumentIssue(filename:string,kind:'source'|'prospectus',mediaType?:string):string|null {
 const title=kind==='source'?'问题清单':'募集说明书';
 return /\.docx$/i.test(filename)&&(!mediaType||mediaType==='application/vnd.openxmlformats-officedocument.wordprocessingml.document')?null:
  title+'仅支持 Word（.docx）作为已保存的回答依据；旧版 .doc 请重新上传以自动转换。PDF 或 Excel 请先转换为 .docx 后上传，并核对文字、表格和排版；请勿仅修改文件名后缀。';
}
export function qaProspectusIssue(prospectus:ProjectFileSource|null|undefined,materials:ProjectFileAsset[],questionSource?:ProjectFileAsset):string|null {
 if(!prospectus)return '请先上传并采用本项目的募集说明书，再开始回答。问题清单已保留。';
 const format=qaCoreDocumentIssue(prospectus.filename,'prospectus');if(format)return format;
 if(questionSource&&qaSameAsset(prospectus.asset,questionSource))return '问题清单不能同时作为募集说明书，请核对本项目的募集说明书。';
 if(!materials.some(a=>qaSameAsset(a,prospectus.asset)))return '本轮尚未选入项目当前募集说明书。请核对版本并用于本轮回答。';
 return null;
}
export const qaSchemas={QaWorkspaceResponse:QaWorkspaceSchema,QaRunResponse:obj({run_id:id}),QaQuery:obj({run_id:Type.Optional(id)}),
 QaQuoteRequest:obj({expected_revision:Type.Integer({minimum:0}),included_followup_of:Type.Optional(id)}),
 QaQuoteResponse:obj({usage_offer:Type.Optional(UsageBillingOfferSchema),...CommerceMetadataFields,points:Type.Integer({minimum:0,maximum:100000000}),price_version:qaPriceVersion}),
 QaPrepareRequest:obj({request_id:id,source:ProjectFileAssetSchema}),
 QaDraftRequest:obj({expected_revision:Type.Integer({minimum:0}),draft:QaDraftSchema}),
 QaAnswerRequest:obj({usage_policy_version:Type.Optional(id),scope_quote_id:Type.Optional(id),included_followup_of:Type.Optional(id),request_id:id,expected_revision:Type.Integer({minimum:0}),expected_points:Type.Integer({minimum:0,maximum:100000000}),price_version:qaPriceVersion}),
 QaCasesResponse:obj({cases:Type.Array(QaCaseSchema),can_review:Type.Boolean()}),
 QaCaseQuery:obj({q:Type.Optional(Type.String({maxLength:200}))}),
 QaCaseCreateRequest:obj({request_id:id,content:QaCaseContentSchema}),
 QaCaseReviewRequest:obj({expected_revision:Type.Integer({minimum:1}),status:Type.Union([Type.Literal('approved'),Type.Literal('withdrawn')]),review_note:Type.String({minLength:1,maxLength:16000})})};
export function qaSearchTerms(value:string){return [...new Set((value.toLowerCase().match(/[a-z0-9]{2,}|[\u3400-\u9fff]{2,}/g)??[]).flatMap(s=>/[\u3400-\u9fff]/.test(s)?Array.from({length:s.length-1},(_,i)=>s.slice(i,i+2)):[s]))].slice(0,1000);}
export function qaOpenApiPaths(){
 const ref=(name:string)=>({content:{'application/json':{schema:{$ref:'#/components/schemas/'+name}}}});
 const project=[{name:'project_id',in:'path',required:true,schema:{type:'string'}}];
 const post=(request:string,response:string,parameters=project)=>({parameters,requestBody:{required:true,...ref(request)},responses:{200:{description:'Project Q&A',...ref(response)}}});
 return {'/projects/{project_id}/qa':{get:{parameters:project,responses:{200:{description:'Project Q&A',...ref('QaWorkspaceResponse')}}}},
 '/projects/{project_id}/qa/quote':{post:post('QaQuoteRequest','QaQuoteResponse')},'/projects/{project_id}/qa/prepare':{post:post('QaPrepareRequest','QaRunResponse')},'/projects/{project_id}/qa/draft':{post:post('QaDraftRequest','QaWorkspaceResponse')},'/projects/{project_id}/qa/runs':{post:post('QaAnswerRequest','QaRunResponse')},
 '/qa/cases':{get:{responses:{200:{description:'Public Q&A cases',...ref('QaCasesResponse')}}},post:post('QaCaseCreateRequest','QaCasesResponse',[])},
 '/qa/cases/{case_id}/review':{post:post('QaCaseReviewRequest','QaCasesResponse',[{name:'case_id',in:'path',required:true,schema:{type:'string'}}])}};
}
