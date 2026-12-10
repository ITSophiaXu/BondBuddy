import {SEMANTIC_FACT_EXTRACTION_RESULT_VERSION,type SemanticFactExtractionRequest,
  type SemanticFactExtractionResult,type SemanticFactExtractor} from './fact-candidate-producer.js';
import type {DocumentParseResponse} from './document-parser.js';
import {NATIVE_FINANCIAL_RULES as RULES} from './native-financial-rules.js';

export const NATIVE_FINANCIAL_FACT_EXTRACTOR_ID='native-consolidated-income-statement' as const;
export const NATIVE_FINANCIAL_FACT_EXTRACTOR_VERSION='2.0.0' as const;
const SUPPORTED_PARSER_VERSIONS=new Set(['bondbuddy-document-parser-1.0.3','bondbuddy-document-parser-1.0.5',
  'bondbuddy-document-parser-1.0.6','bondbuddy-document-parser-1.0.7','bondbuddy-document-parser-1.0.8']);
const MAX_REVIEW_EVIDENCE_REFS=32;
type Record=SemanticFactExtractionRequest['records'][number];
type Cell=Record & {locator:{sheet:string;cell:string}};
export type NativeFinancialParseCompletion=Pick<DocumentParseResponse,'status'|'warnings'>;
export type NativeFinancialParseCompletionResolver=(request:SemanticFactExtractionRequest)=>Promise<NativeFinancialParseCompletion>;
const text=(value:string)=>value.normalize('NFKC').replace(/\s+/g,'');
const row=(cell:Cell)=>Number(/[1-9][0-9]*$/.exec(cell.locator.cell)?.[0]);
const column=(cell:Cell)=>/^[A-Z]+/.exec(cell.locator.cell)?.[0];
function isCell(record:Record):record is Cell{
  return record.locator_type==='xlsx_cell'&&typeof record.locator.sheet==='string'&&typeof record.locator.cell==='string'&&/^[A-Z]{1,3}[1-9][0-9]*$/.test(record.locator.cell);
}
function endDay(year:number,month:number):number{const date=new Date(0);date.setUTCFullYear(year,month,0);return date.getUTCDate();}
function period(value:string):{start:string;end:string}|null{
  const raw=text(value);const found=/^(\d{4})年(?:(\d{1,2})[-—–至](\d{1,2})月|(?:第)?([一二三四1-4])季度|(上半年|下半年|半年度)|度)$/.exec(raw);
  if(!found)return null;
  const year=Number(found[1]);if(year<1)return null;
  const quarter=found[4]?('一二三四'.includes(found[4])?'一二三四'.indexOf(found[4])+1:Number(found[4])):null;
  const start=quarter?(quarter-1)*3+1:found[5]==='下半年'?7:Number(found[2]??1);
  const end=quarter?quarter*3:found[5]&&found[5]!=='下半年'?6:Number(found[3]??12);
  if(start<1||start>end||end>12)return null;
  return {start:`${found[1]}-${String(start).padStart(2,'0')}-01`,end:`${found[1]}-${String(end).padStart(2,'0')}-${String(endDay(year,end)).padStart(2,'0')}`};
}
function refs(request:SemanticFactExtractionRequest,relevant:readonly Record[],fallback=false):string[]{
  return [...new Set([...relevant,...(fallback?[...request.records].sort((a,b)=>a.record_id.localeCompare(b.record_id)):[])].map(r=>r.record_id).filter(Boolean))].slice(0,MAX_REVIEW_EVIDENCE_REFS);
}
function result(request:SemanticFactExtractionRequest,facts:SemanticFactExtractionResult['facts'],needs_review:SemanticFactExtractionResult['needs_review']):SemanticFactExtractionResult{
  return {schema_version:SEMANTIC_FACT_EXTRACTION_RESULT_VERSION,
    extractor:{id:NATIVE_FINANCIAL_FACT_EXTRACTOR_ID,version:NATIVE_FINANCIAL_FACT_EXTRACTOR_VERSION},
    parse_snapshot:{snapshot_id:request.parse_snapshot_id,response_sha256:request.parse_response_sha256,parser_version:request.parser_version,
      material_id:request.material_id,material_version:request.material_version,content_sha256:request.material_sha256},facts,needs_review};
}
function review(request:SemanticFactExtractionRequest,reason_code:string,evidence:readonly Record[]=[]):SemanticFactExtractionResult{
  const evidence_refs=refs(request,evidence,true);
  if(!evidence_refs.length)throw Object.assign(new Error('NATIVE_FINANCIAL_NO_PARSE_EVIDENCE'),{name:'NativeFinancialFactExtractorError'});
  return result(request,[],[{reason_code,evidence_refs}]);
}

