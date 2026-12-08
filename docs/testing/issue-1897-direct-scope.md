# #1897 实现与验证回报（合并前待用户确认）

## 实现范围
- 新任务使用direct-docx-rules-v3、direct-task-scope-v1及direct-batch-v2；旧提示词源文件与旧规则的v1/v2输出保持基线内容，不原地覆盖v2。
- 两个遗漏风险/披露缺口原句已在新提示词中改写。知识、规则、参考募集书不解锁事实修改。
- 32类材料映射26个固定主题及原稿常见章节；historical/reference/other没有默认主题，五类财务资料共用数据、联动、新期分析主题。
- target.details已填字段只解锁对应差异；空字段不放开修改、0不是空值；资金用途逐成员、金额与单位整体绑定；未知发行信息保留并固定待确认。
- 非财务事实逐片段before/after绑定原件引文或表单；材料相同不改，片段外不连带润色。
- 宿主检查真实输出而非只信模型清单，保护旧分析及未改文字格式。模型改动与宿主财务补改分开复核，避免重复数字表配错与合法补改误拦。
- 宿主在delivery.json保存实际模板、选用提示词、规则文本、拼装任务及完整模型请求提示词SHA-256，以及范围策略和冻结证据记录哈希。
- 生成双A1伴随报告，不修改冻结清单及原评分器；未知宽分类不据此断言无材料，豁免仍待Lei在#1882决定。

## 验证环境和结果
Windows；Node 22+、Python 3.12.16，复用现有第三方依赖，所有BondBuddy工作区依赖指向本次独立工作区。无真实模型调用；新增原生交付测试的分页明确模拟，不代表LibreOffice实际分页或业务内容已获用户验收。

| 检查 | 结果 |
| --- | --- |
| Python test_direct_scope.py | 28通过，0失败 |
| Python test_scope_miss_report.py | 2通过，0失败 |
| Python test_direct_delivery.py | 7通过，0失败 |
| Python test_direct_batch.py | 6通过，0失败 |
| Python test_financial_occurrences.py | 50通过，0失败 |
| worker/API定向7组测试（规则、策略、准备收集、渲染报告、财务覆盖、输入、准入） | 17通过，0失败，0跳过 |
| 契约8组测试 | 77通过，0失败，0跳过 |
| 契约样例 | 182合成+12内部样例通过；4生命周期样例通过 |
| contracts/domain/规则注册/适用性/API/worker TypeScript编译 | 通过 |
| web tsc --noEmit + vite build | 通过 |
| 扩展受控编制/提示词/恢复检查 | 39项：37通过、2失败，0跳过 |

两项扩展失败：
1. host size rejection hands the original log to a repair turn and rechecks the real finalized Word：旧受控编制质量门返回WORD_QUALITY_REJECTED。
2. cross-issuer cross-product prose passes both preflight and host delivery without old-text padding：WORD_SOURCE_CONTENT_REDUCED/PROSE_LOST/CHAPTER_CONTENT_LOST。

对照方式：在本次独立工作区临时把file-authoring-stage.ts换回d4341e6f对应基线文件，重新编译，仅运行上述两个用例，均同样失败；随后无条件恢复本次文件并重新编译成功。没有声称全仓基线测试通过；不修改这些测试断言掩盖失败。

## 可复现命令
Python（PYTHONPATH=python，PYTHONUTF8=1，PYTHONIOENCODING=utf-8）：
- python -B -m unittest discover -s python/tests -p test_direct_scope.py
- 同样运行test_scope_miss_report.py、test_direct_delivery.py、test_direct_batch.py、test_financial_occurrences.py。

TypeScript：按根package.json构建顺序编译各工作区，再运行：
- node --test apps/worker/dist/direct-update-scope-workspace.test.js apps/worker/dist/direct-update-scope.test.js apps/worker/dist/direct-docx-rules.test.js apps/worker/dist/direct-docx-delivery.test.js apps/worker/dist/direct-financial-coverage.test.js apps/worker/dist/unified-input.test.js apps/api/dist/direct-docx-admission.test.js
- 设BONDBUDDY_TEST_PYTHON后运行file-authoring-format.test.js、file-authoring-recovery.test.js、file-authoring-instructions.test.js（上述扩展失败保留）。
- 公共契约按packages/contracts/package.json的check:examples对应子命令验证，另覆盖source-update-scope和update-financial-materials。

双A1伴随CLI：
python -m bondbuddy_file_authoring.scope_miss_report --frozen 原清单JSON --verdicts 原评分器逐ID漏改布尔结果JSON --input 锁定input.json --annotations 独立ID到主题代码JSON --output 伴随报告JSON
不写回输入原件。未知ID、重复ID或不完整评分结果报错；未知主题不自动排除。未跑真实v18时不能将合成测试4→2的示例计数当作真实A1。

## 未覆盖与状态
- v18提示词真实位置尚待Lei提供，未修改该路径。
- 真实v18两组A1均未运行；不是0，不称已豁免。
- 真实模型完整新生成、真实分页、固定金样和统一本地用户验收未执行。当前范围守卫是粗筛与来源/差异绑定，不代替法律事实、财务口径及因果解释的专业核验。
- other的便利apply子类型确认限DOCX/TXT/MD，其他格式不猜测；无法识别的子类型/章节转待人工确认。旧控制编辑路径不因本单新增修改权限。
- 无数据库迁移、无新增依赖。API启用v3前须先保证worker支持v3；旧worker不认识v3，回滚须保留v3在途任务的恢复兼容。
- 用户明确要求先回报、确认后合并：本PR保持草稿，Issue保持Open，不合并、不关闭、不部署。