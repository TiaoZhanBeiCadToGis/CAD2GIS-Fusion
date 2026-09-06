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

## 通信基建智能设计（2026-08-25 起）

- 需求与总体架构：`standards/通信基建智能设计需求与总体架构_20260825.md`
- 团队分工与协作：`standards/通信基建智能设计团队分工与协作方案_20260825.md`
- 四阶段执行方案：`superpowers/plans/2026-08-25-通信基建智能设计四阶段执行方案.md`
- 阶段一最小稳定技术契约：`standards/通信基建智能设计阶段一最小稳定技术契约_20260826.md`
- 阶段一任务板：`progress/智能设计阶段一任务板_20260826.md`
- 阶段一 TL 预检报告：`progress/智能设计阶段一TL预检报告_20260826.md`
- 阶段一 TL 集成复核：`progress/智能设计阶段一TL集成复核_20260828.md`
- 阶段一 TL 第二次集成复核：`progress/智能设计阶段一TL第二次集成复核_20260831.md`
- 阶段一 TL 第三次集成复核：`progress/智能设计阶段一TL第三次集成复核_20260831.md`
- 阶段一 TL 第四次集成复核：[2026-09-04 集成、验证与交接](./progress/智能设计阶段一TL第四次集成复核_20260904.md)
- 阶段一 TL 第五次集成复核：[2026-09-05—09-06 候选验收与离线演示](./progress/智能设计阶段一TL第五次集成复核_20260905.md)
- 本周用户可见成果：[2026-08-31—2026-09-04 概述](./progress/本周用户可见成果概述_20260904.md)
- QGIS 候选审核：[技术预览操作与限制](./competition/智能设计候选审核技术演示.md)
- 离线合成审核：[构建、搬移、自检与 QGIS 操作](./competition/智能设计演示操作手册.md) · [失败案例与边界](./competition/智能设计失败案例与边界说明.md)
- 阶段门禁记录模板：`progress/智能设计阶段门禁记录模板.md`

`archive/` 只用于历史追溯；其中数字和路径不能覆盖上述当前文档。
