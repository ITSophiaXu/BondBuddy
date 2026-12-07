import {spawnSync} from 'node:child_process';
import {mkdirSync,readFileSync,existsSync} from 'node:fs';
import {join} from 'node:path';
import {createHash} from 'node:crypto';

/** Small real-model fixture; generated only inside an isolated local runtime. */
export function financialSyntheticFixture(runtime,python){
 const dir=join(runtime,'financial-synthetic');mkdirSync(dir,{recursive:true});
 const code=`from docx import Document
from pathlib import Path
import sys
root=Path(sys.argv[1]);issuer='通用财务回归合成有限公司'
def document(filename,period,values):
 d=Document();d.add_paragraph(issuer);d.add_paragraph('募集说明书合成测试稿');d.add_paragraph('本文件仅供隔离本地功能测试，不含真实企业事实和发行安排。')
 d.add_heading('第五节 财务会计信息',1)
 for title,items in [('发行人合并资产负债表',[('资产总计',values[0]),('负债合计',values[1]),('所有者权益合计',values[2])]),('发行人合并利润表',[('营业收入',values[3]),('营业成本',values[4]),('净利润',values[5]),('归属于母公司所有者的净利润',values[6]),('少数股东损益',values[7])])]:
  d.add_paragraph(title+' 单位：万元');t=d.add_table(rows=len(items)+1,cols=2);t.cell(0,0).text='项目';t.cell(0,1).text=period
  for row,(label,value) in zip(t.rows[1:],items):row.cells[0].text=label;row.cells[1].text=str(value)
 d.add_paragraph(period+'，发行人合并资产总计为'+str(values[0])+'万元，负债合计为'+str(values[1])+'万元。')
 d.add_paragraph('资料未提供的其他事项待人工确认。')
 d.save(root/filename)
document('original.docx','2025年末',[100,40,60,100,60,10,8,2])
document('source.docx','2026年6月末',[130,50,80,120,70,15,12,3])
`;
 if(!['original.docx','source.docx'].every(name=>existsSync(join(dir,name)))){
  const result=spawnSync(python,['-X','utf8','-c',code,dir],{encoding:'utf8',windowsHide:true});
  if(result.status!==0)throw Error(result.stderr||'Synthetic Word fixture creation failed');
 }
 return {case_id:'synthetic-financial',synthetic:true,issuer:'通用财务回归合成有限公司',market:'sse',offering:'private',
  requested_target_cutoff:'2026-06-30',source_latest_cutoff:'2025-12-31',target_confirmation:{status:'confirmed'},
  files:[['original.docx','historical'],['source.docx','audit']].map(([name,upload_role])=>{const path=join(dir,name);return {file_id:name,path,upload_role,sha256:createHash('sha256').update(readFileSync(path)).digest('hex')};})};
}
