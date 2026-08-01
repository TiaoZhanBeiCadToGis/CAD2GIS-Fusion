# 自动率提升·双轨抽检方案

> 日期：2026-07-31 | 状态：方案 | 关联：[auto_rate_improvement_plan_v2.md](./auto_rate_improvement_plan_v2.md)
> 前提：摩洛哥 AGA 有效自动率 91.53%（486/531），review 45 条；印尼 58.58%（4060/6904），review 2844 条

---

## 1. 问题

V2 方案的四条路径（A 几何推断 / B 空间近邻 / C 拓扑推断 / D LLM 兜底）发现了候选规则，但**缺真值无法晋级为自动规则**。自动率的真实提升链路是：

```
A/B 发现候选 → 人工标 CORRECT_TYPE → apply 写规则 → 下一轮自动率涨
```

人工标注环节需要系统化的双轨分工。

---

## 2. 两种抽检

| | **抽检 A：质量检查** | **抽检 B：候选标注** |
|---|---|---|
| **角色** | 防守——验证已自动分类对不对 | 进攻——把 review 池里能救的救回来 |
| **抽样池** | `review_required=False`（已自动接受） | `review_required=True`（被 review） |
| **抽样命令** | `--per-layer 15`（分层抽样） | `--review-per-layer 0`（全取 review） |
| **人填什么** | 只填 `IS_CORRECT`（1 对 / 0 错 / 2 不确定） | 错的行必填 `CORRECT_TYPE` + `CORRECT_CODE` |
| **消费命令** | `close_inspection_loop.py accuracy` | `close_inspection_loop.py apply --write` |
| **产出** | JSON 正确率报告（Wilson CI + 分层 + 根因） | 新规则写入 `config/layer_mapping.csv` / `default_rules.json` |
| **自动率变化** | 不变 | **涨** |
| **技能门槛** | 低——看图判断系统结果对不对 | 高——需要知道正确的 FTTH 类型和 YSDM 编码 |

---

## 3. 相同点

1. **同一套工具链**：`sample_for_inspection.py` 生成 CSV → 人填 → `close_inspection_loop.py` 消费。零代码改动。
2. **同一个 CSV 格式**：18 列，`BATCH` 列自动标 `auto` 或 `review`，一人填一个区域不会冲突。
3. **同一次 pipeline 跑**：`sample_for_inspection.py` 跑一次 pipeline，同时产出 A/B 两批样本，合在一个 CSV 里。
4. **同一个正确率口径**：排除 `IGNORED_LAYOUT`，不换口径。
5. **同一个种子复现**：`--seed` 固定，同一批数据两次跑结果一致。

---

## 4. 不同点

| 维度 | A | B |
|---|---|---|
| 抽样参数 | `--per-layer 15` | `--review-per-layer 0` |
| 人均填写量 | 轻（每行判一次对错） | 重（错行要查编码表填正确值） |
| 填写列数 | 1 列（`IS_CORRECT`） | 3 列（`IS_CORRECT` + `CORRECT_TYPE` + `CORRECT_CODE`） |
| 对错误的处理 | 标 0 即可，NOTE 可选 | **必须**填 `CORRECT_TYPE` + `CORRECT_CODE`，否则 `apply` 跳过该行 |
| 消费命令 | `accuracy`（只读） | `apply --write`（写入 config） |
| 写入目标 | JSON 文件（不碰 config） | 直接改 `layer_mapping.csv` / `default_rules.json` |
| 验证方式 | 看正确率有没有下降 | 跑 `curve` 看自动率有没有上升 |

---

## 5. 抽检 B 操作流程

### 5.1 生成 CSV

```bash
$PY scripts/sample_for_inspection.py \
    --input "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \
    --per-layer 15 \
    --review-per-layer 0 \
    --output data/output/inspection_sample_review.csv
```

`--review-per-layer 0` = 全取（摩洛哥 review 仅 45 条；印尼 review 多则设合理上限如 50）。

### 5.2 人工标注

打开 CSV，仅处理 `BATCH=review` 的行：

