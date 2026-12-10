"""PR0-derived real XLSX and parser evidence for the native mapper tests."""
import copy,hashlib,json,random,tempfile
from decimal import Decimal
from pathlib import Path
from .fixtures import generate
from bondbuddy_document_parser.parser import parse_request


def native_fixture(transform):
    base=generate(transform=transform if transform!='shifted' else 'identity')
    wb=base.workbook;ws=wb.active;ws.delete_rows(1,ws.max_row)
    rng=random.Random(119+len(transform));offset=rng.randrange(2,8) if transform=='shifted' else 0
    name=base.data['target']['issuer_name'];ws.title='合成'+str(len(transform))
    end=base.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4]);month=int(end[5:7])
    start=f'{year}-01-01';period=f'{year}年度' if month==12 else f'{year}年1—{month}月'
    if transform=='quarter':
        quarter=(month-1)//3+1;period=f'{year}年第{quarter}季度';start=f'{year}-{(quarter-1)*3+1:02d}-01'
    unit='亿元' if transform=='unit' else '万元'
    a=Decimal(str(generate(transform=transform if transform!='shifted' else 'identity').workbook.active.cell(4,3).value))
    metrics=[('营业收入','operating_revenue',a),('其中：利息费用','interest_expense',a/7),('利息收入','interest_income',a/11)]
    if transform=='rows':rng.shuffle(metrics)
    label_col=1+offset;value_col=label_col+2;title_row=1+offset
    ws.cell(title_row,label_col,'合并利润表');ws.cell(title_row+1,label_col,'编制单位：'+name)
    ws.cell(title_row+2,label_col,'金额单位：人民币'+unit)
    ws.cell(title_row+2,value_col,period);ws.cell(title_row+3,label_col,'项目');ws.cell(title_row+3,value_col,period)
    expected=[]
    for i,(label,metric,value) in enumerate(metrics,title_row+5):
        literal=f'{value:.2f}';ws.cell(i,label_col,label);ws.cell(i,value_col,literal)
        expected.append({'metric':metric,'period':{'start':start,'end':end},'unit':'hundred_million_yuan' if unit=='亿元' else 'ten_thousand_yuan','value':literal})
    with tempfile.TemporaryDirectory() as td:
        path=Path(td)/'synthetic.xlsx';wb.save(path);digest=hashlib.sha256(path.read_bytes()).hexdigest()
        response=parse_request({'schema_version':'document-parse-request-v1','request_id':'synthetic-native',
            'material':{'material_id':'synthetic-material','material_version':1,'media_type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        'sha256':digest,'authorized_local_path':str(path.resolve())},'options':{}})
    assert response['status']=='parsed',response.get('warnings')
    request={'schema_version':'semantic-fact-extraction-request-v1','owner_user_id':'synthetic-owner','project_id':'synthetic-project',
        'input_revision':1,'input_hash':'a'*64,'issuer_identity_record_id':'synthetic-identity','issuer_identity_version':1,
        'issuer_identity_hash':'b'*64,'entity_id':'synthetic-entity','material_id':'synthetic-material','material_version':1,
        'material_sha256':digest,'parse_snapshot_id':'synthetic-snapshot','parse_response_sha256':hashlib.sha256(json.dumps(response,sort_keys=True).encode()).hexdigest(),
        'parser_version':response['parser_version'],'records':response['records']}
    return {'request':request,'completion':{'status':response['status'],'warnings':response['warnings']},'expected':expected}


if __name__=='__main__':
    print(json.dumps({t:native_fixture(t) for t in ('identity','rename','scale','perturb','annual','half','quarter','unit','rows','columns','shifted')},ensure_ascii=False))
