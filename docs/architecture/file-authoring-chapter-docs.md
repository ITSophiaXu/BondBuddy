# File Authoring：宿主拆章、验章与修订导出

**第 3 层，2026-12-14。** [chapter_docs.py](../../python/bondbuddy_file_authoring/chapter_docs.py) 是独立的宿主工具，不是新的编制入口。沿用[工作区](file-authoring-workspace.md)的一份原件和[统一任务执行](file-authoring-task-runtime.md)的收集边界。本层没有调用模型、接入 Worker 路由、修改计费或发布文件。下图中的章任务可用合成文件代替。

```mermaid
flowchart TD
    A["同一 Run 的 input.json、历史 DOCX、XLSX"] --> P["prepare：核对锁定输入、按原稿大纲拆章"]
    H["可选：宿主冻结的 Direct 清单及其摘要"] --> P
    P --> F["宿主私有：manifest、财务清单、各章可信卡片"]
    F --> C["仅将本章 input.json 和 chapter.md 复制到独立 cwd"]
    C --> O["章任务输出 chapter.md 和 report.json"]
    O --> V["宿主收集后 validate：身份、块序、允许值、报告"]
    F --> V
    V --> M["merge：重验全集，按原稿物理顺序生成操作"]
    M --> E["export：重新合并，从原件一次写出修订候选"]
    E --> Q["拒绝还原、接受值、冻结分母财务复核"]
    Q --> D["原子生成 tracked.docx 和 delivery.md"]
    D -.下一层.-> W["原 word_delivery：独立交付门禁"]
    V -->|不合格| X["失败，不发布局部文件"]
    M -->|缺章或多章| X
    Q -->|不一致| X
```

## 调用边界

宿主提供独占的 `root`，不能是模型 cwd。`run_id` 和 `input_hash` 取自可信 Run，不能从章报告或任务目录反推。`root/input.json` 使用现有 `codex-file-input-v1`，`materials[].path` 为相对路径，保留原件位置和版本、SHA-256、`baseline_path`、`baseline_sha256`、`revision_author`、`target`、`source_reporting_periods`、`requirements`。本工具不读取项目库、不下载文件、不授权恢复。Worker 仍须先校验归属、锁定版本、租约与调用身份。

```text
root/
  input.json                         宿主锁定输入
  materials/                         单份原件，路径以 input.json 为准
  financial-plan.json                可选，外部已有的可信清单
  chapters/                          prepare 原子生成，不允许预建
    manifest.json                    按原稿排序的任务及摘要
    financial-plan.json              给后续 Direct 验收的冻结清单
    c001/{input.json,chapter.md}      仅这两个文件进入本章任务
    c002/{input.json,chapter.md}
  results/c001/output/               宿主收集回读的本章候选，不是模型活目录
    chapter.md
    report.json
  results/c002/output/...
  output/                            export 原子生成，不允许预建
    tracked.docx
    delivery.md
```

```powershell
$env:PYTHONPATH=(Resolve-Path python).Path
$binding=@('--root',$root,'--run-id',$runId,'--input-hash',$inputHash)
python -m bondbuddy_file_authoring.chapter_docs prepare @binding
# 宿主逐章收集后调用；示例仅列首章
python -m bondbuddy_file_authoring.chapter_docs validate @binding --task-id c001
python -m bondbuddy_file_authoring.chapter_docs merge @binding
python -m bondbuddy_file_authoring.chapter_docs export @binding
```

Python 函数的公共前三个参数为 `(root: Path, run_id: str, input_hash: str)`。CLI 成功退出 0，stdout 一份 JSON，含 `version: "chapter-docs-v1"`、`ok: true`。检查失败非零退出，常规业务错误含 `ok: false`、`error`（如 `CHAPTER_FACT_MISMATCH:c002:docx/t/10/1/1`）。非零、进程中断、输出缺失或无法解析都不能当成成功；不能因目录中存在旧文件而继续。

| 动作 | 输入与结果 |
|---|---|
| `prepare(..., plan_sha256=None)` | 返回 manifest：`run_id,input_hash,input_sha256,plan_sha256,evidence,tasks:[{task_id,title,sha256}]`。`sha256` 绑定该章可信 `input.json` 字节。宿主须将 manifest 与任务卡片保存在任务不可写的位置。 |
| `validate(..., task_id)` | 只读一章，返回 `report,operations`；CLI 仅返回 `task_id,result,operations` 数量和 `pending` 数量。它不签发可跳过复验的凭证。 |
| `merge(...)` | `results` 下的名字集合必须与全部任务相同。重读、重验，返回 `manifest,reports,operations`，CLI 只返回章数和操作数。无 Word 写入，不接受任务自带的操作日志。 |
| `export(...)` | 内部重新 `merge`，可省略单独的 `merge` 命令。核对原件和计划摘要，调用 `direct_batch.write_tracked`，仅输出一份候选及摘要。返回 `chapters,operations,compared_positions,evidence,pending,content_review:"not_performed",render:"not_run"`。 |

