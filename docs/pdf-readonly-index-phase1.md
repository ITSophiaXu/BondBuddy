# PDF只读索引：第一批发布边界

本能力是显式运行的独立诊断任务，默认不启动。仅支持原生文本PDF可恢复的表格；扫描页记录ocr_required，缺表记录text_without_table。未确认口径保留空值，不将无标题主表猜为母公司，不把空白或破折号视为零。

## 不参与主链路

新增模块只依赖标准库与已有pdfplumber，不导入financial_occurrences、financial_safety、生成客户端、数据库或计费模块。没有修改现有worker入口、提示词、财务计划、补改、任务成功状态和交付代码。PDF索引格式为pdf-readonly-index-v1，purpose固定diagnostic_only，financial_writeback固定false；它不是financial-plan，不能作为纠错或业务验收依据。

## 启动

在固定候选镜像中加入python/bondbuddy_file_authoring/pdf_readonly_index.py。输入目录以只读挂载提供原始材料及manifest.json，输出使用独立目录。发布镜像按正式质量与授权流程构建，本功能没有发布或门禁豁免。

manifest示例：

```json
{"version":"pdf-readonly-index-v1","materials":[{"path":"materials/report.pdf","sha256":"<原始文件64位SHA256>"}]}
```

设定BB_PDF_INDEX_IMAGE、BB_PDF_INDEX_INPUT、BB_PDF_INDEX_OUTPUT后显式执行：

```sh
timeout 180s docker compose -f deploy/m1/pdf-readonly-index.compose.yml --profile pdf-diagnostic run --rm pdf-readonly-index
```

生产普通compose不引用该诊断服务。输出只包含原格观察、物理页码和单元格bbox/locator、原文件及manifest SHA；没有可信financial_fact或写回指令。每次输入使用新输出目录，重复输出拒绝覆盖。

解析出错只形成独立诊断失败，操作人员不能将诊断退出码映射成业务任务失败。运行必须使用独立资源限制、180秒外部超时与只读材料挂载，不占生成队列，不挂载数据库或供应商凭据，没有网络权限。主任务无需等待诊断；可在材料锁定后或交付完成后，以副本显式触发。删除/停用诊断容器不需要回滚或重启生成服务。

## 验收

检查真实PDF原格、主体/期间/单位、合并/母公司表头及未知标记；核对输入材料和已有成果SHA不变。Word/Excel三项目真实生成用于检查现有链路与冻结基线的差异，本身不能证明PDF能力。必须记录基底组件镜像、源码、实际叠加文件、任务和输入/提示词指纹，不将不同模型生成波动称为PDF回归。

第一批不覆盖已有检查器的旧期间写回、多期列示复核盲区、误删/重分类或财报索引未覆盖问题；这些保留在问题清单中。自动写回接入另做PR和验收。本PR不授权部署生产。
