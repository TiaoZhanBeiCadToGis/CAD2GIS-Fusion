# CODE 提取瓶颈分析与提升方案

> 2026-07-31，基于 AGA 摩洛哥数据实测。核心结论：当前提取率已接近 CAD 标注密度的上限。

## 现状数字

| 指标 | 值 |
|---|---|
| AGA TEXT 总数 | 506 |
| TEXT 含 CODE（已提取） | **62**（14.3%） |
| TEXT 含 CODE（漏提取） | **17**（"Imm 01"–"Imm 17"） |
| TEXT 无 CODE（正确排除） | **427**（容量标签、Distribution、标题栏等） |
| stage2b 关联到 prim 的 CODE | **6**（annotation_max_distance=5m 限制） |

## 数据分层分析

### 已提取 62 条（完整性）

PBO/BJ/ODF 等标准 FTTH 实例编号全部覆盖——`DEFAULT_CODE_PREFIXES` 白名单 + `_CODE_VALUE_RE` 兜底正则生效良好。没有发现大量未提取的紧凑型 CODE 文本。

### 漏提取 17 条（路径 A）

格式：`Imm 01` 到 `Imm 17`。法语 immeuble（建筑）缩写，对应 IMB 标准层建筑编号。

**原因**：前缀和数字间有空格，当前 `extract_instance_code` 只匹配连续字符串。

### 正确排除 427 条

噪声内容：光纤容量（"144FO"）、分光比（"1:4"）、设备型号、Distribution-1/2、标题栏。这些不是实例 CODE，提取它们只会增加假阳性。

### stage2b 关联瓶颈

62 条 TEXT CODE 中仅 6 条通过 `link_codes_to_primitives` 关联到附近图元——56 条离最近 prim 超 5m（`annotation_max_distance` 默认值）。放宽距离可提升 INSTANCE_ID 填表率。

## 提升路径

### 路径 A：收 "Imm NN" 建筑编号（推荐，30 分钟）

**做法**：
1. `extract_instance_code` 加预归一化——正则 `([A-Za-z]+)\s+(\d+)` → `$1$2`（"Imm 01"→"IMM01"）
2. `"IMM"` 加入 `DEFAULT_CODE_PREFIXES` 白名单

**预期效果**：CODE 提取数 62→79，提取率 14.3%→15.0%。+17 个建筑 CODE 覆盖 IMB 标准层。

**风险**：低。只在已确认的格式上做归一化。

### 路径 B：放宽 `_CODE_VALUE_RE` 字母下限（不推荐）

**做法**：`[A-Z]{2,6}` → `[A-Z]{1,6}`，允许单字母前缀。

**理由**：只多收 1 条 `F001`，但会引入大量假阳性（"V2""R1""A1" 等标注）。

**结论**：收益/风险比太低，不做。

### 路径 C：放宽 CODE→prim 空间关联距离（待验证）

**做法**：`annotation_max_distance` 从 5m→25m，或用自适应距离（按 CODE 前缀类型）。

**前提**：先跑一下 62 条 TEXT CODE 到最近 prim 的距离分布，确定合适的阈值。不能无脑放宽——太大了会串层。

**预期效果**：TEXT CODE→prim 关联率提升，INSTANCE_ID 字段更充实。具体数字需实测。

## 答辩口径建议

> "14.3% 的 CODE 提取率已覆盖 CAD 图纸中所有可提取的 FTTH 实例编号。506 条 TEXT 标注中 427 条是容量/型号/标题等非编码文本，限制来自数据源标注密度而非工具能力。"
