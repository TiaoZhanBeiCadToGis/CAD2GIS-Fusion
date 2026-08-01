# inspection_sample_aga.csv 中 IS_CORRECT=2 的原因分析

> 分析文件:`project/data/output/inspection_sample_aga.csv`  
> 分析对象:`IS_CORRECT=2` 的不确定样本  
> 分析目的:解释这些样本为什么不适合直接判对或判错,并给出后续复核建议。

---

## 1. 总体结论

`inspection_sample_aga.csv` 中 `IS_CORRECT=2` 的样本共 **16 条**。

这些样本可以分为两类:

| 类型 | 数量 | 核心原因 | 问题性质 |
|---|---:|---|---|
| 类型一 | 11 | `LAYER` / `GEOMETRY_TYPE` / `INSTANCE_CODE` 等关键辅助字段为空 | 抽检 CSV 辅助信息缺失 |
| 类型二 | 5 | `BOM + Polygon` 被系统分为机房,但带 `PBOxxx` 编号,疑似箱体 | 规则判断存在语义冲突 |

简要判断:

```text
类型一:看不出是什么,所以不能判断。
类型二:看出了冲突,但仅凭 CSV 不能确认谁对谁错。
```

因此,这 16 条标为 `IS_CORRECT=2` 是合理的。它们不应计入正确率分母,也不应在证据不足时用于自动回写规则。

---

## 2. 类型一:关键辅助字段为空,无法判断

### 2.1 样本数量

共 **11 条**。

### 2.2 典型样本

| HANDLE | BATCH | FEATURE_TYPE | STANDARD_CODE | LAYER | GEOMETRY_TYPE | INSTANCE_CODE | NOTE |
|---|---|---|---|---|---|---|---|
| `10070747_m57` | auto | 光缆 | 4203011 | 空 | 空 | 空 | 图层、几何字段为空,无语义线索无法判断 |
| `1007069F_m110` | auto | 光缆 | 4203011 | 空 | 空 | 空 | 图层、几何字段为空,无语义线索无法判断 |
| `1007069F_m134` | auto | 光缆 | 4203011 | 空 | 空 | 空 | 图层、几何字段为空,无语义线索无法判断 |
| `1007069F_m123` | auto | 箱体 | 4103011 | 空 | 空 | 空 | 图层、几何字段为空,无语义线索无法判断 |
| `1007069F_m117` | auto | 箱体 | 4103011 | 空 | 空 | 空 | 图层、几何字段为空,无语义线索无法判断 |

### 2.3 共同特征

这类样本通常具有以下特征:

```text
LAYER          为空
GEOMETRY_TYPE  为空
TEXT_CONTENT   为空
INSTANCE_CODE  为空
HANDLE         多数带 _m
```

虽然系统已经给出了 `FEATURE_TYPE` 和 `STANDARD_CODE`,但人工标注指南要求人工根据 `LAYER`、`GEOMETRY_TYPE`、`TEXT_CONTENT`、`INSTANCE_CODE`、`EVIDENCE` 等字段独立判断系统是否正确。

当这些辅助字段为空时,人工无法可靠判断系统输出是否正确。

### 2.4 可能原因

这类问题很可能来自抽检 CSV 生成过程,而不是 CAD 数据本身完全没有信息。

可能链路如下:

```text
原始 CAD 图元
  ↓
预处理阶段进行线合并/派生
  ↓
生成带 _m 的新 HANDLE
  ↓
sample_for_inspection.py 按原始 ctx.primitives 补字段
  ↓
派生 HANDLE 匹配不到原始图元
  ↓
LAYER / GEOMETRY_TYPE / TEXT_CONTENT 补不上
```

因此,这些样本更像是:

```text
抽检表中的辅助字段缺失,导致人工无法判断。
```

而不是:

```text
系统分类一定错误。
```

### 2.5 处理建议

短期处理:

- 保持 `IS_CORRECT=2`。
- 不计入正确率分母。
- 不作为规则回写依据。

中期复核:

- 回原 CAD 图或 pipeline 中间结果查看这些 `_m` 派生图元的来源。
- 检查其父图元是否有图层、几何、文字或编号信息。

长期优化:

- 修改 `sample_for_inspection.py`,优先用 `ctx.cleaned_primitives` 补充 CSV 辅助字段。
- 对 `_m` 派生图元保留父图元的 `LAYER`、`GEOMETRY_TYPE`、`TEXT_CONTENT`。
- 可考虑新增 `PARENT_HANDLE` / `SOURCE_HANDLE` 字段,方便人工追溯。

---

## 3. 类型二:BOM Polygon 带 PBO 编号,系统分为机房但疑似箱体

### 3.1 样本数量

共 **5 条**。

### 3.2 样本明细

