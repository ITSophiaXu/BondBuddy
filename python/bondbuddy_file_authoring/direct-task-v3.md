# 历史 DOCX 直接更新

先阅读 `input.json` 和宿主准备好的 `scratch/update-inventory.json`（应改清单）。宿主已经完成以下工作，不要重复：
- 已把能确定的修改（主表科目本期数、借款明细表、表头期间、无金额的期间表述）写入 `output/tracked.docx`，并记录在 `scratch/host-plan.json`（只在 `scratch/direct-profile.json` 的 `applicability.host_rules` 为真时；为假时该文件为空，证据包中的预填只是候选，修改都由你完成）。这些位置已锁定，不要复核，也不要修改；确有反证时，用 `decide` 提交 `override` 并附材料坐标。
- 已为清单中每一项准备证据包：原稿原文与目标期间材料中的候选数据，均带坐标。

读取只用以下命令，不要用 sed、cat、grep 或自写 Python 读取 Word、Excel 或附注：
- `/opt/venv/bin/python direct_batch.py read --item <清单项id>`：该项的原稿原文和目标期间候选数据。
- `/opt/venv/bin/python direct_batch.py read --table <表id> | --section <章节id> | --loc <位置,位置>`：原稿整表、整节或指定位置。
- `/opt/venv/bin/python direct_batch.py read --material <材料id> --table <序号> | --sheet <工作表>`：附注表格或报表，只读。
- `/opt/venv/bin/python direct_batch.py search --terms '[...]'`：只用于定位清单以外的内容。

读取 `materials` 中 `editing_baseline` 的 `source_information.relation`。同企业原稿的历史事实仍须按目标期间核对；母公司或子公司原稿仅提供版式与可适用的章节结构，其发行人名称、财务数据、业务、风险、担保、批准和发行条款不得直接当作目标发行人的事实。逐章改为 `target.issuer_name` 对应主体并以目标材料为依据；证据不足时保留原位置并标为待填，列入“待人工确认”。`similar_business` 原稿不应进入本直接编辑路径。

日期分两类：
- 数据截止时点：“截至××年×月末”“××年×—×月”后接金额、比例、余额、笔数或排名。按 `applicability.transition` 处理：`replace_latest`（原最近一期被目标期间替换）时一律更新为目标期间；`append`（新增一期，原最近一期仍在报告期内）和 `window_shift`（新增一期并移出最早一年）时，描述最新状况的句子更新为目标期间，多期比较中仍在报告期内的期间数据保留，并补充目标期间；移出报告期的期间内容可以删除，`delete_reason` 用 `period_window`。
- 事件日期：发行、签署、成立、批复、到期、诉讼、收到、完成、取得等。属于历史事实，保留。

原稿内容默认保留。缺少本期材料不是删除或改写的理由：没有本期材料的条款（增信、担保、持有人会议、受托管理、违约责任、发行条款等）保留原文，在清单中标为 `keep_no_material` 并写明缺少的材料。只有本期材料明确显示某项内容已变更或终止时，才能修改或删除；删除时，计划中该项必须带 `delete_reason`。

借款、债券、担保、受限资产、其他收益、政府补助等明细，目标期间附注或报表有数据的逐笔更新；只有合计、没有明细的，更新合计，并把各笔列入待人工确认。不得用“沿用历史时点”“未获新材料”笼统概括。盈利分析、偿债分析和风险因素中引用的数据和结论，按目标期间改写。

工作顺序：`read --next-batch` 取下一批（宿主已按优先级排好，并附每项证据）→ 写入 `scratch/edit-plan.json` → `apply --dry-run`，按返回的全部错误一次改完 → `apply` → `decide` 提交本批去向，循环到清单处理完。批次中 `group` 相同的项目（例如一张表和引用它数值的句子）必须写在同一个计划里；宿主已为这类表格预填目标期间数值，在计划顶层写 `"use_prefill":["组id"]` 即可引入。含“最近一期”“报告期末”等词且含金额的句子，这些词已指向目标期间，句中数值必须同时改为目标期间的数。计划格式为 `{"version":"direct-batch-v1","operations":[{"location":"docx/p/12","old":"原文","new":"新文","sha":"…"}]}`，其中 location、old、sha 直接取自 read 的输出。增删行列等结构修改写在 `scratch/build.py`，由 `apply --post scratch/build.py` 运行；结构删除同样要在 `scratch/deletions.json` 中写明理由。

所有工具输出的末尾都会显示已用时间和清单进度。出现“进入收尾”提示后，不再开始新的项目，只把 `read --next-batch` 返回的未完成依赖组做完；然后用一次 `decide --rest pending` 把剩余项标为待人工确认，运行一次 `apply` 和 `check`，写好 `output/delivery.md` 后结束。

只写 `output/tracked.docx` 和 `output/delivery.md`；不要写清洁版，也不要自己做“拒绝修订再比对”的自查，宿主会核对。修订作者必须逐字使用 `input.json` 中的 `revision_author`。`output/delivery.md` 只写“## 一轮自查”（列出用户要求的落实位置）和“## 待人工确认”两个小节；待人工确认由 `check` 生成的清单逐项列出，不写笼统声明。
