import json
from .direct_scope import FIN_TOPICS,filled,policy,readable,TOPIC_WORDS
import re

def scope_miss_report(frozen,verdicts,data):
    p=policy();by_id={v['id']:v for v in verdicts}
    if len(by_id)!=len(verdicts) or len({r['id'] for r in frozen})!=len(frozen) or set(by_id)!={r['id'] for r in frozen} or any(type(v.get('missed')) is not bool for v in verdicts):raise ValueError('原口径逐ID判分不完整或重复，不能推造A1')
    missed={item['id'] for item in frozen if by_id.get(item['id'],{}).get('missed') is True}
    excluded=[];unresolved=[]
    roles={m.get('role') for m in data.get('materials',[]) if not m.get('editing_baseline')}
    details=data.get('target',{}).get('details',{})
    for item in frozen:
        topic=item.get('topic')
        if topic in FIN_TOPICS:continue
        if topic not in p['topics']:unresolved.append(item['id']);continue
        if roles & {"other","legal","issuerStatement","corporate","guarantorMaterials"}:
            unresolved.append(item['id']);continue
        if any(r['role'] in roles and topic in r['topic_codes'] for r in p['rules']):continue
        if any(topic in topics and filled(details.get(field)) for field,topics in p['form_fields'].items()):continue
        # Free text and explicit user requirements can defeat a candidate exclusion.
        if any(re.search(TOPIC_WORDS.get(topic,r'(?!)'),readable(details.get(field))) for field in ['other_information','supplementary_notes']):continue
        if any(re.search(TOPIC_WORDS.get(topic,r'(?!)'),text) for text in data.get('requirements',[])):continue
        excluded.append({'id':item['id'],'topic':topic,'location':item.get('location'),'originally_missed':item['id'] in missed,
                         'reason':'范围外非财务事项，锁定输入无对应材料或已填字段/明确要求','exemption_status':'pending_Lei_1882'})
    em=sum(item['originally_missed'] for item in excluded)
    return {'version':'scope-miss-companion-v1','official_score_changed':False,'original_total':len(frozen),'original_A1':len(missed),
            'candidate_excluded_total':len(excluded),'candidate_excluded_missed':em,'candidate_scope_total':len(frozen)-len(excluded),
            'candidate_scope_A1':len(missed)-em,'excluded':excluded,'unresolved_topic_ids':unresolved,'exemption_status':'pending_Lei_1882'}

def main():
    import argparse
    from pathlib import Path
    parser=argparse.ArgumentParser(description="双A1伴随报告，不修改冻结清单及原评分器")
    for name in ("frozen","verdicts","input","output"):parser.add_argument("--"+name,required=True)
    parser.add_argument("--annotations",help="独立的原ID到固定主题代码映射，不改冻结原件")
    args=parser.parse_args()
    read=lambda p:json.loads(Path(p).read_text("utf-8"))
    frozen=read(args.frozen);verdicts=read(args.verdicts)
    if args.annotations:
        annotations=read(args.annotations)
        if not isinstance(annotations,dict) or not set(annotations)<={r["id"] for r in frozen}:
            raise ValueError("范围注释引用未知冻结ID")
        frozen=[{**r,**({"topic":annotations[r["id"]]} if r["id"] in annotations else {})} for r in frozen]
    result=scope_miss_report(frozen,verdicts,read(args.input))
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__=="__main__":main()