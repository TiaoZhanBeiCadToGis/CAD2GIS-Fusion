# docs/ 文档地图

> 整个文档区的入口。先看这个，知道去哪找什么。
> 组织原则：**每个事实只有一个权威来源**——数字看 progress/，问题看 progress/，方案看 plans/，历史看 archive/。

---

## 0. 三条阅读路径

### 我是新队友（30 分钟上手）
1. `赛题定位与指标.md` — 我们主攻什么、每个赛题指标现状（5 min）
2. `协作开发指南.md` — 怎么改代码、怎么用 AI、怎么更新文档（10 min）
3. `progress/HANDOFF.md` — 当前数字和状态（5 min）
4. `architecture/项目全景导览.md` — 全貌速览（10 min）
5. 配环境：`环境配置文档.md` + `$PY -m pytest tests/ -q`

### 我是 AI 助手（开工前必读）
1. `../CLAUDE.md` — 开发速查（环境/架构/约束，自动加载）
2. `赛题定位与指标.md` — 边界规则，什么该做什么不该做
3. `progress/HANDOFF.md` + `progress/ISSUES.md` — 当前状态和卡点
4. `协作开发指南.md` — 协作规则（改完代码怎么验证、怎么更新文档）

### 我要找具体信息
| 找什么 | 去哪 |
|--------|------|
| 当前自动率/测试数/正确率 | `progress/HANDOFF.md` |
| 卡点/待办/方案 | `progress/ISSUES.md` |
| 改了什么（历史） | `progress/CHANGELOG.md` |
| 架构/数据流 | `architecture/` |
| 某个待执行方案 | `plans/` |
| 抽检怎么标 | `../gis/annotation/README.md`（现行）；`inspection/` 仅作历史回溯 |
| 赛方成品/字段解读 | `references/` |
| 过时的旧文档 | `archive/`（不要当开发依据）|

---

## 1. 根目录（入口 + 规则）

| 文件 | 角色 | 何时看 |
|------|------|--------|
| `README.md` | 本文件，文档地图 | 迷路时 |
| `赛题定位与指标.md` | **最高优先**，赛题1-3 定位与指标对照 | 开工前、答辩前 |
| `协作开发指南.md` | 协作规则 + AI 用法 + 文档更新规则 | 第一次加入、改代码前 |
| `环境配置文档.md` | venv/ODA/依赖配置 | 配环境时 |

---

## 2. progress/ — 活的状态（权威来源，只改不删）

| 文件 | 内容 | 更新规则 |
|------|------|----------|
| `HANDOFF.md` | 当前数字（测试数/自动率/正确率/健康分）+ 最近进展 + 下一步 | 数字只在这改 |
| `ISSUES.md` | 所有卡点/待办/方案/优先级 | 发现问题加到这里 |
| `CHANGELOG.md` | 逐项变更历史（#1-#62）| 只往后追加，不修旧条目 |

---

## 3. architecture/ — 架构参考

| 文件 | 内容 |
|------|------|
| `项目全景导览.md` | 全貌速览（组会/答辩/快速上手），数字以 HANDOFF 为准 |
| `architecture.md` | 6 层流水线架构详解 |
| `pipeline-dataflow.md` | 数据流：CADPrimitive → SemanticResult → GISFeature |
| `development-standards.md` | 26 条 [STD-XX] 开发标准 |

---

## 4. plans/ — 待执行方案（设计文档，未实现或部分实现）

| 文件 | 内容 | 状态 |
|------|------|------|
| `auto_rate_improvement_plan.md` | 自动率提升四路径（A几何推断/B空间投票/C拓扑传导/D LLM） | 等数据后动手 |
| `通用引擎重构方案.md` | design_checker 拆为通用框架 + FTTH Profile | 待决策 |
| `印尼图纸处理策略.md` | 印尼泛名层处理 + 答辩叙事 | 待执行 |

---

## 5. inspection/ — 抽检历史归档

现行标注和冻结规范见 `../gis/annotation/`，AGA 批次分析见 `../gis/morocco/`。本节文件仅记录历史批次。

| 文件 | 内容 |
|------|------|
| `抽检标注指南.md` | 标注流程/口径/轮次规划（v3） |
| `抽检人工标注判断规则.md` | 逐类判断规则 |
| `inspection_sample_aga.csv字段质量分析.md` | 样本字段质量分析 |
| `inspection_sample_aga_IS_CORRECT_2原因分析.md` | 46 条不确定样本根因 |

---

## 6. references/ — 只读参考（不修改，不作为开发依据）

| 文件 | 内容 |
|------|------|
| `reference_output_analysis.md` | 赛方 4 份成品 GIS 解读（评估基准来源） |
| `xlsx-analysis.md` | 赛方字段说明 xlsx 分析 |
| `plans/layer_mapping_guess_aga_legacy.md` | 2026-07-22 摩洛哥 AGA 图层映射猜测；FDT→BOITE 等结论已被现行规则取代 |
| `schema_distribution_compare.md` | 输出与成品 schema 分布对照 |
| `code_extraction_analysis.md` | CODE 提取分析 |
| `algorithm-extraction.md` | 算法提取参考 |

---

## 7. archive/ — 过时归档（⚠️ 不要当开发依据）

均为早期计划或历史记录，与当前实现可能有出入。每个文件开头有"已归档"头注说明原因。

| 文件 | 过时原因 |
|------|----------|
| `分工安排文档.md` | feature_registry.json 那套，已被 layer_mapping.csv 替代 |
| `FTTH技术方案_v2.md` | 写"四层流水线"，实际是六层 |
| `development-roadmap.md` | v2 路线图，部分过时 |
| `fusion_analysis.md` | 融合分析，截至 #47 |
| `fusion_stage1_compare.md` | 阶段1对比，截至 #47 |
| `技术路线_方案 .md` | 早期草稿 |
| `7月24-31日工作总结.md` | 阶段性总结 |

---

## 8. 文档更新规则（防乱）

1. **改数字** → 只改 `progress/HANDOFF.md`
2. **报问题** → 写到 `progress/ISSUES.md`
3. **记改动** → 追加到 `progress/CHANGELOG.md`，不修旧条目
4. **新方案** → 放 `plans/`
5. **过时文档** → 移 `archive/` 并加头注，不删（git 有历史但归档更醒目）
6. **不动** → `references/`（只读）、`archive/`（已归档）

详见 `协作开发指南.md`。

---

*项目根目录还有 `../CLAUDE.md`（AI 开发速查，自动加载）和 `../README.md`（使用者总览）。*
