# inspection_sample_aga.csv 字段质量分析

> 分析文件:`project/data/output/inspection_sample_aga.csv`  
> 分析目的:根据 `抽检标注指南.md` 中各列字段的设计目的,评估当前抽检 CSV 中哪些字段输出不理想,并推测可能原因。

---

## 1. 总体情况

本次 `inspection_sample_aga.csv` 共生成 **145 条**抽检样本,样本规模接近建议的 150 条。

| 批次 | 数量 | 含义 |
|---|---:|---|
| `auto` | 100 | 系统自动接受的样本,用于验证“系统自信结果”是否存在暗错 |
| `review` | 45 | 系统认为需要复核的样本,通常是几何兜底或证据不足 |
| **合计** | **145** | 接近 150 条抽检目标 |

从字段空值情况看,基础分类字段完整,但辅助人工判断的证据字段质量不均衡:

| 字段 | 空值情况 | 初步评价 |
|---|---:|---|
| `TEXT_CONTENT` | 145/145 为空 | 输出最不理想,无法提供文字标注线索 |
| `INSTANCE_CODE` | 134/145 为空 | 覆盖率偏低,编号辅助定类能力有限 |
| `LAYER` | 12/145 为空 | 少量派生图元缺少原始图层信息 |
| `GEOMETRY_TYPE` | 12/145 为空 | 少量派生图元缺少几何类型信息 |
| `CONFLICT_HINT` | 145/145 为空 | 暂无冲突提示可用 |
| `LLM_HINT` | 145/145 为空 | 当前未提供 LLM 辅助判断 |
| `EVIDENCE` | 0/145 为空 | 有输出,但 review 批主要是几何兜底 |

结论:当前 CSV 的抽样规模基本合适,但辅助人工标注的信息还不够丰富。人工判断主要依赖 `LAYER + GEOMETRY_TYPE + EVIDENCE`,而 `TEXT_CONTENT`、`INSTANCE_CODE`、派生 handle 元数据等字段仍有明显改进空间。

---

## 2. `TEXT_CONTENT` 输出不理想

### 现象

`TEXT_CONTENT` 在 145 条样本中全部为空,各类型均没有文字内容:

| 类型 | `TEXT_CONTENT` 非空数 |
|---|---:|
| 光缆 | 0/30 |
| 箱体 | 0/30 |
| 机房 | 0/37 |
| 未分类线 | 0/36 |
| 其他类型 | 0 |
| **合计** | **0/145** |

这意味着人工标注时无法通过 `TEXT_CONTENT` 看到 `48芯`、`GYTA`、`基站`、`机房` 等文字线索。

### 对标指南的影响

指南中 `TEXT_CONTENT` 的设计目的是辅助人工判断图元类型。例如:

- `48芯` / `GYTA` 应辅助判断为光缆。
- `基站` / `机房` 字样应辅助判断为对应设施。
- 图元周边文字应帮助识别设备、编号、容量等业务信息。

但当前 CSV 中该列没有发挥作用。

### 可能原因

- CAD 中的 `TEXT` / `MTEXT` 被解析为独立 `annotations`,没有直接写回抽检 CSV 的 `TEXT_CONTENT`。
- 抽检脚本当前取的是几何图元自身的 `text_content`,而光缆本体通常是 `LineString`,不是文字图元。
- AGA 数据中的光缆芯数更多体现在图层名中,例如 `MICRO CABLE 48FO`、`MICRO CABLE 144FO`,而不是独立文字标注。
- 标注空间关联结果可能已经进入 GIS feature 属性,但没有被导出到抽检 CSV。

### 建议

后续可考虑在 CSV 中增加或补强:

- `TEXT_LABELS` / `NEARBY_TEXT`:展示空间关联到该图元的文字标注。
- `LAYER_DERIVED_HINT`:从图层名提取 `48FO`、`144FO` 等线索。
- `TYPE_CABLE_HINT`:专门记录光缆芯数或光缆类型提示。

