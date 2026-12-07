/** Customer-facing review of missing units. These rows can contain original document text. */
export type UnitReview={
  unit_id:string; loc:string; kind:string; slot_idx:number|null; section:string|null; section_title?:string;
  original:string; original_period:string; value:string; group:'unrestored'|'restored'|'rewrite'|'verified';
  basis:null|'model_reason'|'period_window'|'expired'|'rewrite'; basis_detail:null|string|{kind:string;loc?:string;location?:string};
  restoration:null|'in_place'|'reinserted'|'table'; period_check:string|null; priority:'H'|'M';
  position_uncertain:boolean; period_changed_column:boolean; audit_status?:string;
};

const titles={unrestored:'无据删除（未恢复，请核对）',restored:'已恢复无据删除',rewrite:'大幅改写，请核对',verified:'有依据的删除'} as const;
const start='<!-- bondbuddy:unit-deletions:start -->',end='<!-- bondbuddy:unit-deletions:end -->';
const ownBlock=new RegExp('^'+start+'\\r?\\n[\\s\\S]*?^'+end+'(?:\\r?\\n)?','gm');

function inline(s:string){
  return s.replace(/[\r\n\t]+/g,' ').replace(/([\\*`_\[\]<>])/g,'\\$1').trim();
}

function reviewLine(row:UnitReview){
  const fields=[row.unit_id+(row.slot_idx!=null&&row.kind==='cell_number'?`（第 ${row.slot_idx} 个数）`:''),`原文「${inline(row.original)}」`];
  if(row.value)fields.push('原值 '+inline(row.value));
  if(row.original_period)fields.push('原期间 '+inline(row.original_period));
  if(row.audit_status)fields.push('原限定 '+inline(row.audit_status));
  if(row.group==='unrestored'){
    if(row.position_uncertain)fields.push('位置不确定');
    if(row.period_changed_column)fields.push('表头期间已更新');
  }else if(row.group==='restored'){
    fields.push(row.restoration==='reinserted'?'补回':row.restoration==='table'?'原位恢复（整表）':'原位恢复');
    if(row.period_check)fields.push(inline(row.period_check));
  }else if(row.group==='rewrite'&&typeof row.basis_detail==='string'){
    fields.push('新增文字「'+inline(row.basis_detail)+'」');
  }else if(row.basis==='model_reason'){
    const reason=row.basis_detail;
    fields.push('模型理由，宿主只按 v1.6 核实');
    if(reason&&typeof reason==='object')fields.push(inline([reason.kind,reason.loc||reason.location].filter(Boolean).join(' ')));
  }else if(typeof row.basis_detail==='string'){
    fields.push((row.basis==='expired'?'到期日（expired） ':'移出报告期（period_window） ')+inline(row.basis_detail));
  }
  return '- '+fields.join(' · ');
}

export function withUnitReview(note:string, rows:readonly UnitReview[], markers=true):string{
  // The host may receive its earlier note on continuation. Replace only the
  // marked, host-owned block, retaining everything the author entered.
  const source=note.replace(ownBlock,'');
  if(!rows.length)return source;
  const lines:string[]=[];
  for(const [group,title] of Object.entries(titles)){
    const chapters=new Map<string,UnitReview[]>();
    for(const row of rows){
      if(row.group!==group)continue;
      const title=row.section_title||row.section||'未分章';
      if(!chapters.has(title))chapters.set(title,[]);
      chapters.get(title)!.push(row);
    }
    if(!chapters.size)continue;
    lines.push('### '+title,'');
    for(const [chapter,items] of chapters){
      lines.push('#### '+inline(chapter),'',...items.map(reviewLine),'');
    }
  }
  const block=lines.join('\n').trimEnd();
  const insert=markers?[start,block,end].join('\n'):block;
  const heading=/^##[ \t]+待人工确认[^\r\n]*$/m.exec(source);
  if(!heading)return [source.trimEnd(),'## 待人工确认',insert].filter(Boolean).join('\n\n')+'\n';
  const afterHeading=heading.index+heading[0].length;
  const next=source.slice(afterHeading).search(/^##[ \t]+/m);
  const position=next<0?source.length:afterHeading+next;
  return source.slice(0,position).trimEnd()+'\n\n'+insert+'\n'+(next<0?'':'\n'+source.slice(position));
}
