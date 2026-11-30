# 募集更新评测

第一期通过两份成对文稿建立应改清单，并从同期财务材料建立核心指标表。旧稿与目标稿的差异描述应改内容，评分时用同一算法提取旧稿与任意成果的差异，再按数字、文字、结构、格式四个维度逐项核对。金额和比率按原始财务来源核验。

工程环境为 Node 22、Python 3.11。运行 `npm ci` 和 `python -m pip install -r python/requirements-dev.txt` 后用 `npm run test:eval` 执行合成测试、schema 校验及数据护栏。在 Windows 上可用 `BB_EVAL_PYTHON` 指定 Python 解释器的绝对路径。合成 DOCX/XLSX 由 `python scripts/eval/fixtures/synthetic/make_fixture.py --out <临时目录>` 动态生成。

`schemas/` 定义案例、应改清单、核心表、指标集、运行、成绩、性能基线、质量基线、上线记录、例外、勘误和价格表的数据格式。`lib/` 提供受限私有路径、哈希封存、运行计划和 schema 校验。`node scripts/eval/check-no-private-data.mjs` 校验评测目录；在评测机设置 `BB_EVAL_HOME` 后还会核对私有清单中的原件哈希。

私有评测目录须位于本机受限、加密、非云同步存储。`materials/` 按原件哈希寻址，`cases/` 隔离各案的标准稿，`expect/`、`core/`、`scores/`、`reports/` 存放私有结果。原件角色按案例登记。独立案例可以引用相同的原件。仓库中的案例索引只存匿名标识、哈希、标签和私有引用。仓库测试只使用虚构材料。

后续本地环境使用 Copilot，线上环境使用 DeepSeek；通道差异对回归判断的影响属于待实测的假设。质量回归逐项与同环境冻结成绩比较，性能基线与质量基线分别建立和审批。本期仅进行离线文稿比较。

## 案例登记

设置绝对路径 `BB_EVAL_HOME`。通过 `BB_EVAL_CASES_DIR` 或 `--case-dir` 指定本批案例的索引目录。每个案例有独立 ID、来源角色、目标期间及结果目录。

```sh
npm run eval:intake -- --case-id upd-synthetic-001 --split dev \
  --historical /private/example/historical.docx --gold /private/example/gold.docx \
  --financial /private/example/financial.xlsx --requirements /private/example/requirements.txt \
  --authorization /private/example/authorization.md --provided-by local-operator \
  --market sse --offering private --pending-policy other \
  --source-cutoff 2025-12-31 --target-cutoff 2026-06-30
npm run eval:list
```

`--financial`、`--interim`、`--notes`、`--audit` 各自可重复。跨品种更新同时给 `--relation cross_product`、`--source-market` 和 `--source-offering`。归档样本可用 `--from-sample rq-202509 --sample-root <授权批次私有目录>`，登记会核对原件哈希。提供的模型厂商范围记录在 `--allowed-providers` 中；纯本地比较可留空。

## 核心指标

`BB_EVAL_HOME` 和 `BB_EVAL_CASES_DIR` 使用案例登记时的设置。在每个案例上分别运行以下命令。

```sh
npm run eval:core:draft -- --case upd-synthetic-001
npm run eval:core:freeze -- --case upd-synthetic-001 --sheet "$BB_EVAL_HOME/core/upd-synthetic-001/core-review-v1.xlsx"
```

工作簿包含说明、主体与期间、指标、位置、公式五张表。每个财务值保留同期原件哈希、物理定位和显示单位，比例保留分项证据。可核实的值与目标稿逐处交叉检查，来源冲突、材料不足、目标未定位或不适用各带原因。冻结保存版本、SHA-256 和自动核验方式。修订已冻指标时，用 `--version` 起草新版本，再给冻结命令传入 `--change-note`。

主体核验可读取本案私有 `source-evidence/<case_id>/entities.json`。记录格式为 `eval-entity-evidence-v1`，包含案例 ID、基础稿和目标稿 SHA-256、发行人、别名、允许的关联方及待检测的外来主体名单。建尺会验证指纹并排除本案发行人和关联方。缺少名单时，核心表记录该项覆盖不足。

更正名单时另存 `entities-v2.json`，继续修订可递增编号。新建核心表核验并绑定最新版本，既有冻结件仍指向当时使用的原文件和哈希。

对单独登记的历史政策样本，将 `BB_EVAL_CASES_DIR` 指向归档索引，然后运行 `npm run eval:core:from-policy -- --case upd-rq-202509`。转换核对原政策的科目及位置，另列新指标。

## 应改清单

```sh
npm run eval:expect -- --case upd-synthetic-001
npm run eval:expect -- --case upd-synthetic-001 --freeze
```

草案按本案基础稿和目标稿生成，记录数字、文字、结构、格式四个维度。标准稿与原结构、原显示精度或相邻历史列要求冲突时，附带的私有偏离明细保留原始位置。草案与冻结版本均可在本地 `expect/<case_id>/` 查看。

目标稿新增或改动的期间若缺少可解析的定义，或目标金额为空白、写法无法解析，清单保留该项。偏离明细按项目 ID 记录两稿位置及观察到的原值，供复核参照缺口。

低于 90% 段落对齐率时，操作员可先核对应改清单及偏离明细。经确认后，以 `--freeze --accept-low-alignment --reason "<本案具体理由>"` 保存带说明的版本。

## 单文稿评分

在设置好私有目录和案例索引后，用同一条命令分别评标准稿、基础稿或其他待核文稿。

```sh
npm run eval:score -- --case upd-synthetic-001 --docx /private/example/gold.docx --label gold
```

成绩单写入私有 `scores/debug/<case_id>/<label>/scorecard.json`。其中的 `changes_ref` 和 `core_verdicts_ref` 指向本次逐项结果。同目录的 `evidence.json` 保留各维度的分母、逐节对齐、未解析表述、全文扫描和门槛依据。重复使用标签时，成绩单原子指向一套完整明细。

评分已封存的运行可使用 `--run <id>`。提供 `--case <id>` 或 `--split holdout` 可选择相应运行分区。评分前核对每份成果的 SHA-256。私有 `ignore/<case_id>.jsonl` 中的勘误和逐项人工决定在每次评分时重放。

页数使用本案绑定稿件 SHA-256 的 LibreOffice 回执，缺少有效回执时调用本机 Writer 与 Poppler。Windows 可将 `BB_EVAL_RENDER_WSL` 设置为已安装这两个工具的 WSL 发行版。`npm run test:eval` 用虚构文稿实际另存并核对逐页像素与格式评分。

若私有临时目录无法由 WSL 的 Writer 读取，可将 `BB_EVAL_SYNTHETIC_TMP` 指向 WSL 可读的本地临时目录，供上述合成测试使用。真实案例的临时文件继续使用受控评测目录。