| 列 | 如何填写 | 示例 |
|---|---|---|
| `IS_CORRECT` | 系统给的类型对吗？对→`1`，错→`0`，不确定→`2` | `0` |
| `CORRECT_TYPE` | **IS_CORRECT=0 时必填**，正确的中文细类型 | `光缆` |
| `CORRECT_CODE` | **IS_CORRECT=0 时必填**，正确 YSDM 7 位编码 | `4203011` |
| `NOTE` | 根因（缺规则 / 几何兜底错 / 图层名缺失…） | `0层短线应为入户缆段` |

**判断依据**：`LAYER`、`GEOMETRY_TYPE`、`TEXT_CONTENT`、`INSTANCE_CODE`、`EVIDENCE` 列，辅助原始 DXF 视图。

**编码速查**（FTTH 常见）：

| 类型 | 编码 | 几何 |
|---|---|---|
| 箱体 | 4103011 | Point/Polygon |
| 管井/技术点 | 4104011 | Point |
| 机房/建筑 | 4303013 | Polygon |
| 光缆 | 4203011 | LineString |
| 管道 | 4204011 | LineString |
| SRO/覆盖区 | 4304011 | Polygon |

完整码表见 `config/value_domains/`。

### 5.3 回写规则

```bash
# 先 dry run 预览
$PY scripts/close_inspection_loop.py apply \
    --csv data/output/inspection_sample_review.csv

# 确认无误后真写
$PY scripts/close_inspection_loop.py apply \
    --csv data/output/inspection_sample_review.csv --write
```

`apply` 读所有 `IS_CORRECT=0` 且填了 `CORRECT_CODE` 的行 → 生成规则 → 去重后写入 `layer_mapping.csv` 和 `default_rules.json`。

### 5.4 验证效果

```bash
$PY scripts/close_inspection_loop.py curve \
    --input "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \
    --csv data/output/inspection_sample_review.csv
```

`curve` 在临时 config 副本上重跑 pipeline，输出 before→after 对比，直接看到自动率涨了多少。

---

## 6. 分工

```
队友甲（抽检 A）                    队友乙（抽检 B）
      │                                    │
  分层抽样 auto 池                     全取 review 池
      │                                    │
  判对错（IS_CORRECT）                 贴真值（CORRECT_TYPE + CODE）
      │                                    │
  accuracy → 正确率报告               apply → 新规则写入 config
      │                                    │
  防守：自动率不虚高                   进攻：review → auto
      │                                    │
      └────────────┬───────────────────────┘
                   │
            自动率 91.53% → 95%+
            且正确率不下降
```

---

## 7. 验收标准

### 抽检 A

- [ ] `accuracy` 输出所有分层正确率 + Wilson 95% CI
- [ ] auto 批正确率 ≥ 95%（低于则排查规则错误）
- [ ] 错误按 NOTE 聚类，产出根因分布

### 抽检 B

- [ ] 每一条 `BATCH=review` + `IS_CORRECT=0` 都填了 `CORRECT_TYPE` 和 `CORRECT_CODE`
- [ ] `apply --write` 不报错写入
- [ ] `curve` 输出 before→after 对比，自动率有正向增量
- [ ] 没有引入新错误（重跑后 auto 批正确率不下降）

### 最终目标

| 数据集 | 当前自动率 | 目标自动率 |
|---|---|---|
| 摩洛哥 AGA | 91.53% | ≥ 95% |
| 印尼 | 58.58% | ≥ 70%（对象组装生效后） |

---

## 8. 与 V2 方案的关系

V2 四条路径的定位更新如下：

| 路径 | 定位 | 何时晋级为自动规则 |
|---|---|---|
| A 几何推断 | 产生候选，不直接 auto | 抽检 B 验证通过 → apply → 规则生效 |
| B 空间近邻 | 产生候选，不直接 auto | 同上 |
| C 拓扑推断 | CODE 关联策略修复后可用 | 端点抽检 ≥100 条、准确率 ≥95% 后晋级 |
| D LLM 兜底 | 防回归 + 给人工建议 | 不晋级，始终作为建议生成器 |

抽检 B 是 A/B 从"候选发现"变成"自动率增量"的唯一通道。
