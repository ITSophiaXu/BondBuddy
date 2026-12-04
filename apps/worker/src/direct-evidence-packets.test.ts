import assert from 'node:assert/strict';
import test from 'node:test';
import {decodeDecisions,evidencePackets,evidenceSchema,type EvidenceGroup} from './direct-evidence-packets.js';
import {assertCodexConfig,loadCodexAdapterConfig} from './codex-adapter.js';
import {evidencePacketConfig,judge,packetStages,repairableIssueIds} from './direct-bounded-authoring.js';
import type {codexModelStage,StageContext} from './run-pipeline.js';

test('default runtime can send a bounded judgment using the enforced request-size limit',()=>{
  const config=evidencePacketConfig(loadCodexAdapterConfig({}),120_000,false);
  assert.doesNotThrow(()=>assertCodexConfig(config));
  assert.equal(config.timeout_ms,120_000);
  assert.equal(config.model_max_request_bytes,2*1024*1024);
});

function cell(i:number,scope='consolidated'):EvidenceGroup{
  const location='docx/t/'+i+'/1/2';
  return {id:'item'+i,kind:'table_cell',location,old:'300',scope,evidence:['baseline#'+location,'book#Sheet1!C4'],
    facts:[{source:'book#Sheet1!C4',value:'240'}],knowledge:[],allowed_actions:['replace','unresolved']};
}

test('a targeted repair advertises its precise IDs, permitted actions and row count',()=>{
  const packet=evidencePackets([cell(7)])[0]!;
  const schema=evidenceSchema(packet).properties.decisions;
  assert.equal(schema.minItems,1);
  assert.equal(schema.maxItems,1);
  assert.deepEqual(schema.items.properties.id.enum,['item7']);
  assert.deepEqual(schema.items.properties.action.enum,['replace','unresolved']);
  const counts:string[]=[];
  assert.equal(decodeDecisions(packet,{decisions:[{id:'item7',action:'replace',text:'amount',evidence:['invalid-ref']}]},
    reason=>counts.push(reason)),null);
  assert.deepEqual(counts,['evidence']);
});

test('resume reuses only an identical versioned prompt and packet schema',()=>{
  const packets=evidencePackets([cell(7)]);
  const [first]=packetStages(packets,[],true,{})!;
  const checkpoint={[first!.id+'_prompt']:{snapshot_id:'pinned'}};
  assert.equal(packetStages(packets,[],true,checkpoint)?.[0]?.id,first!.id);
  assert.equal(packetStages(packets,['different instructions'],true,checkpoint),null);
  assert.equal(packetStages(packets,[],true,{bounded_repair_0_prompt:{snapshot_id:'old'}}),null);
  assert.equal(packetStages([],[],true,checkpoint),null);
});

for(const repair of [false,true])test('only actionable groups reach the model in '+(repair?'repair':'initial judgment'),async()=>{
  const forced={...cell(3),allowed_actions:['unresolved'],reason:'ambiguous_denominator',
    unbound_fields:{share:'denominator_not_bound'}};
  const editable=cell(8);
  if(repair){
    const groups=[forced,editable];
    const blocked={id:forced.id,code:'disclosure_unverified'};
    const fixable={id:editable.id,code:'WORD_PROTECTION_CONTENT_LOSS'};
    assert.deepEqual([...repairableIssueIds(groups,[blocked])],[]);
    assert.deepEqual([...repairableIssueIds(groups,[blocked,fixable])],[editable.id]);
    assert.deepEqual([...repairableIssueIds(groups,[blocked,fixable,{code:'unknown'}])],[editable.id,undefined]);
  }
  const ctx={signal:new AbortController().signal,checkpoint:{},
    lease:{checkpoint:{direct_deadline_at:new Date(Date.now()+60*60_000).toISOString()}}} as unknown as StageContext;
  const sent:string[][]=[];
  const model:typeof codexModelStage=options=>({name:options.name,run:async()=>{
    const schema=options.schema as ReturnType<typeof evidenceSchema>;
    const ids=schema.properties.decisions.items.properties.id.enum;
    sent.push(ids);
    const decisions=ids.map(id=>id===forced.id
      ? {id,action:'unresolved',text:'model copied failure',evidence:['s0']}
      : {id,action:'replace',text:'240',evidence:['s0']});
    assert.ok(options.validate({decisions}));
    return {kind:'done',value:{decisions}};
  }});
  const config=loadCodexAdapterConfig({});
  const only=await judge(ctx,[forced],config,[],model,repair);
  assert.deepEqual(sent,[]);
  assert.ok('answers' in only);
  assert.deepEqual(only.answers.operations,[]);
  assert.deepEqual(only.answers.decisions,[{obligation_id:forced.id,action:'unresolved',reason:forced.reason,
    decided_by:'host',evidence:forced.evidence,unbound_fields:forced.unbound_fields}]);
  const mixed=await judge(ctx,[forced,editable],config,[],model,repair);
  assert.deepEqual(sent,[[editable.id]]);
  assert.ok('answers' in mixed);
  assert.deepEqual(mixed.answers.operations.map(op=>op.obligation_id),[editable.id]);
  assert.deepEqual(mixed.answers.decisions,only.answers.decisions);
  const old=packetStages(evidencePackets([forced]),[],repair,{})![0]!;
  const resumed=await judge({...ctx,checkpoint:{[old.id+'_prompt']:{snapshot_id:'pinned'}}},[forced],config,[],model,repair);
  assert.deepEqual(resumed,{outcome:{kind:'fail',code:'INPUT_REVISION_CONFLICT'}});
  assert.deepEqual(sent,[[editable.id]]);
  await assert.rejects(judge(ctx,[forced,{...editable,id:forced.id}],config,[],model,repair),/INPUT_REVISION_CONFLICT/);
});

