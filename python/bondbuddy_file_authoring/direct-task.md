# 历史 DOCX 直接更新

使用 input.json 的目标发行人、上市场所、发行方式、原稿关系、原报告期和本次报告期，以及本项目的知识和上传材料编制全篇。原稿默认保留。发行、批复、签署等事件日期应保留历史含义。财务金额、构成、风险敞口和报告期末余额使用本期材料核对。缺本期依据的历史内容保留原文，在 output/delivery.md 逐项写明原稿位置、缺少哪份材料和应由谁核实。母公司或子公司的材料须区分主体与口径。保留原稿版式、条款、表格、图片和页眉页脚。

先读 input.json。若有 scratch/ordered.json，按工作清单处理。其他直接更新任务先运行 /opt/venv/bin/python direct_batch.py index，再用 search --terms 一次查询一组事项。检索命中后读取原件或完整相关表格。附注表中明确给出的债务、担保、受限资产、收益和补贴事项应与正文、明细、合计、占比及其解释一并核对。金额与单位、主体、口径和期间须一致，政府补助按项目适用口径说明。对图片只核验相关区域。出现 BB_AUTHORING_IMAGE_SKIPPED 即保留原图，将未核验事项逐项列入待人工确认。

普通修改用工作台相对路径 scratch/edit-plan.json，保存 direct-batch-v1 格式的 operations，每项写 location、old、new。段落位置为 docx/p/原稿正文索引，表内为 docx/t/原稿正文索引/物理行/物理列。用 /opt/venv/bin/python direct_batch.py apply 批量写入。以修订模式写出 output/tracked.docx，作者逐字使用 input.json 的 revision_author。结构改动须有本期材料或明确的替换位置。Word 拒绝本轮全部修订应还原原稿；清洁稿由宿主生成。不要用重复内容填充页数。

在 output/delivery.md 写“## 一轮自查”和“## 待人工确认”，包含用户明确要求的落实位置、各项待核原因及材料位置。正文按可披露的事实写，核验过程放在交付说明。
