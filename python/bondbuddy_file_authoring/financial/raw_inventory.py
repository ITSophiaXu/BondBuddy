"""Raw provided-layout observations; never a financial identity or answer.

Capture physical literals before column grouping, account interpretation or
active-period projection mutates the layouts. These records are an immutable
registration surface for pending review. Financial authorization continues to
require the independent original-byte reader and complete evidence.
"""
import hashlib,json
from collections import Counter
from urllib.parse import quote
from .source_structure import source_location,value_state
from .semantic_rules import RAW_OBSERVATION_RULES


def register(data,layouts):
    rule=RAW_OBSERVATION_RULES;entries=[];occurrences=Counter();indexed=set()
    declared={}
    for material in data.get('materials',()):
        if isinstance(material,dict) and isinstance(material.get('sha256'),str):
            declared.setdefault(material.get('path'),set()).add(material['sha256'])
    if isinstance(data.get('baseline_sha256'),str):
        declared.setdefault(data.get('baseline_path'),set()).add(data['baseline_sha256'])
    for layout in layouts:
        name=layout.get('file');sheet=layout.get('sheet')
        role='baseline' if name==data.get('baseline_path') else 'source' if layout.get('financial') else None
        if role is None:continue
        indexed.add((role,name));count=occurrences[(role,name,sheet)];occurrences[(role,name,sheet)]+=1
        hashes=declared.get(name,set());fingerprint=next(iter(hashes)) if len(hashes)==1 else None
        def add(kind,location,text,location_status,**origin):
            token=(role,name,sheet,count,kind,location)
            entries.append({'id':hashlib.sha256(json.dumps(token,ensure_ascii=False,separators=(',',':')).encode()).hexdigest(),
                'role':role,'file':name,'sheet':sheet,'layout_occurrence':count,'kind':kind,
                'location':location,'location_status':location_status,'text':text,
                'literal_state':value_state(text) if isinstance(text,str) else 'unavailable',
                'semantic_status':rule['semantic_status'],
                'declared_input_sha256':fingerprint,'fingerprint_status':'declared_not_verified' if fingerprint else 'ambiguous_declaration' if hashes else 'unavailable',
                **origin})
        for block in layout.get('blocks',()):
            if block.get('kind')=='p':
                if sheet:
                    add('context','xlsx/'+quote(sheet,safe='')+'/context/'+str(block['block']),block.get('text'),
                        'logical_context_physical_cell_unbound',block=block['block'])
                else:
                    add('paragraph','docx/p/'+str(block['block']),block.get('text'),'provided_body_location',
                        part='word/document.xml',block=block['block'])
            elif block.get('kind')=='t':
                for row in block.get('rows',()):
                    for cell in row:
                        add('cell',source_location(layout,block,cell),cell.get('text'),'provided_cell_location',
                            part='worksheet' if sheet else 'word/document.xml',
                            block=cell.get('_source_block',block['block']),row=cell['row'],cell=cell['cell'],
                            column=cell['col'],column_span=cell['span'],vertical_merge=cell.get('vmerge'))
        for auxiliary in layout.get('auxiliary',()):
            add('auxiliary','office-part/'+str(auxiliary.get('part')),auxiliary.get('text'),'part_only',part=auxiliary.get('part'))
    missing=[]
    if data.get('baseline_path') and ('baseline',data['baseline_path']) not in indexed:
        missing.append({'file':data['baseline_path'],'role':'baseline','reason':'baseline_layout_unindexed'})
    for material in data.get('materials',()):
        if material.get('role') in rule['financial_input_roles'] and ('source',material.get('path')) not in indexed and ('baseline',material.get('path')) not in indexed:
            missing.append({'file':material.get('path'),'role':'source','reason':'financial_source_unindexed'})
    return {'version':rule['version'],'authority':rule['authority'],'semantic_status':rule['semantic_status'],
            'scope':rule['scope'],'complete_office_document_claimed':False,'entries':entries,'missing_inputs':missing}
