"""Keep a disaggregation and any computed residual with the physical columns used to derive it."""
from .direct_asset_note_disclosures import current_balances, disclose_source_period
from .direct_note_period_limits import source_columns


class SchedulePeriod:
    def __init__(self,sources,day):
        self.sources=sources
        self.day=day
        self.columns=source_columns(sources,day)
        self.cited=set()
        self.details=[]

    def printed(self,ref,label):
        field=self.columns.get(ref)
        if not field:
            return False
        self.cited.add(ref)
        self.details.append(f'{label} {field.value:,.2f}{field.unit}')
        return True

    def derived(self,operands,detail):
        affected=self.columns.keys() & set(operands)
        if not affected:
            return False
        self.cited.update(affected)
        self.details.append(detail)
        return True

    def disclose(self,builder,caption,topic,account,refs,*,account_label=None):
        if not self.details:
            return
        controls,statement=current_balances(self.sources,account,self.day)
        text=(f'截至{self.day}，合并资产负债表列示{account_label or account}总额{controls[0]:,.2f}元。'
              f'附注的{topic}期末余额列中，'+'；'.join(self.details)+'。')
        disclose_source_period(builder,self.sources.blocks[caption],self.day,self.cited,text,
                               refs|statement,topic,lists_each_field=True,statement_can_date_fields=False,
                               reason='disaggregated_schedule_period_unverified')
