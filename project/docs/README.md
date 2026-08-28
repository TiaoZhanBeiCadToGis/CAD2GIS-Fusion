# CAD2GIS-Fusion 文档索引

本目录只把少数文件作为现行口径。`archive/`、带 `legacy` 的文件和旧日期报告仅用于追溯，不能覆盖现行规则或数量。

## 现行入口

| 主题 | 权威文档 |
|---|---|
| 项目概览、当前数量、关键规则 | [仓库 README](../../README.md) |
| 当前工作交接与验证结果 | [progress/HANDOFF.md](./progress/HANDOFF.md) |
| 当前问题与验收缺口 | [progress/ISSUES.md](./progress/ISSUES.md) |
| 构建、测试、QGIS 验收 | [progress/RUNBOOK.md](./progress/RUNBOOK.md) |
| 更新到远端开发分支 | [progress/GIT_SYNC_GUIDE.md](./progress/GIT_SYNC_GUIDE.md) |
| GIS 证据、八层映射与地区入口 | [gis/README.md](./gis/README.md) |
| 团队语义方法论 | [仓库 Skill](../../skills/cad2gis-semantic-enrichment/SKILL.md) |
| 变更历史 | [progress/CHANGELOG.md](./progress/CHANGELOG.md) |

## GIS 专题

- [印尼 Gorontalo](./gis/indonesia/README.md)
- [摩洛哥 AGA-ALB-TR2](./gis/morocco/README.md)
- [人工标注与冻结](./gis/annotation/README.md)
- [区域划分证据](./gis/annotation/region_partition/README.md)
- [参考资料目录](./references/README.md)

## 文件生命周期

- `docs/gis/**/source/`：只读源证据；新增版本，不覆盖原件，并更新 `SOURCE_MANIFEST.md`。
- `data/output/final/`：正式 QGIS 交付。
- `data/output/inspection/`：人工抽检与待签字材料。
- `data/output/staging/`、`data/output/validation/`：可再生本地工作区，不入库。
- `docs/progress/archive/`：历史计划、旧基线和过期操作记录。
