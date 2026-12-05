"""Read a dated issuer bank-facility schedule with printed totals and drawdown restrictions."""
import re
from .direct_source_facts import amount, compact, periods


TITLE=re.compile(r'^(?:表\d+[-.]\d+)?(?:截至|截止至?)?(\d{4}年\d{1,2}月(?:\d{1,2}日|末))'
    r'[,，]?(?P<owner>.+?)(?:的)?(?:各家|全部|主要(?:合作|贷款)?)银行授信(?:与使用|及使用)?(?:情况|明细)(?:表)?$')
COLUMNS=(('授信银行','贷款银行','银行名称'),('授信总额','授信额度','总授信额度'),
    ('已用额度','已使用授信额度','已使用额度','已用授信额度'),('剩余可用额度','可用额度','可用授信额度','剩余可用授信额度'),
    ('使用限制','用途限制','支用限制','可用额度使用条件'))
UNIT=re.compile(r'(?:金额)?单位[:为](?:人民币)?(元|千元|万元|亿元)')


class FacilitySchedule:
    """Captions, currency, columns and arithmetic must belong to one physical table."""
    def __init__(self,issuer,end):
        self.issuer,self.end=issuer,end
        self.reset()

    def reset(self):
        self.who=self.unit=self.columns=None
        self.refs=set()
        self.entries={}

    def observe(self,row):
        row=[(compact(value),ref) for value,ref in row]
        cells=[(s,r) for s,r in row if s]
        if not cells:
            return None
        text=''.join(s for s,_ in cells)
        if m:=TITLE.fullmatch(text):
            self.reset()
            who=m['owner']
            if who in (self.issuer,self.issuer+'及其主要子公司',self.issuer+'及其子公司') and (
                    [d for d,k,_ in periods(m[1]) if k=='point']==[self.end]):
                self.who=who
                self.refs.update(r for _,r in cells)
            return None
        if self.who is None:
            return None
        if not self.columns and self.unit is None and (m:=UNIT.fullmatch(text)):
            self.unit=m[1]
            self.refs.update(r for _,r in cells)
            return None
        if self.unit and self.columns is None:
            matches=[[i for i,(value,_) in enumerate(row) if value in names] for names in COLUMNS]
            if all(len(found)==1 for found in matches):
                self.columns=[found[0] for found in matches]
                self.refs.update(row[c][1] for c in self.columns)
                return None
        if not self.columns or max(self.columns)>=len(row):
            self.reset()
            return None
        pairs=[row[c] for c in self.columns]
        bank,*numbers,restriction=(s for s,_ in pairs)
        values=tuple(amount(v) for v in numbers)
        if (any(v is None or v<0 for v in values) or values[0]!=values[1]+values[2]
                or bank in self.entries or not bank):
            self.reset()
            return None
        self.refs.update(r for _,r in pairs if r)
        if bank not in ('合计','总计'):
            if '银行' not in bank or not restriction or restriction in ('-','—','待确认','待核'):
                self.reset()
                return None
            self.entries[bank]=(values,restriction)
            return None
        result=None
        if self.entries and all(sum(v[0][i] for v in self.entries.values())==value for i,value in enumerate(values)):
            y,m,d=map(int,self.end.split('-'))
            amounts=[f'{v:f}{self.unit}' for v in values]
            terms='、'.join(name+'：'+restriction for name,(_,restriction) in self.entries.items())
            if restriction:
                terms+='，合计栏注明'+restriction
            result=(f'截至{y}年{m}月{d}日，{self.who}各家银行授信总额{amounts[0]}，已用额度{amounts[1]}，'
                    f'剩余可用额度{amounts[2]}，使用限制为{terms}。',sorted(self.refs),[])
        self.reset()
        return result
