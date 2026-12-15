# #1815：目标明细范围与自动写回保护

本次修复范围：借款分类表的科目继承、受限资产子项身份，以及这两类明确完整分类表的独立加总和局部回滚。关联 #1815、#1825；只覆盖相关子集，不关闭既有质量主单。

代码测试提交：`dd105e5bd53fdb141719c976bf130d3ad43ada95`，基线 `4ed43e573e2d9a597a49af1ef0c84451ab2b5258`，PR base 为 `development/v1.0.3`。工作树干净时执行真实原件回放；本文件为后续文档补充，不冒用后续PR head作为原测试版本。

## 行为

- 借款类别表优先使用最近的明确借款主语，不能跨过其他科目声明继续继承旧标题。只有“借款类别”而没有短期/长期的明确证据时，不将合计猜成某个主表科目；歧义保留为未核实。
- 来源和目标都保留受限范围与受限原因。保证金、冻结等子项不能通过同名“货币资金”连接到主表总额；没有同口径来源时保留模型值并报告。当前自动写回仍限原有已证明的主表字面金额，不新增复杂附注自动纠正权限。
- 对明确、完整、单层的借款分类表和受限资产表，从实际单元格独立比较分项与合计。只比较同期间、金额列和一致单位；空白/横线、其中行、未知借款类别、重复限定、嵌套小计不被强行当作完整关系，亦不视为通过。
- 自动补改新增或扩大矛盾时，按实际目标表格和期间定位相关修改组，保留其他独立修改。检查不依赖修复计划的 expected 金额。
- 不关闭PDF索引、误删恢复或自动写回，不增加模型调用或人工确认门槛。

没有新增依赖、环境变量、迁移或公共API字段；`detail_sum_errors` 是完整财务审计的内部附加统计，摘要通过既有问题列表和状态呈现。旧冻结计划仍可读取；不重新认证缺失的目标身份。

## 自动化测试

环境：固定本地镜像 `bondbuddy-checker-local:4ed43e573-20261215-v2` 仅复用依赖、Node worker包装器和LibreOffice；Python源代码只读绑定实际测试提交。Docker `network=none`，只读根目录，未传供应商凭证。

| 范围 | 结果 |
|---|---|
| `test_financial_target_identity.py` | 13通过，0失败，0跳过；包含元/万元/亿元及不同年份变形 |
| 完整 `test_financial*.py` | 136项：127通过，9失败，0跳过 |
| 未修改主线的相同财务集合 | 123项：114通过，同名9项失败，0跳过；新增失败0 |
| `test_pdf_financial_layout.py` | 7通过，0失败，0跳过 |
| `test_direct*.py` | 30通过，0失败，0跳过 |

新增定向测试包含正确金额不动、可靠来源纠正错误主表和借款合计、限定冲突不猜填、完整加总检出、部分资料不强求平衡、局部回滚及重复执行/拒绝修订还原。先在未修复代码上复现原有错改和检查缺口，再修复。测试覆盖包含子用例，不能简单叠加表中数字为去重测试总数。

主线已存在的9项失败均位于 `test_financial_eval_regressions.EvalFinancialRegressions`，本次实测名称完全一致，没有修改或跳过这些断言：

- `test_caption_period_rewrite_keeps_exact_table_identity`
- `test_contiguous_expense_series_and_ratio_use_each_period_once`
- `test_field_cache_keeps_each_distinct_table_mapping`
- `test_implicit_period_group_survives_repeated_historical_reference`
- `test_live_capital_risk_keeps_annual_snapshot_granularity`
- `test_missing_interest_component_does_not_clear_independent_ebitda`
- `test_segment_margin_in_neutral_heading_uses_same_scope_as_revenue`
- `test_unknown_component_does_not_block_known_series_in_same_sentence`
- `test_unknown_other_sentence_does_not_block_sourced_sentence`

这些失败保留为既有缺口，不声称完整回归全绿，也不在本次修复中扩大公式/正文写回权限。

可复跑（设置 `PYTHONPATH=python`，使用具备项目文档依赖的Python）：

```text
python -B -m unittest discover -s python/tests -p test_financial_target_identity.py -v
python -B -m unittest discover -s python/tests -p test_financial*.py -v
python -B -m unittest discover -s python/tests -p test_pdf_financial_layout.py -v
python -B -m unittest discover -s python/tests -p test_direct*.py -v
```

## 真实材料离线回放

使用既有模型交稿与六份原件，重新校验文件SHA并重建财务索引，执行当前Python与实际 `checkAndRenderDirectRevision` worker包装器、自动写回、LibreOffice渲染；未请求新模型稿，也未经过新生成任务的计费链路。没有运行新模型或生产任务。

- 本地专项原有4处检查器误改全部消除，原先被回改的48处模型修改保留48/48。
- 所有原有表内段落接受视图与保存模型交稿相同，无其他新增表格改写；64张原表保留，结果146页。
- 用同一独立检查器读取此前错误交付，检出3组明确明细加总矛盾；本次成果为0组。
- 拒绝本轮修订逐段还原锁定原稿。
- 第二次检查0补改，Word字节不变。
- 输出SHA256：`b59f5cb23b8766f45c0b97c025222caf895bfdad7e9e0f4f8e0e9bb78a6fb37a`。

原始材料、首次修复成果、失败对照稿、完整审计、实际运行时间、逐项独立核验及源码/输入/结果SHA保存在用户指定的本地实验归档，不提交客户原件、金额或路径。原模型生成版本 `f594a9ba09a1e0fa10375c898ab5614ac509efa0` 与本次检查器版本分别记录；worker包装器为4ed43e573未改代码，Python为dd105e5bd。

财务状态仍为 `mismatch`，51类来源冲突仍保留。本次专项通过不能代替整稿财务验收、跨项目完整真实生成或用户实际验收。此前运行的本地网页测试栈仍保持固定4ed43e573，本PR未替换它、未合并、未部署。

代码完成，尚未部署，待统一发布。用户集成验收仍需在采用本PR的固定版本上进行。