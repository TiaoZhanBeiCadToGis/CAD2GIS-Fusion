# 抽检闭环第一轮复盘

> 日期：2026-07-26 | 数据：摩洛哥 AGA | 状态：已完成，但对规则完善无增益
>
> **后续更新(2026-07-27,#59 第二轮完成)**: 第二轮 99 条标注完成,7 条 BOM Polygon 确认误判为箱体,已回写 `layer_mapping.csv`(BOM,Polygon→4103011)。见 CHANGELOG #59。

## 结果

| 指标 | 值 |
|---|---|
| 样本量 | 129 条（auto 84 + review 45） |
| 总体正确率 | 129/129 = 100.0%（CI 97.1%–100.0%） |
| auto 正确率 | 84/84 = 100.0% |
| review 正确率 | 45/45 = 100.0% |
| 错误行 | 0 |
| 生成规则 | 0（layer 0 / text 0 / geometry 0） |

分层正确率：光缆 24/24、技术点 3/3、未分类点 2/2、未分类线 36/36、机房 32/32、站点 2/2、管道 5/5、箱体 25/25——全部 100%。

## 为什么对规则完善没帮助

**根本原因：标注人全部标了 IS_CORRECT=1，且未填 CORRECT_TYPE。**

`close_inspection_loop.py` 的工作流：

```
读 CSV → 找 IS_CORRECT=0 的行 → 用 CORRECT_TYPE/CORRECT_CODE 生成修正规则 → 回写 config/
```

- **0 条错误行 = 0 条规则可生成。** 系统行为正确，不是 bug。
- **没有 CORRECT_TYPE = 无法生成规则。** 即使判了错，不知道"正确答案是什么"也生成不了修正规则。

## 标注标准需要对齐

review 批次的 45 条全部判对这件事很可疑。已知摩洛哥 AGA 的问题（来自 HANDOFF）：

- 43 个"0"层没有图层名 → 走 geometry_pattern 兜底 → 输出粗分类（如"未分类线"）
- 几何兜底只能分点/线/面，分不出光缆/管道/技术点等细分类型
- "未分类线"在形式上"对"（确实是条线），但在语义上是错的（应该细分为光缆/管道等）

**标注时 IS_CORRECT 的判定标准应该是"细类型是否正确"，不是"几何大类对不对"。**

## 下一轮标注改进

### 标注人的分工和重点

| 批次 | 数量 | 策略 |
|---|---|---|
| auto（review_required=False） | 大部分 | 快速过，抽查即可。语义命中大概率正确 |
| **review（review_required=True）** | 少数 | **逐条仔细看**。几何兜底/未命中/冲突，需要人工判断正确类型 |

### 必填列

| 列 | 什么时候填 | 示例 |
|---|---|---|
| `IS_CORRECT` | 始终 | `1` 或 `0` |
| `CORRECT_TYPE` | **IS_CORRECT=0 时必须填** | 光缆 / 技术点 / 箱体 |
| `CORRECT_CODE` | 有把握时填（7 位 YSDM 编码） | 4203011 |
| `NOTE` | 不确定或有歧义时说明 | "可能是管道而非光缆" |

### IS_CORRECT 判定标准

- **1（正确）**：输出的细类型（feature_type）与 CAD 图面实际含义一致
- **0（错误）**：输出的细类型不对，需要在 CORRECT_TYPE 中给出正确类型
- 不确定填什么 → 在 NOTE 中说明，不要在 IS_CORRECT=1 和留空之间摇摆

### 为什么填 CORRECT_TYPE 是关键

```
IS_CORRECT=0 + CORRECT_TYPE="技术点" → 系统生成规则：该图层+几何 → 技术点(4104011)
IS_CORRECT=0 + CORRECT_TYPE 留空     → 系统跳过：不知道正确答案，无法生成规则
```

**只判错不给正确答案 = 对规则完善零贡献。** 规则回写引擎依赖 CORRECT_TYPE 来生成 layer/text/geometry 规则。

## 后续建议

1. 重新抽样，review 批次占不少于 30%
2. 标注人重点看 review 行，逐条填 CORRECT_TYPE
3. auto 行可以快速过（粗略抽查）
4. 跑 `close_inspection_loop.py accuracy` 验证真实正确率
5. 跑 `close_inspection_loop.py curve` 看 before→after 提升
6. 确认提升有效后 `--write` 持久化到 config/