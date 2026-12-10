"""Independent formula evidence from original XML and independently parsed sources.

No plan, checker expected, primary fields or primary formula evaluator is read.
"""
import ast,re
from decimal import Decimal,InvalidOperation
from .word_patch import q,paragraph_text
from .financial.primitives import account,compact,DEFAULT_FORMULAS,FLOW
from .financial.semantic_rules import FORMULA_RULES


class OriginalFormulas:
    def __init__(self,reviewer,baseline,observations=None):
        self.reviewer=reviewer;self.expressions={};self.cache={}
        for node in baseline.iter(q('p')):
            for line in re.split(r'[；;\n]',paragraph_text(node)):
                line=compact(line).replace('＝','=')
                if '=' not in line:continue
                left,right=line.split('=',1)
                left=re.sub(r'^.*?\([0-9]+\)','',left)
                name=account(left)
                self.expressions.setdefault(name,set()).add(right.rstrip('。'))
        from .direct_financial_review import scan,rounded
        conventions={}
        records=observations if observations is not None else scan(baseline,reviewer.issuer,target=True,baseline_periods=reviewer.baseline_periods)
        for record in records:
            key=record['key']
            if not key or key[2] not in FORMULA_RULES['corroborated_totals'] or record.get('unit')=='%':continue
            choices=[]
            for names in FORMULA_RULES['corroborated_totals'][key[2]]:
                values=[self._term(name,key,set()) for name in names]
                if all(v is not None for v in values) and rounded(sum(values),record['quantum'])==record['value']:choices.append(names)
            if len(choices)==1:conventions.setdefault(key[2],set()).add(choices[0])
        for name,choices in conventions.items():
            if len(choices)==1 and name not in self.expressions:self.expressions[name]={'+'.join(next(iter(choices)))}

    def _term(self,name,context,seen):
        from .direct_financial_review import _descriptor
        raw=[k for k in self.reviewer.index if k[0]==context[0] and k[1]==context[1] and k[2]==name
             and not k[3] and k[4]=='whole' and k[7]=='account' and not k[8] and k[10]==context[10]
             and k[11]=='RMB' and (k[6]!='flow' or k[9]==(context[9] or context[10][:4]+'-01-01'))]
        if len(raw)==1:return self.value(raw[0],seen)
        if len(raw)>1:return None
        key=_descriptor(context[0],'主要财务指标',name,'',context[1],{'start':context[9] if name in FLOW else None,'end':context[10]},'元')
        return self.value(key,seen) if key else None

    def value(self,key,seen=None):
        if not key:return None
        if key in self.cache:return self.cache[key]
        records=self.reviewer.index.get(key,[])
        if records:
            from .direct_financial_review import rounded
            if key in self.reviewer.reconciliation_conflicts or self.reviewer.source_identity_incomplete(key):return None
            quantum=max(r['quantum'] for r in records)
            return records[0]['value'] if len({rounded(r['value'],quantum) for r in records})==1 else None
        seen=set(seen or ())
        if key in seen or key[3] or key[4]!='whole' or key[8]:return None
        seen.add(key)
        expressions=self.expressions.get(key[2])
        if not expressions and key[2] in DEFAULT_FORMULAS:expressions={DEFAULT_FORMULAS[key[2]]}
        if not expressions or len(expressions)!=1:return None
        expression=next(iter(expressions));tokens=re.split(r'([+*/()\-])',expression.replace('×','*').replace('÷','/').replace('－','-').replace('−','-'))
        values={};pieces=[]
        for token in tokens:
            if not token:continue
            if token in '+-*/()':pieces.append(token);continue
            try:Decimal(token);pieces.append(token);continue
            except InvalidOperation:pass
            name=account(token)
            if name=='息税折旧摊销前利润':name='EBITDA'
            name={'流动资产':'流动资产合计','流动负债':'流动负债合计'}.get(name,name)
            value=self._term(name,key,seen)
            if value is None:return None
            symbol=f'v{len(values)}';values[symbol]=value;pieces.append(symbol)
        try:
            def evaluate(node):
                if isinstance(node,ast.Expression):return evaluate(node.body)
                if isinstance(node,ast.Name):return values[node.id]
                if isinstance(node,ast.Constant) and isinstance(node.value,(int,float)):return Decimal(str(node.value))
                if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
                    return evaluate(node.operand)*(1 if isinstance(node.op,ast.UAdd) else -1)
                if isinstance(node,ast.BinOp):
                    a,b=evaluate(node.left),evaluate(node.right)
                    if isinstance(node.op,ast.Add):return a+b
                    if isinstance(node.op,ast.Sub):return a-b
                    if isinstance(node.op,ast.Mult):return a*b
                    if isinstance(node.op,ast.Div):return a/b
                raise ValueError('unsupported_original_formula')
            value=evaluate(ast.parse(''.join(pieces),mode='eval'))
        except (ValueError,SyntaxError,KeyError,InvalidOperation,ZeroDivisionError):return None
        self.cache[key]=value
        return value