for(const size of [256,512])test(size+' copies retain their locations and reuse one judgment',()=>{
  const packets=evidencePackets(Array.from({length:size},(_,i)=>cell(i)));
  assert.equal(packets.length,1);const packet=packets[0]!;
  assert.equal(packet.groups.length,1);
  const answers=decodeDecisions(packet,{decisions:[{id:'item0',action:'replace',text:'240',evidence:['s0']}]});
  assert.equal(answers?.operations.length,size);
  assert.equal(answers?.operations.at(-1)?.location,cell(size-1).location);
  assert.deepEqual(answers?.operations.at(-1)?.evidence,['book#Sheet1!C4']);
});

test('scope, authorized actions, evidence and a complete response bind every operation',()=>{
  const packet=evidencePackets([cell(0),cell(1,'parent')])[0]!;
  assert.equal(packet.groups.length,2);
  const good=packet.groups.map(g=>({id:g.id,action:'replace',text:'240',evidence:['s0']}));
  assert.equal(decodeDecisions(packet,{decisions:good})?.operations.length,2);
  for(const bad of [[good[0]],[good[0],good[0]],[good[0],{...good[1],action:'delete'}],[good[0],{...good[1],evidence:['other']}]]){
    assert.equal(decodeDecisions(packet,{decisions:bad}),null);
  }
});

test('a short model choice expands only to the host-indexed wording and locked sources',()=>{
  const group={...cell(8),kind:'narrative',allowed_actions:['insert_after'],suggested_insert:'本期合并短期借款为20万元。'};
  const p=evidencePackets([group])[0]!;
  const row={id:group.id,action:'insert_after',text:'@suggested_insert',evidence:['@bound']};
  assert.deepEqual(decodeDecisions(p,{decisions:[row]})?.operations[0]?.evidence,group.evidence);
  assert.equal(decodeDecisions(p,{decisions:[row]})?.operations[0]?.new,group.suggested_insert);
  assert.equal(decodeDecisions(p,{decisions:[{...row,text:'擅自新增',evidence:['@bound']}]}),null);
});

test('a verbatim host choice and its shorthand bind the same evidence for that action and group',()=>{
  const first={...cell(8),kind:'narrative',allowed_actions:['insert_after','replace','unresolved'],
    suggested_insert:'本期发行人合并余额为20万元。',suggested_replace:'发行人母公司余额为10万元。'};
  const other={...first,id:'other',location:'docx/p/74',suggested_insert:'本期发行人合并余额为28万元。'};
  const packet=evidencePackets([first,other])[0]!;
  const second={id:other.id,action:'insert_after',text:'@suggested_insert',evidence:['@bound']};
  for(const [action,choice] of [['insert_after','suggested_insert'],['replace','suggested_replace']] as const){
    const row={id:first.id,action,text:'@'+choice,evidence:['@bound']};
    const shorthand=decodeDecisions(packet,{decisions:[row,second]});
    assert.ok(shorthand);
    const literal={...row,text:first[choice]};
    assert.deepEqual(decodeDecisions(packet,{decisions:[literal,second]}),shorthand);
    for(const invalid of [{...literal,text:literal.text+' '},{...literal,text:other.suggested_insert},
        {...literal,text:first[choice==='suggested_insert'?'suggested_replace':'suggested_insert']},
        {...literal,action:'unresolved'},{...literal,evidence:['@bound','s0']}]){
      assert.equal(decodeDecisions(packet,{decisions:[invalid,second]}),null);
    }
  }
});

test('a risk reviewer can sign only the bound retain reason with its locked sources',()=>{
  const group={...cell(3),kind:'subsidy_risk_assessment',allowed_actions:['retain','insert_after'],
    suggested_retain:'核对补助及同期利润后，原文已说明补助减少对盈利的风险。',suggested_insert:'新增风险分析。'};
  const packet=evidencePackets([group])[0]!;
  const row={id:group.id,action:'retain',text:'@suggested_retain',evidence:['@bound']};
  const approved=decodeDecisions(packet,{decisions:[row]});
  assert.deepEqual(approved?.decisions,[{obligation_id:group.id,action:'retain',reason:group.suggested_retain,evidence:group.evidence}]);
  assert.deepEqual(approved?.operations,[]);
  assert.equal(decodeDecisions(packet,{decisions:[{...row,text:'任意结论'}]}),null);
  assert.equal(decodeDecisions(packet,{decisions:[{...row,action:'insert_after'}]}),null);
});
