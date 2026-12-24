export { PDF_WORD_ELECTRONIC_ONLY } from './pdf-word-profile.js';
import {Type,type Static} from '@sinclair/typebox';

export const PDF_WORD_VERSION='pdf-word-v1';
export const PDF_WORD_UNIT_POINTS=10;
export const PDF_WORD_PRICE_VERSION='pdf-word-pages-10-20261218-v1';
const pointString=()=>Type.String({pattern:'^(0|[1-9][0-9]*)$'});
export const PdfWordBillingSchema=Type.Object({required:Type.Boolean(),quote_id:Type.Union([Type.String(),Type.Null()]),price_version:Type.Union([Type.String(),Type.Null()]),unit_points:Type.Integer(),total_points:Type.Integer(),state:Type.Union(['unquoted','quoted','held','settled','released'].map(x=>Type.Literal(x))),held_points:Type.Integer(),charged_points:Type.Integer(),released_points:Type.Integer(),refunded_points:Type.Integer()},{additionalProperties:false});
export const PdfWordQuoteSchema=Type.Object({quote_id:Type.String(),page_count:Type.Integer({minimum:1,maximum:1000}),unit_points:Type.Integer(),total_points:Type.Integer(),price_version:Type.String(),available_points:pointString(),shortage_points:pointString()},{additionalProperties:false});
export const PdfWordStartSchema=Type.Object({quote_id:Type.Optional(Type.String())},{additionalProperties:false});
export const PDF_WORD_MAX_BYTES=100*1024*1024;
const uuid=()=>Type.String({pattern:'^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'});
export const PDF_WORD_STATES=['uploading','ready','queued','processing','completed','partial','failed','uncertain','cancelled'] as const;
export const PdfWordJobSchema=Type.Object({
 billing:Type.Optional(PdfWordBillingSchema),cancel_requested:Type.Optional(Type.Boolean()),conversion_id:uuid(),filename:Type.String(),state:Type.Union(PDF_WORD_STATES.map(v=>Type.Literal(v))),
 project_id:Type.Union([Type.String(),Type.Null()]),role:Type.Union([Type.String(),Type.Null()]),
 page_count:Type.Union([Type.Integer({minimum:1,maximum:1000}),Type.Null()]),completed_pages:Type.Integer({minimum:0}),
 failed_pages:Type.Array(Type.Integer({minimum:1})),error_code:Type.Union([Type.String(),Type.Null()]),
 downloadable:Type.Boolean(),created_at:Type.String(),expires_at:Type.String()
},{additionalProperties:false});
export type PdfWordQuote=Static<typeof PdfWordQuoteSchema>;
export type PdfWordJob=Static<typeof PdfWordJobSchema>;
export const PdfWordCreateSchema=Type.Object({request_id:uuid(),filename:Type.String({minLength:1,maxLength:255}),
 byte_size:Type.Integer({minimum:1,maximum:PDF_WORD_MAX_BYTES}),sha256:Type.String({pattern:'^[a-f0-9]{64}$'})},{additionalProperties:false});
export const PdfWordListSchema=Type.Object({items:Type.Array(PdfWordJobSchema)},{additionalProperties:false});
export const PdfWordCapabilitySchema=Type.Object({enabled:Type.Boolean(),max_bytes:Type.Integer(),max_pages:Type.Integer()},{additionalProperties:false});
export const PdfWordListQuerySchema=Type.Object({project_id:Type.Optional(Type.String({minLength:1,maxLength:128})),upload_id:Type.Optional(uuid())},{additionalProperties:false});
export const PdfWordParamsSchema=Type.Object({conversion_id:uuid()},{additionalProperties:false});
export const pdfWordSchemas={PdfWordJob:PdfWordJobSchema,PdfWordCreate:PdfWordCreateSchema,PdfWordList:PdfWordListSchema,PdfWordCapability:PdfWordCapabilitySchema,PdfWordQuote:PdfWordQuoteSchema,PdfWordStart:PdfWordStartSchema};
const root='/api/v1/document-conversions';
const json=(schema:unknown)=>({content:{'application/json':{schema}}});
const response=(name:string)=>({200:{description:'Owner-scoped conversion state',...json({$ref:'#/components/schemas/'+name})}});
const parameters=[{name:'conversion_id',in:'path',required:true,schema:{type:'string',format:'uuid'}}];
const auth={security:[{sessionCookie:[]}],'x-implementation-status':'implemented; feature flag; owner-scoped; no automatic material adoption'};
export const pdfWordOpenApiPaths={
 [root+'/capability']:{get:{...auth,responses:response('PdfWordCapability')}},
 [root]:{get:{...auth,parameters:Object.entries(PdfWordListQuerySchema.properties).map(([name,schema])=>({name,in:'query',schema})),responses:response('PdfWordList')},post:{...auth,requestBody:{required:true,...json({$ref:'#/components/schemas/PdfWordCreate'})},responses:{201:{description:'Source reservation only; no OCR',...json({$ref:'#/components/schemas/PdfWordJob'})}}}},
 [root+'/{conversion_id}']:{get:{...auth,parameters,responses:response('PdfWordJob')}},
 [root+'/{conversion_id}/quote']:{post:{...auth,parameters,responses:response('PdfWordQuote')}},
 ...Object.fromEntries(['start','cancel'].map(action=>[root+'/{conversion_id}/'+action,{post:{...auth,parameters,...(action==='start'?{requestBody:{required:false,...json({$ref:'#/components/schemas/PdfWordStart'})}}:{}),responses:response('PdfWordJob')}}])),
 [root+'/{conversion_id}/bytes']:{put:{...auth,parameters,requestBody:{required:true,content:{'application/octet-stream':{schema:{type:'string',format:'binary'}}}},responses:{204:{description:'Verified source staged; no OCR'}}}},
 ...Object.fromEntries(['download','source'].map(action=>[root+'/{conversion_id}/'+action,{get:{...auth,parameters,responses:{200:{description:'Private attachment; original PDF or native DOCX',content:{'application/octet-stream':{schema:{type:'string',format:'binary'}}}}}}}]))
};