**财务清单二选一。** 默认 `literal_xlsx`：宿主从已打开的原稿正文及每个不同路径的 XLSX 构建一次 `financial-occurrences-v1`，不要再调用 `prepareDirectFinancialWorkspace`。拒绝隐藏工作表、公式和错误格，要求识别表头主体和唯一金额单位。已有 Direct 清单时改用 `prepare @binding --plan-sha256 <宿主冻结字节的摘要>`，从 `root/financial-plan.json` 核对摘要、版本、输入和原稿绑定，不从可写 `scratch` 读取。该模式为 `direct_cached`，只能证明与既有清单一致，未独立复查表头主体、单位冲突、工作表可见性或公式缓存；宿主没有独立保证时不要选用。两种模式后续验章、合并、导出都不重开 XLSX。下游取 `chapters/financial-plan.json` 的实际字节和 `plan_sha256`，不要用模型提供的清单。

## 章级数据契约

`source_outline.paragraph_roles` 解析样式继承、大纲级别及跨段 TOC 域。只用正文直属的零级标题切分，排除目录样式、域及常见带页码目录行；首章以前的部分留在原件，不授权修改。每段、每个物理单元格或其他不透明正文节点有固定 ID。`docx/p/I` 和 `docx/t/I/R/C` 均从零开始，`I` 计入正文中的非段落对象，`C` 是实际 `w:tc` 下标，不展开合并格。标题、复杂对象、纵向续格和没有可信改动的内容均锁定。

宿主在内存预演现有 `financial_occurrences.repair_document`，只提取可定位且审计一致的等形文字差异，不保存预演 Word。章卡含 `version,run_id,input_hash,task_id,title,blocks`。每块含 `id,text`；可改块另含 `replacement,facts`。金额来源含 `source,source_sha256,location`（工作表及 A1 单元格）、`account,scope,period,start,unit,expected`（原币元值，显示值按原精度换算）。映射表头的期间替换由清单决定，`facts` 为空。**不允许自由改写**；章任务可报告疑点，不能自行替换来源、补数字或以整篇无改动冒充更新。

`chapter.md` 第一行 `<!-- chapter-docs-v1 <卡片 SHA-256> -->`，其后每块一行，标记后是 UTF-8 JSON 字符串。输出仅把 `edit` 行的字符串改为卡片的 `JSON.stringify(replacement)`，不改标记，不增删空行。允许 LF、CRLF 和可选的结尾换行。示例（合成）：

```text
<!-- b:docx/p/5 locked --> "第一章 概况"
<!-- b:docx/p/6 edit --> "截至2025年末，发行人合并资产总计为100.00万元。"
```

`report.json` 示例（合成）：

```json
{"task_id":"c001","result":"changed","summary":"更新合并资产总计和截止日","pending":["请复核披露范围"],"no_change_reason":null}
```

`result` 必须与实际改动相符；`no_change` 必填非空 `no_change_reason`，`changed` 可省略、填 `null` 或空串。`pending` 是字符串数组，无待办时为 `[]`。摘要、待办和原因均为非空单行、每项最多 1000 字符。拒绝未知或重复字段。报告仅作自述，待办进入 `delivery.md` 的“待人工确认”，不等于已解决。

## 第 4 层准入与未验证范围

- 只支持一个历史 `uploaded_source` DOCX、已确认同企业同市场品种、向后滚动的已确认期间、其余材料均为财务/中报/审计 XLSX。显式源信息不得与目标矛盾，`update_confirmation` 必须匹配本次目标。已有未决修订、续改、复核、受控格式、PDF、其他材料、**非空补充要求**均拒绝；不解读知识包或完成行业规则审查。
- 仅处理可核实期间、口径和单位的直接金额及其表头。无来源、冲突、漏项、派生公式、增删行列、原表期间与申报窗口不匹配、改动落入受保护区域或无有效修订时拒绝。未覆盖的普通文本和图形原样保留，不能据此声称全文事实正确。复杂目录、非标准标题、未识别的披露位置仍需人工核对。
- `prepare` 按 CRLF 保守计算原章和目标章 UTF-8 字节，超过 Runner 的 256 KiB 返回 `CHAPTER_MARKDOWN_TOO_LARGE:<task_id>`，不截断、不自动拆小节。每个结果文件和总 `delivery.md` 也限 256 KiB，最多 5000 个修改位置。缺失、重复、错序、越界、旧 Run、错误金额或期间均不能导出。宿主必须在派发前处理准入失败，不能在调用后悄悄切换整篇或重复付费。
- `output` 是私有候选。拒绝本次修订应还原原稿，接受后逐处复核预期值，再按冻结分母执行财务审计。文档处理不替代 `word_delivery`、逐表检查、渲染、人工验收或发布门禁，不新增清洁稿下载。

[合成测试](../../python/tests/test_chapter_docs.py)覆盖三章、目录域、合并格、章结果乱序、拒绝还原、接受视图与原 Direct 财务验收。仅模拟 LibreOffice 渲染，未使用真实客户材料或模型。