---

## 3. `INSTANCE_CODE` 覆盖率偏低

### 现象

`INSTANCE_CODE` 只有 11 条非空,覆盖率约 **7.6%**。按类型看:

| 类型 | `INSTANCE_CODE` 非空数 |
|---|---:|
| 光缆 | 0/30 |
| 未分类线 | 0/36 |
| 箱体 | 6/30 |
| 机房 | 5/37 |
| 其他类型 | 0 |

### 对标指南的影响

指南中 `INSTANCE_CODE` 是非常重要的判断依据。按设计:

- `PBO` / `PM` / `BPE` 前缀通常指向箱体。
- `CDI` / `CABLE` 前缀通常指向光缆。
- `BAT` 前缀通常指向楼宇。

但当前 CSV 中大部分样本没有实例编号,人工无法充分利用“编号前缀定类”。

### 重要风险

当前有部分 `机房` 样本带有 `PBOxxx` 编号,例如:

```text
BOM + Polygon + PBO252 → 系统分为 机房
BOM + Polygon + PBO331 → 系统分为 机房
```

按指南经验,`PBO` 前缀通常指向箱体。因此这类样本不是普通的“编号识别成功”,而是高风险疑点:系统可能把带 PBO 编号的 BOM Polygon 分成了机房。

### 可能原因

- 编号主要存在于文字标注或块属性中,不一定在几何图元本身。
- TEXT CODE 关联策略可能还没有稳定地把 PBO 编号挂到正确对象上。
- 空间关联时最近对象可能是线或面,不一定是语义上正确的箱体对象。
- CSV 只展示 `INSTANCE_CODE`,没有展示编号来源、关联距离或关联对象可信度。

### 建议

- 对 `BOM + Polygon + PBOxxx → 机房` 的样本建立高风险复核清单。
- 增加 `INSTANCE_CODE_SOURCE` 或 `CODE_ASSOCIATION_HINT`,说明编号来自块属性、文字标注还是空间关联。
- 优化 PBO/PM/BPE 等前缀与目标对象类型的关联策略。

---

## 4. `LAYER` / `GEOMETRY_TYPE` 有少量缺失

### 现象

`LAYER` 和 `GEOMETRY_TYPE` 均有 **12/145** 条为空,比例约 **8.3%**。

这些行的 `HANDLE` 多数带 `_m`,例如:

```text
1007069F_m110
1007069F_m134
1007069F_m123
10070DBE_m35
```

### 对标指南的影响

指南中 `LAYER` 和 `GEOMETRY_TYPE` 是人工判断的基础字段:

- `LAYER` 用于识别业务语义,例如 `BOM`、`CHAMBER`、`MICRO CABLE`。
- `GEOMETRY_TYPE` 用于判断点/线/面,例如线通常对应光缆或管道,面通常对应建筑或区域。

这两个字段缺失后,人工只能依赖 `FEATURE_TYPE`、`STANDARD_CODE`、`EVIDENCE`,判断质量会下降。

### 可能原因

带 `_m` 的 handle 很可能是预处理阶段线合并生成的派生图元。当前抽检脚本按原始 `ctx.primitives` 的 handle 去补充 `LAYER`、`GEOMETRY_TYPE`、`TEXT_CONTENT`,但派生 handle 不在原始图元表中,因此补不上辅助字段。

这更像是抽检 CSV 生成逻辑的问题,不一定代表 pipeline 分类阶段完全没有图层或几何信息。

### 建议

- `sample_for_inspection.py` 补字段时优先使用 `ctx.cleaned_primitives`,而不是只用原始 `ctx.primitives`。
- 对 `_m` 派生图元保留父图元的 `layer`、`geometry_type`、`text_content`。
- 增加 `SOURCE_HANDLE` 或 `PARENT_HANDLE`,便于人工追溯派生图元来源。

---

## 5. `EVIDENCE` 有输出,但 review 批主要是几何兜底

### 现象

