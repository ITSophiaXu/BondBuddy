# 募集更新评测

第一期通过两份成对文稿建立应改清单，并从同期财务材料建立核心指标表。旧稿与目标稿的差异描述应改内容，评分时用同一算法提取旧稿与任意成果的差异，再按数字、文字、结构、格式四个维度逐项核对。金额和比率按原始财务来源核验。

工程环境为 Node 22、Python 3.11。运行 `npm ci` 和 `python -m pip install -r python/requirements-dev.txt` 后用 `npm run test:eval` 执行合成测试、schema 校验及数据护栏。在 Windows 上可用 `BB_EVAL_PYTHON` 指定 Python 解释器的绝对路径。合成 DOCX/XLSX 由 `python scripts/eval/fixtures/synthetic/make_fixture.py --out <临时目录>` 动态生成。

`schemas/` 定义案例、应改清单、核心表、指标集、运行、成绩、性能基线、质量基线、上线记录、例外、勘误和价格表的数据格式。`lib/` 提供受限私有路径、哈希封存、运行计划和 schema 校验。`node scripts/eval/check-no-private-data.mjs` 校验评测目录；在评测机设置 `BB_EVAL_HOME` 后还会核对私有清单中的原件哈希。

私有评测目录须位于本机受限、加密、非云同步存储。`materials/` 按原件哈希寻址，`cases/` 隔离各案的标准稿，`expect/`、`core/`、`scores/`、`reports/` 存放私有结果。原件角色按案例登记。独立案例可以引用相同的原件。仓库中的案例索引只存匿名标识、哈希、标签和私有引用。仓库测试只使用虚构材料。

后续本地环境使用 Copilot，线上环境使用 DeepSeek；通道差异对回归判断的影响属于待实测的假设。质量回归逐项与同环境冻结成绩比较，性能基线与质量基线分别建立和审批。本期仅进行离线文稿比较。
