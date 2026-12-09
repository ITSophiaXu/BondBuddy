# 募集更新评测

第一期通过基础稿、目标稿和同期材料建立应改清单与核心指标表。评分时用同一算法提取基础稿到成果的差异。金额和比率按财务材料核验，文字事实按可定位的独立证据核验，结构和格式按章节、表头、期间列与显示要求核验。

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

### 核心位置的定位明细

核心表格按章节、表题、同题表序次、科目、期间及合并或母公司口径定位，再比较该格数值。元、万元和亿元可写在表题、列名或行名里；行单位优先于列单位，列单位优先于表题。金额按显示单位和精度比较。日期写法如 `2026年6月30日`、`2026-06-30`、`2026年6月末`、`2026.6.30` 表示同一天，期间列仍须与冻结期间和口径相符。

`core.jsonl` 的 `equivalent_forms` 记录识别出的 `unit`、`date` 写法差异。`locate_failure` 给出失败的定位条件，`candidates` 中的 `relaxed` 指明表题、同题表序次或章节的差异。候选保留实际坐标及数值供复核。评分卡的 `core.locate_failures` 和 `evidence.json` 的 `core_locate_failures` 汇总各原因的条数。

## 应改清单

```sh
npm run eval:expect -- --case upd-synthetic-001
npm run eval:expect -- --case upd-synthetic-001 --freeze
```

草案按本案基础稿和目标稿生成，记录数字、文字、结构、格式四个维度。标准稿与原结构、原显示精度或相邻历史列要求冲突时，附带的私有偏离明细保留原始位置。草案与冻结版本均可在本地 `expect/<case_id>/` 查看。

`eval-expect-5` 将可机械核验的要求放在 `items`。两稿显示文字的差异放在 `text_changes`，每条带原文、Word 定位和角色语境。文字相同但位置或角色语境变化的记录放在 `text_locations`。同一案例可另冻新版本，旧版文件可继续回查。用 `eval-update-scorer-10` 读取旧冻结件时，评分器从该案例登记的原始目标稿校验 SHA-256 并重建文字证据。

目标稿新增或改动的期间若缺少可解析的定义，或目标金额为空白、写法无法解析，清单保留该项。偏离明细按项目 ID 记录两稿位置及观察到的原值，供复核参照缺口。

低于 90% 段落对齐率时，操作员可先核对应改清单及偏离明细。经确认后，以 `--freeze --accept-low-alignment --reason "<本案具体理由>"` 保存带说明的版本。

## 单文稿评分

在设置好私有目录和案例索引后，用同一条命令分别评标准稿、基础稿或其他待核文稿。

```sh
npm run eval:score -- --case upd-synthetic-001 --docx /private/example/gold.docx --label gold
```

成绩单写入私有 `scores/debug/<case_id>/<label>/scorecard.json`。其中的 `changes_ref` 和 `core_verdicts_ref` 指向本次逐项结果。与 `changes_ref` 在同一个版本目录的 `evidence.json` 保留各维度的分母、逐节对齐、未解析表述、全文扫描和门槛依据。重复使用标签时，成绩单原子指向一套完整明细。

评分已封存的运行可使用 `--run <id>`。提供 `--case <id>` 或 `--split holdout` 可选择相应运行分区。评分前核对每份成果的 SHA-256。私有 `ignore/<case_id>.jsonl` 中的勘误和逐项人工决定在每次评分时重放。

### 材料不全时的四步业务验收

1. **取基线。** 使用案例索引 `expected_changes` 指定的冻结清单。它由评测案例的旧稿与目标稿生成，记录应改和应保留的位置。
2. **生成募集书。** 生成端使用任务要求、旧稿和本轮已提供的材料。目标稿、冻结清单及复核单留在评分端。复评已交付的稿件时，从第 3 步开始。
3. **提取实际更新清单。** 运行下列任一评分命令。读取器对齐旧稿和产物的实际 Word 内容，提取增加、删除、替换和保留的位置。验收使用这份更新清单，作者随稿的更新摘要可以辅助定位。
4. **逐项验收。** 复核人检查本轮材料及可复算关系，将已核实的缺件字段记入下方复核单。同一次评分将实际清单与冻结基线、复核单逐项比较。普通项对照目标稿。缺件字段须保留旧稿内容和原时点，旧稿原无该项时产物也应无该项。每个适用位置都要正确（100%），多改或额外新增单列，待核事项单列。缺件项正确保留只计入缺件处理。