/** Use explicit statement headers and same-row labels, never workbook coordinates or fixed years. */
export function createNativeFinancialFactExtractor(resolveParseCompletion:NativeFinancialParseCompletionResolver):SemanticFactExtractor{
  return {id:NATIVE_FINANCIAL_FACT_EXTRACTOR_ID,version:NATIVE_FINANCIAL_FACT_EXTRACTOR_VERSION,async extract(request){
    const completion=await resolveParseCompletion(request);const cells=request.records.filter(isCell);
    if(!SUPPORTED_PARSER_VERSIONS.has(request.parser_version)||cells.length!==request.records.length)return review(request,'UNSUPPORTED_NATIVE_FINANCIAL_PARSE');
    const tolerated=completion.status==='needs_confirmation'&&completion.warnings.length>0&&completion.warnings.every(w=>['XLSX_HIDDEN_SHEET','XLSX_FORMULA_CACHE_UNVERIFIED'].includes(w.code));
    if(!(completion.status==='parsed'&&!completion.warnings.length)&&!tolerated)return review(request,'PARSER_STATUS_OR_WARNING_NEEDS_CONFIRMATION');
    const visible=cells.filter(r=>!['hidden','veryHidden'].includes(String(r.formatting.sheet_state)));
    const titles=visible.filter(r=>RULES.title.pattern.test(text(r.literal_quote)));
    const sheets=new Set(titles.map(r=>r.locator.sheet));
    if(sheets.size!==1)return review(request,sheets.size?'FINANCIAL_SHEET_AMBIGUOUS':'FINANCIAL_SHEET_MISSING',titles);
    if(titles.length!==1)return review(request,'FINANCIAL_HEADER_OR_UNIT_AMBIGUOUS',titles);
    const sheet=visible.filter(r=>r.locator.sheet===titles[0]!.locator.sheet);
    const labelled=sheet.filter(r=>RULES.metrics.some(def=>def.pattern.test(text(r.literal_quote))));
    if(!labelled.length)return review(request,'FINANCIAL_METRIC_LABEL_MISSING',titles);
    const firstData=Math.min(...labelled.map(row));
    const headers=sheet.filter(r=>row(r)<firstData&&row(r)>=row(titles[0]!));
    const roleClaims=sheet.filter(r=>row(r)<firstData&&RULES.non_actual.pattern.test(text(r.literal_quote)));
    if(roleClaims.length)return review(request,'FINANCIAL_REPORT_ROLE_UNSUPPORTED',roleClaims);
    const units=headers.filter(r=>RULES.unit.pattern.test(text(r.literal_quote)));
    if(!units.length||new Set(units.map(r=>RULES.unit.pattern.exec(text(r.literal_quote))![1])).size!==1)return review(request,'FINANCIAL_HEADER_OR_UNIT_AMBIGUOUS',[...titles,...units]);
    const scopeClaims=headers.filter(r=>/^口径[:：]/.test(text(r.literal_quote)));
    if(scopeClaims.some(r=>!/合并/.test(r.literal_quote)||/母公司/.test(r.literal_quote)))return review(request,'FINANCIAL_SCOPE_CONFLICT',[...titles,...scopeClaims]);
    const labelColumns=new Set(labelled.map(column));
    const axes=headers.filter(r=>labelColumns.has(column(r))&&RULES.header.pattern.test(text(r.literal_quote)));
    if(!axes.length)return review(request,'FINANCIAL_HEADER_ROLE_UNPROVEN',headers);
    const headerRows=new Set<number>();
    for(const axis of axes){
      const merged=typeof axis.locator.merged_range==='string'?/^[A-Z]+[1-9][0-9]*:[A-Z]+([1-9][0-9]*)$/.exec(axis.locator.merged_range):null;
      const end=merged?Number(merged[1]):row(axis);
      if(end>=firstData)return review(request,'FINANCIAL_HEADER_ROLE_UNPROVEN',[axis]);
      for(let index=row(axis);index<=end;index++)headerRows.add(index);
    }
    const candidates=headers.filter(r=>headerRows.has(row(r))&&!labelColumns.has(column(r))&&period(r.literal_quote));
    const leaves=new Map<string,Cell[]>();
    for(const header of candidates){const key=column(header)!;leaves.set(key,[...(leaves.get(key)??[]),header]);}
    const dated:Cell[]=[];
    for(const branch of leaves.values()){
      const bottom=Math.max(...branch.map(row));const finals=branch.filter(r=>row(r)===bottom);
      if(finals.length!==1)return review(request,'FINANCIAL_PERIOD_HEADER_MISSING_OR_DUPLICATE',branch);
      const leaf=finals[0]!;const pe=period(leaf.literal_quote)!;
      if(branch.some(r=>{const ancestor=period(r.literal_quote)!;return ancestor.start>pe.start||ancestor.end<pe.end;}))
        return review(request,'FINANCIAL_HEADER_PERIOD_CONFLICT',branch);
      dated.push(leaf);
    }
    if(!dated.length)return review(request,'FINANCIAL_PERIOD_HEADER_MISSING_OR_DUPLICATE',headers);
    const unitName=RULES.unit.pattern.exec(text(units[0]!.literal_quote))![1];
    const unit=unitName==='元'?'yuan':unitName==='万元'?'ten_thousand_yuan':'hundred_million_yuan';
    const facts:SemanticFactExtractionResult['facts'][number][]=[];
    const pending:SemanticFactExtractionResult['needs_review'][number][]=[];
    const grouped=new Map<string,Cell[]>();
    for(const header of dated){const key=JSON.stringify(period(header.literal_quote));grouped.set(key,[...(grouped.get(key)??[]),header]);}
    for(const group of grouped.values()){
      const columns=group;
      if(columns.length!==1){pending.push({reason_code:'FINANCIAL_PERIOD_HEADER_MISSING_OR_DUPLICATE',evidence_refs:refs(request,columns)});continue;}
      const header=columns[0]!;const pe=period(header.literal_quote)!;
      for(const definition of RULES.metrics){
        const labels=labelled.filter(r=>definition.pattern.test(text(r.literal_quote)));
        if(!labels.length&&definition.metric!=='operating_revenue')continue;
        if(labels.length!==1){pending.push({reason_code:labels.length?'FINANCIAL_METRIC_LABEL_DUPLICATE':'FINANCIAL_METRIC_LABEL_MISSING',evidence_refs:refs(request,[...titles,...labels,header])});continue;}
        const values=sheet.filter(r=>row(r)===row(labels[0]!)&&column(r)===column(header));
        const support=[...titles,...scopeClaims,...group,...units,labels[0]!,...values];
        const value=values[0]?.literal_quote.normalize('NFKC').trim();
        if(support.some(r=>r.uncertainty.length)){
          pending.push({reason_code:'PARSER_EVIDENCE_NEEDS_CONFIRMATION',evidence_refs:refs(request,support)});continue;
        }
        if(values.length!==1||value===undefined||!/^[-+]?(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value)){
          pending.push({reason_code:values.length>1?'FINANCIAL_VALUE_DUPLICATE':'FINANCIAL_VALUE_MISSING_OR_INVALID',evidence_refs:refs(request,support)});continue;
        }
        facts.push({extraction_id:`financial-${pe.start}-${pe.end}-${definition.metric}`,
          identity:{scope:'consolidated',metric:definition.metric,period:pe,currency:'CNY',unit,basis:'reported_financial_statement'},
          value:{kind:'known',decimalOrText:value},source_kind:'external',confidence:1,uncertainty:[],evidence_refs:refs(request,support)});
      }
    }
    return result(request,facts,pending);
  }};
}
