/** Versioned enterprise income-statement vocabulary, independent of workbooks. */
export const NATIVE_FINANCIAL_RULES = {
  version:'financial-native-structure-v1',
  title:{pattern:/^合并利润表$/,basis:'An explicit consolidated income-statement caption supplies report role and scope.',
    counterexample:'A sheet name or a parent-only statement does not prove consolidated scope.'},
  unit:{pattern:/^(?:金额单位|单位)[:：]?(?:人民币)?(亿元|万元|元)$/,
    basis:'A standalone RMB unit declaration applies to its statement header.',counterexample:'A member name or a currency mention is not a unit declaration.'},
  header:{pattern:/^(?:项目|科目|报表项目)$/,
    basis:'A declared account axis and its merged row span delimit the actual column-header tree.',
    counterexample:'An unlabelled period note above or below the table cannot select a value column.'},
  non_actual:{pattern:/^(?:备考|模拟)(?:合并|母公司)?(?:财务报表|财务报告|利润表)$/,
    basis:'A pro forma or simulated report has a different reporting basis from actual statements.',
    counterexample:'A company name containing such words is an identifier, not a statement-role declaration.'},
  metrics:[
    {metric:'operating_revenue',pattern:/^(?:其中[:：]?)?营业收入$/,
      basis:'The standard income statement distinguishes operating revenue from total operating revenue.',counterexample:'营业总收入 and another income component do not substitute for this line.'},
    {metric:'interest_expense',pattern:/^(?:其中[:：]?)?(?:利息费用|利息支出)$/,
      basis:'An explicitly labelled interest expense line is distinct from finance expense.',counterexample:'财务费用 includes other components.'},
    {metric:'interest_income',pattern:/^(?:其中[:：]?)?利息收入$/,
      basis:'An explicitly labelled interest income line has its own identity.',counterexample:'Operating revenue or an amount in the next row is not interest income.'},
  ],
} as const;