```sh
# 已封存运行。case 和 run 换成本批登记的 ID
npm run eval:score -- --case upd-synthetic-001 --run sealed-example-001
# 手上只有一份已生成的 Word，使用单稿入口
npm run eval:score -- --case upd-synthetic-001 --docx /private/example/candidate.docx --label candidate
```

**填写材料复核单。** 在评分机的 `$BB_EVAL_CASES_DIR/<case_id>.json` 读取 `expected_changes.sha256`，并从 `materials` 逐条复制全部 `role` 和 `sha256`，包含历史稿。在 `expected_changes.ref` 指向的私有文件里查找位置，取 `items[].id` 或文字块 `text_changes[].id`。同一物理位置登记一个编号即可。已有位置按旧稿定位，新增位置按目标稿定位。例如只登记金额格的数字项，同格的显示格式和文字块会跟随。登记整块文字时，块内的数字、格式和期间也会跟随。某个编号有单独登记时，使用该编号自己的结论。只有部分字段缺件时，在文字块上用唯一的 `prefix`、`suffix` 限定字段，块内其余披露继续按目标稿验收。跟随项在明细的 `review_inherited_from` 记录登记来源。以下是只有旧稿和一份报表的虚构示例，使用时替换占位符。

```json
{
  "version": "eval-material-review-v1",
  "case_id": "upd-synthetic-001",
  "expected_sha256": "<本案冻结应改清单 SHA-256>",
  "materials": [
    {"role": "historical", "sha256": "<旧稿 SHA-256>"},
    {"role": "financial", "sha256": "<报表 SHA-256>"}
  ],
  "reviewer": "评测复核人",
  "items": [
    {"item_id": "<董事长所在文字块 ID>", "status": "missing", "reason": "已核报表，本轮未提供证明任命的材料", "selector": {"prefix": "董事长为", "suffix": "，"}},
    {"item_id": "<口径待核的金额项 ID>", "status": "unresolved", "reason": "待核该项应采用合并还是母公司口径"}
  ]
}
```

保存到 `private://source-evidence/<case_id>/material-review.json`，留出集使用 `private://holdout/source-evidence/<case_id>/material-review.json`。将 `private://` 换为 `$BB_EVAL_HOME/` 即为本机路径。未提供复核单或未登记例外的字段默认对照基线目标。材料尚待澄清时使用 `unresolved`，经核实确实缺少所需材料才使用 `missing`。

| 虚构事项 | 旧稿 → 目标 | 产物 | 业务判定 |
| --- | --- | --- | --- |
| 报表可核的存货余额 | 80 → 90 万元 | 表中 90 万元 | 改对 |
| 正文再次引用同一余额 | 80 → 90 万元 | 正文仍写 80 万元 | 该位置漏改 |
| 同口径存货增幅可复算 | 应写 12.5% | 写为 15% | 错改 |
| 董事长缺少任命文件 | 截至旧日期为甲 → 新任为乙 | 保留旧日期和甲 | 缺件保留正确 |
| 旧稿无本期评级，已核缺评级报告 | 无 → 新增评级 | 自行新增评级 | 缺件位置不合格 |

命令返回的 `scorecard_ref` 指向本次成绩单。命令的 `verdict` 是原评分器的整体结论，`material_verdict` 取自成绩单的 `material_acceptance.verdict`。在 `material_acceptance` 中，`baseline` 统计应与目标一致的位置，`missing` 统计缺件处理，`required_changes` 单列基线中确实应改的位置。各组均列出正确项数 `correct` 和总数 `total`。用 `extra_count` 查额外修改数，`pending_count` 查待核数，`review_sha256` 核对使用的复核单。出现已确认错误判 `fail`，仅剩待核事项判 `pending_human`，参考稿不可用或无验收项时判 `not_run`。要查具体错处，按该卡 `changes_ref` 进入其不可变版本目录，打开同目录 `evidence.json` 的 `material_acceptance_items`。

### 阅读和核实文字差异

打开成绩单的 `text_audit_ref`。该文件每行对应一个 Word 段落或表格单元格。用 `old`、`reference`、`new` 对照基础稿、目标稿、成果，用三侧的 `*_locator` 回查原稿。`reference_edits` 和 `edits` 分别给出两组逐字差异，偏移按原始显示字符串的 Unicode 码点计算。审计范围包括短字段和表头。图片或扫描件里的字没有 Word 文本坐标。相同文字换到不同职务时，`role_context_changes` 会列出识别到的角色变化。