`EVIDENCE` 字段没有空值,这是优点。但证据结构存在明显分化:

| 批次 | 主要证据 |
|---|---|
| `auto` | `exact_layer`、`layer_keyword`、`code_prefix` |
| `review` | 全部为 `geometry_pattern` |

按证据类型统计:

| 证据类型 | 数量 |
|---|---:|
| `exact_layer` | 53 |
| `geometry_pattern` | 45 |
| `layer_keyword` | 43 |
| `subtype_inference` | 27 |
| `code_prefix` | 4 |

### 对标指南的影响

指南中明确:

- `exact_layer` 通常可信,说明图层精确命中规则。
- `geometry_pattern` 是几何兜底,大概率可疑,需要人工谨慎判断。

当前 review 批全部来自 `geometry_pattern`,说明复核样本基本是“系统只凭形状猜”的结果。

### 可能原因

- AGA 数据中存在大量 `0` 图层或泛名图层,缺少文字和编号。
- 规则表对这些图层没有明确映射,系统只能退回几何兜底。
- 未分类线较多,尤其是 `LAYER=0 + LineString + geometry_pattern` 的样本,缺少业务语义。

### 建议

- review 批应优先人工标注,尤其是 `geometry_pattern` 样本。
- 对 `LAYER=0`、无文字、无编号的样本,若无法回原图确认,建议标 `IS_CORRECT=2`。
- 对能确认正确类型的 review 样本,务必填写 `CORRECT_TYPE`,否则规则组无法回写规则。

---

## 6. `CONFIDENCE` 整体偏低

### 现象

145 条样本中没有 `CONFIDENCE >= 0.6` 的记录:

| 置信度区间 | 数量 |
|---|---:|
| `<0.2` | 1 |
| `0.2-0.4` | 53 |
| `0.4-0.6` | 91 |
| `>=0.6` | 0 |

### 对标指南的影响

`CONFIDENCE` 原本用于辅助判断系统输出可靠性。但当前即使是 auto 批,置信度也普遍低于 0.6。如果人工直接按置信度理解可靠性,容易误判。

### 可能原因

- 当前 auto/review 判定更依赖证据类型,例如 `exact_layer`、`layer_keyword`、`code_prefix`,而不是单纯依赖置信度阈值。
- 置信度计算框架整体偏保守,即使规则命中也没有给出高分。
- 部分规则命中属于弱语义命中,例如 `layer_keyword`,因此分值不高。

### 建议

人工标注时不要只看 `CONFIDENCE`。更推荐按以下组合判断:

```text
LAYER + GEOMETRY_TYPE + INSTANCE_CODE + EVIDENCE
```

如果 `EVIDENCE=exact_layer` 且 `LAYER/GEOMETRY_TYPE` 与系统类型一致,即使置信度低于 0.6,也可能是系统分对。反过来,如果 `EVIDENCE=geometry_pattern`,即使系统给出具体类型,也应谨慎复核。

---

## 7. 汇报结论

本次 `inspection_sample_aga.csv` 的抽样规模基本达到人工抽检要求,但字段输出存在以下关键问题:

1. `TEXT_CONTENT` 完全为空,无法支撑文字线索判断,尤其影响光缆芯数识别。
2. `INSTANCE_CODE` 覆盖率偏低,且部分 `PBOxxx` 出现在系统分类为机房的样本中,需要重点复核。
3. `_m` 派生 handle 导致少量 `LAYER/GEOMETRY_TYPE` 缺失,影响人工判断。
4. review 批全部为 `geometry_pattern`,说明复核样本主要来自几何兜底,错误风险较高。
5. `CONFIDENCE` 整体偏低,不宜作为人工标注的单独依据。

建议后续优先改进 CSV 辅助字段,尤其是:

- 从图层名提取光缆芯数和类型提示。
- 导出空间关联文字标注。
- 修复派生 handle 的图层和几何信息缺失。
- 对 `BOM + Polygon + PBOxxx` 建立重点复核规则。

