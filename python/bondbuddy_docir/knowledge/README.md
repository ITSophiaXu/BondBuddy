# 产品知识（knowledge/）

维护人：知识维护人（合规 / 业务专家）。只放 **Agent 运行时需要** 的知识；缺少的内容记录在 [GAPS.md](GAPS.md)。

## 目录

```
knowledge/
  common/metrics.md          所有组合通用的财务指标公式与待确认问题 Q1–Q8
  <市场>-<品种>/              11 个组合，如 sse-private、nafmii-ppn
    profile.yaml             给宿主：组合信息、知识成熟度（status）、报告期规则（report_period）、缺项（missing）
    outline.yaml             给宿主：标准章节结构，用于把原稿章节对应到撰写要点
    guide.md                 给 Agent：撰写要点（通用 + 按章节），每条带出处编号
    metrics.md               给 Agent：本品种对指标公式的补充或覆盖
```

目前只有 `sse-private` 完整（status: partial，规则未经业务签认），其余 10 个组合只有 `profile.yaml`（status: placeholder）。

## 运行时如何使用

| 文件 | 使用者 | 方式 |
|---|---|---|
| `profile.yaml` | 宿主 | 报告期推导（同企业同品种时以原稿为准，否则用 `report_period.default_periods`）、财务报表有效期检查、占位提示 |
| `outline.yaml` | 宿主 | 按“第X节”把原稿章节对应到标准章节，从 `guide.md` 中切出该章要点 |
| `guide.md` | 每章 Agent | 工作区中的 `GUIDE.md` = 通用要点 + 本章要点 |
| `common/metrics.md`、`<组合>/metrics.md` | 每章 Agent | 与 `config/metrics.md`、`projects/<项目>/metrics.md` 按顺序合并为工作区中的 `METRICS.md`，后面的层优先 |

报告期不是知识文件：具体期间每次运行时推导，写入 `task.json` 的 `update_context`；推导规则在 `profile.yaml` 的 `report_period`。

## 维护约定

- 不写具体年份和发行人；发行人特有的口径写在 `projects/<项目>/metrics.md`。
- `profile.yaml` 的 `status`：`partial`（已整理、未签认）/ `verified`（业务已签认）/ `placeholder`（未整理）；补齐一个组合时同时更新 `missing`。
- 出处编号（如 `ex017-p00209`）对应原件条文；原件暂未纳入本仓库。