Word 原生公式按结构线性表示，例如分式 `A/B` 和上标 `A^B`。隐藏文字沿用 Word 可见视图过滤。旧尺中无法从可见原件复现的金额或公式列在 `evidence.json` 的 `legacy_display_review`，旧版句子级人工决定可在 `legacy_sentence_decisions` 回查。

同一段落或单元格中，任职日期进入文字复核，报告期与财务金额单独配对。旧尺按出现顺序错配这两类日期时，评分器用已校验哈希的两份原稿重建受影响的期间要求。`legacy_period_replay` 记录原条目、重建条目和需要重核的旧决定。

| 文字状态 | 评分方式 |
| --- | --- |
| `audit_only` | 保留措辞、纯显示差异及已核等义写法，内容分母增加 0。这个状态也包含规则未识别出具体事实要求的自由文本。 |
| `pending_review` | 姓名、机构名、角色、任期、评级、结论方向、财务口径或公式表达发生可疑变化，或存在待核的来源与表达。未决事实进复核队列。 |
| `verified` / `incorrect` | 有效决定绑定独立来源、案例、报告日期、角色语境和具体字段后，对该要求计一次保留正确、改对、漏改或改错。 |

`text_review` 按文字块计数，`changes_ref` 中的 `disclosure_fact` 按已判定的事实要求计数。同一块可以有两个独立事实。核实其中一个后，另一个仍可能待核。没有可计分的文字要求时，文字维度的相应比率为 `null`。硬门槛 `disclosure_facts` 在有已证实错误时为 `fail`，有待核块时为 `pending_human`。普通润色保存逐字证据。表中 `1.5` 与 `1.50` 由显示精度检查处理，金额落到错期列仍按该期间的财务要求核对。

**登记一项人工核验**。在本案材料中找到任免决议、评级报告等独立原件，记录页码、条款或表格位置。已登记的财务材料可直接使用 SHA-256。补充原件放入本案私有 `source-evidence/<case_id>/disclosure-sources/<原件SHA-256>`，文件保留其原始字节。评分时重新核对文件内容。

在私有 `ignore/<case_id>.jsonl` 追加一行，然后用同一条 `eval:score` 命令重评。以下为虚构示意，哈希占位符须从**本案**清单、审计行和独立原件填入。JSONL 的每条记录实际占一行。

```json
{
  "version": "ignore-v1", "case_id": "upd-synthetic-001", "decision": "fact_requirement",
  "item_id": "D-issuer-representative", "output_form_sha256": null,
  "reviewer": "复核人", "reviewed_at": "2026-07-01T10:00:00+08:00", "compare_id": null, "note": "已核任职文件第一条",
  "fact": {
    "block_id": "<审计行 id>", "ruler_sha256": "<冻结应改清单文件 SHA-256>",
    "context_sha256": "<适用角色语境 SHA-256>", "source_sha256": "<任免决议原件 SHA-256>",
    "source_locator": "第 2 页第一条", "report_date": "2026-06-30", "role": "发行人法定代表人",
    "selector": {"prefix": "法定代表人为", "suffix": "。"},
    "reviewed_reasons": ["person_name"], "accepted_forms": ["张青"], "rejected_forms": ["张清"]
  }
}
```

完整姓名单元格可以省略 `selector`。段落中有多个人名或陈述时，用原文中唯一的一组前后文选中这一个字段。如原件也能证明整项缺失应判错，在 `rejected_forms` 中写入 `null`。未列过的新写法、找不到唯一位置或材料哈希失配时继续待核。两个相同字段的有效决定会触发冲突校验。对已确认等义的措辞，使用 `assessment: "equivalent"` 并将两种表述都登记到 `accepted_forms`，该项保留核验记录且内容分母增加 0。撤销时按相同案例和 `item_id` 追加 `decision: "revoked"`、`output_form_sha256: null` 以及复核人、时间和说明。

页数使用本案绑定稿件 SHA-256 的 LibreOffice 回执，缺少有效回执时调用本机 Writer 与 Poppler。Windows 可将 `BB_EVAL_RENDER_WSL` 设置为已安装这两个工具的 WSL 发行版。`npm run test:eval` 用虚构文稿实际另存并核对逐页像素与格式评分。

若私有临时目录无法由 WSL 的 Writer 读取，可将 `BB_EVAL_SYNTHETIC_TMP` 指向 WSL 可读的本地临时目录，供上述合成测试使用。真实案例的临时文件继续使用受控评测目录。

