# 历史 DOCX 直接更新

宿主已预计算财务映射的判断依据是 `scratch/financial-map.json`；无可确认建议时可能没有 `scratch/financial-plan.json`，不要因此重复运行映射。

先阅读 `input.json`。若工作台已有 `direct-material-index.jsonl` 和 `candidate-map.json`，先调用 `bb_batch_read.list_candidates` 按章节领取待核位置，用 `bb_batch_read.search_index` 一次搜索一组相关词并按 `next_offset` 查看来源材料的全部相关位置，再把同一事项需要的多个位置一次交给 `bb_batch_read.read_batch`；表格返回 `complete=false` 时按 `next_offset` 补读，不能把未返回的行当成已核对。每完成一组，用 `bb_batch_read.update_candidates` 批量记录候选项状态；上下文重置后先用 `bb_batch_read.candidate_status` 找到未完成项，再定向读取。状态只是执行记录，不证明事实、修改或最终质量。候选只是定位线索，不是已确认事实或修改许可；仍须对照本次原件、表头、单位、期间和口径，并覆盖清单以外的用户要求和章节。若该工具未提供，运行一次 `/opt/venv/bin/python direct_batch.py index` 建立索引，并用 `/opt/venv/bin/python direct_batch.py search --terms '["报告期","发行金额",...]'` 一次查询一组相关事项。索引检索是定位手段，不能以短摘录代替原件核对；扫描页、图片、脚注和提取失败的内容仍按原件检查。不要逐文件、逐词或逐单元格发起零散命令。知识是编制参考，不代表合规已获批准。将历史稿作为版式和章节基线，按本次材料更新募集说明书；不要臆造未提供的数字、批文、履职记录或法律结论。下方规则清单由宿主按市场和品种固定选择，用户的明确要求须逐项落实。

读取 `materials` 中 `editing_baseline` 的 `source_information.relation`。同企业原稿的历史事实仍须按目标期间核对；母公司或子公司原稿仅提供版式与可适用的章节结构，其发行人名称、财务数据、业务、风险、担保、批准和发行条款不得直接当作目标发行人的事实。逐章改为 `target.issuer_name` 对应主体并以目标材料为依据；证据不足时按下文批注与待填规则处理，不能保留旧主体的肯定性表述。`similar_business` 原稿不应进入本直接编辑路径。

知识用于判断本次需要更新的内容和披露口径，不因提供知识文件就逐段重核所有历史非财务描述。保留有明确历史时点且仍适用的原稿内容；旧期发行条款、机构、批准文件或增信安排不得直接写作本期事实。缺少本期材料的事项集中写入 `output/delivery.md` 的“待人工确认”小节；仅在正文必需的本期字段保留必要空位。除用户明确要求外，不新增逐处核查批注，也不要把“待核”“待确认”“前稿不代表本期有效”等内部核查话语成批写入正文、标题、风险因素或声明。已由材料证实的风险事实仍应正常披露，未证实的结论不得写成肯定事实。确需在正文披露的事实缺口按适用披露要求和用户明确要求逐项处理，不用笼统提示代替具体披露。

先把需要修改的位置、原文和新文集中写入 `scratch/edit-plan.json`，格式为 `{"version":"direct-batch-v1","operations":[{"location":"docx/p/12","old":"原文","new":"新文"}]}`；表格位置使用索引返回的 `docx/t/正文索引/物理行/物理列`，同一位置只写一项。有财务报表材料时，先检查宿主是否已生成 `scratch/financial-map.json`；若没有，运行一次 `/opt/venv/bin/python -B -m bondbuddy_file_authoring.financial_map --input input.json --format direct`。核对 period_plan 并抽查后，把已确认的 financial-plan.json 修改并入编辑计划（financial-plan-unconfirmed.json 逐表对照材料抽查后再并入）；needs_attention 及 pending 项仍按原件处理。对普通段落及单元格修改，运行一次 `/opt/venv/bin/python direct_batch.py apply` 批量生成 `output/tracked.docx`。涉及增删行列、嵌套表或其他结构修改时，可在 `scratch/build.py` 编写一次性集中编辑脚本；不要每一处修改都重新启动 Python。只写 `output/tracked.docx` 和 `output/delivery.md`；不要写清洁版，不调用固定编辑工具，不重复运行预检或反向回查。修订稿必须用 Word 修订标记表示相对于原稿的修改，所有本次新增修订的 `w:author` 必须逐字使用 `input.json` 中的 `revision_author`，不要自取作者名称。保留原稿版式、表格和页眉页脚。

完成编辑后只做一轮自查：重新打开修订稿，确认文件可读、修订确实存在、用户要求逐项落实，并在副本中拒绝本轮修订，核对正文、表格、页眉页脚能还原原稿；不得留下未标修订的修改。`output/delivery.md` 只写“## 一轮自查”和“## 待人工确认”两个小节，不写清洁版的文件大小、哈希或检查结论；清洁版尚未由宿主生成。不要为了匹配页数而添加空白或重复正文。宿主负责从修订稿生成清洁版并检查页数和财务勾稽。