| HANDLE | BATCH | FEATURE_TYPE | STANDARD_CODE | LAYER | GEOMETRY_TYPE | INSTANCE_CODE | EVIDENCE |
|---|---|---|---|---|---|---|---|
| `10071576` | auto | 机房 | 4303013 | BOM | Polygon | PBO252 | exact_layer:BOM |
| `100715DA` | auto | 机房 | 4303013 | BOM | Polygon | PBO331 | exact_layer:BOM |
| `100710C8` | auto | 机房 | 4303013 | BOM | Polygon | PBO111 | exact_layer:BOM |
| `1007162C` | auto | 机房 | 4303013 | BOM | Polygon | PBO372 | exact_layer:BOM |
| `1007111D` | auto | 机房 | 4303013 | BOM | Polygon | PBO212 | exact_layer:BOM |

这 5 条的备注均为:

```text
BOM Polygon 但带 PBO 编号,疑似箱体非机房,需看原图确认
```

### 3.3 冲突点

这类样本的冲突很明确:

| 证据 | 指向 |
|---|---|
| `LAYER=BOM` + `GEOMETRY_TYPE=Polygon` | 系统规则倾向分为机房 |
| `INSTANCE_CODE=PBOxxx` | 按指南经验更像箱体 |
| `EVIDENCE=exact_layer:BOM` | 系统认为图层规则命中较可信 |
| 人工判断 | 仅凭 CSV 不能确认系统对错 |

也就是说:

```text
Polygon + BOM 规则 → 系统判断为机房
PBO 编号前缀 → 人工经验判断更像箱体
```

这不是单纯缺字段,而是已有字段之间发生了语义冲突。

### 3.4 可能原因

可能原因包括:

1. `BOM` 图层存在一对多规则,不同几何类型可能被分到不同类别。
2. 系统看到 `BOM + Polygon`,按规则将其分为 `机房/4303013`。
3. 但 `PBOxxx` 编号通常对应箱体,与机房分类冲突。
4. `PBO` 编号可能被错误关联到了 Polygon 上。
5. 该 Polygon 也可能确实是某种箱体外框、设备范围或与 PBO 相关的区域图形。
6. 仅凭 CSV 无法确认它到底是建筑轮廓、机房,还是箱体相关图元。

### 3.5 为什么不能直接标 0 或 1

不能直接标 `1` 的原因:

- 系统虽然是 auto 批,但 `PBOxxx` 编号与机房类型明显冲突。
- 如果这实际是箱体,标 `1` 会掩盖系统的自信误判。

不能直接标 `0` 的原因:

- CSV 不能展示原图上下文。
- Polygon 可能确实代表机房或建筑轮廓,只是附近/关联到了 PBO 编号。
- 如果没有原图确认,直接填 `CORRECT_TYPE=箱体` 可能造成伪纠错。

因此,当前标为 `IS_CORRECT=2` 是更稳妥的处理。

### 3.6 处理建议

优先复核这 5 条 HANDLE:

```text
10071576
100715DA
100710C8
1007162C
1007111D
```

复核后按以下规则更新:

如果确认是箱体:

```text
IS_CORRECT=0
CORRECT_TYPE=箱体
CORRECT_CODE=4103011
NOTE=BOM Polygon 带 PBO 编号,系统错分为机房
```

如果确认确实是机房或建筑轮廓:

```text
IS_CORRECT=1
CORRECT_TYPE=
CORRECT_CODE=
NOTE=
```

如果原图仍无法判断:

```text
IS_CORRECT=2
NOTE=原图上下文仍不足,无法确认 BOM Polygon 与 PBO 编号关系
```

---

## 4. 对准确率和规则回写的影响

`IS_CORRECT=2` 的样本会被排除出正确率分母。

因此当前统计口径是:

```text
可判断样本:129 条
不确定样本:16 条
```

这意味着当前正确率更准确地表达为:

```text
已能判断样本中的正确率
```

而不是:

```text
全部 145 条样本的无条件正确率
```

同时,这 16 条也不会生成规则回写建议。尤其是类型二的 5 条,如果后续确认系统确实错分,需要把它们从 `IS_CORRECT=2` 改成 `IS_CORRECT=0`,并填写 `CORRECT_TYPE` / `CORRECT_CODE`,规则组才能据此补规则。

---

## 5. 汇报建议

可以向组长这样汇报:

```text
inspection_sample_aga.csv 中共有 16 条 IS_CORRECT=2。

其中 11 条是 _m 派生图元导致 LAYER、GEOMETRY_TYPE、INSTANCE_CODE 等辅助字段为空,人工无法根据 CSV 独立判断,偏抽检表生成字段缺失问题。

另外 5 条是 BOM Polygon 带 PBO 编号,系统分为机房,但 PBO 前缀按指南更像箱体,属于规则判断与编号语义冲突,需要回原图重点复核。

因此这 16 条暂不计入正确率分母是合理的。后续如果能确认第二类 5 条实际为箱体,应改为 IS_CORRECT=0 并填写 CORRECT_TYPE=箱体、CORRECT_CODE=4103011,再交给规则组跑 apply/curve。
```