## 评分代码追溯与逐项对比

新成绩单和新冻结清单记录 `scorer_version`、`code_fingerprint`、`git_commit`、`worktree_clean`，清单同时保留 `extractor_version`。旧文件仍可读取。
指纹按仓库相对路径排序。对每个源文件先将文本 CRLF 转为 LF 后取 SHA-256，再将每行的 SHA-256、两个空格、相对路径和 LF 拼接，取整体 SHA-256。
在仓库根执行 `python -B -m scripts.eval.lib.code_provenance` 可打印当前身份并校验 `scripts/eval/scorer-versions.json`。发布版本必须对应登记指纹，开发版本 `-dev` 可暂未登记。

将两份成绩单各自连同卡旁的不可变代次目录保存在本机。从仓库根执行：

```sh
python scripts/eval/compare_scorecards.py BEFORE/scorecard.json AFTER/scorecard.json
```

工具先核对两卡各自代次内四个明细文件的组合指纹，再从已核验的 `evidence.json` 按条目编号对齐材料验收项。一个编号含多个复核字段时，分别按其选择器和未指定选择器的剩余部分对齐。矩阵统计全部条目的前后结果和原因，包括新增、删除；清单仅列状态或原因发生变化的项。默认 JSON 输出的定位限于 Word 部件、物理坐标和字符偏移。标准部件沿用原名。其他合法包部件（包括无扩展名的部件）在 `part` 中以 `sha256:` 加部件名的 SHA-256 标识，同一部件跨卡保持一致。

`--out OUTPUT.json` 将结果保存到新的本机文件。需要私下查阅原文时，同时传入 `--with-text --out PRIVATE.json`，工具从对应代次的 `changes.jsonl` 和 `text-audit.jsonl` 读取同编号的原始见证，并按原稿、目标稿、成果各自的唯一物理地址回查文字和字符区间。空数组表示该条目没有可回查的文字见证。带原文的文件只在本机私有目录留存。

## 材料依据台账

用 `npm run eval:evidence -- --case <case_id>` 核对已冻结清单里的数值变化和期间项。命令读取 `BB_EVAL_HOME` 和 `BB_EVAL_CASES_DIR`，校验登记材料、原稿、目标稿和冻结件的 SHA-256。完整的私有依据视图保存在 `evidence/<case_id>.jsonl`。同一目录下的 `<case_id>/manifest.json` 记录输入、输出与工具摘要。重复运行校验既有结果，不覆盖不同结果。

逐行复核草稿可以用 `--rows <json>` 指定。文件含 `draft`、`numeric`、`text` 三个来源，每个来源记录 `path`、`sha256` 以及可选 ZIP 成员 `member`。程序从原包核对冻结件、案例和每个编号及 selector 的原始顺序。每行保留 `item_id`、可选的 `selector` 和 `evidence_kind`。数字行可以带目标稿的物理定位、读值和显示精度。文字行带新旧片段、相应定位和分组。文字命中保留为候选，待复核人确认。人工固定位置使用 `--fixed-ledger <json>` 或登记于 `source-evidence/<case_id>/fixed-positions.json`，其全部记录可在输出包复核。

对一份成稿使用 `--docx <output.docx> --changes <changes.jsonl>` 并用 `--destination <label>` 保存独立结果。程序按成稿位置和实际值写入 B 类依据。摘要、人工确认清单和 20 行分层抽检分别在 `summary.json`、`review.jsonl` 和 `spot-check.md` 中。抽检表供复核人签认。

数字项的 `A5-身份` 记录缺失的身份字段，`A1-候选` 记录同行同值且科目部分匹配的材料位置。两类均建议 `unresolved`。修订台账时，使用 `--previous-ledger <原台账.jsonl> --destination <新标签>`。程序核对原台账、抽检表、封签与逐行分母，保留原抽检表，再从本版的 `A5-身份` 和 `A5` 中按类别与结论追加最多 20 个未抽过的行次。

可选的 `source-evidence/<case_id>/evidence-formulas.json` 以 `case_id`、`expected_sha256` 绑定案例。每个 `rules` 条目指定科目、`op`（sum、difference、share 或 growth）、输入科目及公式定义的材料 SHA-256 和位置。成稿汇总分别标记是否评过、B1–B5 的实际计数以及证据不足仍待人工的数量。
