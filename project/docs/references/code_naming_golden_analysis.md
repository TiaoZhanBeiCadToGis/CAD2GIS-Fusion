# 四张摩洛哥 golden 图纸 CODE 命名规律分析

> **只读参考**（`docs/references/`），基于赛方提供的 4 份 golden 成品 Shapefile 实测统计。用途：指导 CODE 提取模板（`cad2gis/utils.py` 的 `DEFAULT_CODE_PREFIXES` / `build_code_regex`）和规则回写。生成日期 2026-08-16。
>
> 数据来源：`data/reference/golden/{EJA02-MRJ02, HCA02, HCA03, Plan_de_récolement}/Shape/*.shp` 的 `CODE` 字段（golden 已填的权威值，非原始 CAD 文本）。

## 一、总览统计（8 层 × 4 图，CODE 非空条数）

| 图层 | EJA02-MRJ02 | HCA02 | HCA03 | Plan_de_récolement | 合计 |
|---|---:|---:|---:|---:|---:|
| IMB 楼宇 | 47 | 100 | 105 | 51 | **303** |
| SITE 站点 | 1 | 1 | 1 | 3 | **6** |
| BOITE 箱体 | 108 | 54 | 82 | 118 | **362** |
| CABLE 光缆 | 155 | 90 | 87 | 120 | **452** |
| PTECH 支撑点 | 122 | 105 | 126 | 141 | **494** |
| INFRASTRUCTURE 基础设施 | 169 | 204 | 230 | 193 | **796** |
| ZNRO NRO片区 | 1 | 1 | 1 | 1 | **4** |
| ZPM PM片区 | 1 | 1 | 1 | 2 | **5** |
| **合计** | 604 | 556 | 633 | 629 | **2422** |

> 特征：区域面层（SITE/ZNRO/ZPM）每图只有 1~3 条——它们是「全工程一个站点/NRO/PM」，CODE 直接等于项目代号，无序号。点/线层（BOITE/CABLE/PTECH/INFRA）才是 CODE 密集层。

## 二、逐层命名规律

### 1. CABLE 光缆（452 条，4 前缀）

| 前缀 | 法语全称 | 语义 | TYPE_CABLE | 各图数量 | 合计 |
|---|---|---|---|---|---|
| `CDI` | Câble de Distribution | 配线光缆 | DISTRIBUTION | 108/54/82/116 | 360 |
| `CRA` | Câble de Raccordement d'Abonné | 用户引入缆 | RACCORDEMENT | 47/0/0/0 | 47 |
| `CDR` | Câble de Raccordement | 引入缆（另一拼写） | RACCORDEMENT | 0/36/5/0 | 41 |
| `CTR` | Câble de Transport | 传输光缆 | TRANSPORT | 0/0/0/4 | 4 |

**结构模板**：`<TYPE>-<载体>-<项目>-<段号>-<序号>[-<变体>][-<芯数>F-<日期>]`

| 位置 | 内容 | 样例 |
|---|---|---|
| 1 | 类型前缀 | CDI / CRA / CDR / CTR |
| 2 | 载体代号 | `UNF`（EJA02/HCA02/HCA03）或 `JAD`（Plan_de_récolement） |
| 中段 | 项目+子区+段号 | `EJA02-MRJ02`+`02`；`BRD02`+`HCA02`+`03` |
| 末段 | 递增序号 | 2020 / 001 / 0001 |
| 可选尾缀 | 芯数+日期+变体 | `64F-0525`、`16F-0325`、`-2` |

**规律**：
- 前缀 3 字母，首字母 C（Câble），第 2 字母分层级：D=Distribution、R=Raccordement、T=Transport。
- CDI 是唯一 4 图都有的前缀（360/452=80%）。
- RACCORDEMENT 有 CRA/CDR 两种拼写（运营商命名不统一）。

### 2. INFRASTRUCTURE 基础设施（796 条，1 前缀）

**结构模板**：`UNF-INF-<序号>`，全部 3 段，极其规整。

| 图 | 数量 | 序号位数 |
|---|---|---|
| EJA02-MRJ02 / HCA02 / HCA03 | 169/204/230 | 6 位（`000001`） |
| Plan_de_récolement | 193 | 4 位（`0001`） |

- `UNF` = 与 CABLE 第 2 段同源的载体代号；`INF` = Infrastructure。
- 唯一差异是序号位数（6 位 vs 4 位）。

### 3. IMB 楼宇（303 条，类型词 BAT 居中）

**结构模板**：`<项目>-<子项目>-BAT-<序号>`

| 图 | 样例 | 前缀 |
|---|---|---|
| EJA02-MRJ02 | `EJA02-MRJ02-BAT-00258` | EJA02 |
| HCA02 | `BRD02-HCA02-BAT-0069` | BRD02 |
| HCA03 | `BRD02-HCA03-BAT-0001` | BRD02 |
| Plan_de_récolement | `JAD-MAR-BAT-0001` | JAD |

**规律**：类型词 `BAT`（Bâtiment 建筑）**不在前缀位置而在第 3 段**，前缀是项目代号。这与 CABLE/BOITE「类型词在前」相反。序号 4 位（EJA02/Plan）或变长（HCA02 的 `0069`）。

### 4. BOITE 箱体（362 条，2 前缀）

**结构模板**：`<类型>-<项目>-<序号>`（BPE 在 HCA02/HCA03 多一段 `T<抽屉>-<序号>`）

| 前缀 | 法语全称 | 语义 | 各图数量 | 合计 |
|---|---|---|---|---|
| `PBO` | Point de Branchement Optique | 光分纤箱 | 93/41/60/100 | 294 |
| `BPE` | Boîtier de Protection d'Épissure | 接头盒 | 15/13/22/18 | 68 |

| 图 | PBO 样例 | BPE 样例 |
|---|---|---|
| EJA02-MRJ02 | `PBO-EJA02-MRJ02-468` | `BPE-EJA02-MRJ02-2020` |
| HCA02 | `PBO-BRD02-HCA02-731` | `BPE-BRD02-HCA02-T3-01` |
| HCA03 | `PBO-BRD02-HCA03-1131` | `BPE-BRD02-HCA03-T1-01` |
| Plan_de_récolement | `PBO-JAD-MAR-0001` | `BPE-JAD-MAR-1021` |

**规律**：PBO/BPE 与 `TYPE` 字段 100% 一致（前缀=类型）。BPE 在 HCA02/HCA03 带 `T<数字>-<序号>` 抽屉子段。PBO 为主（294/362=81%）。

### 5. PTECH 支撑点（494 条，前缀最混乱）

**结构模板**：`<类型>-<载体>-<序号>`（3 段）

| 图 | 前缀分布 |
|---|---|
| EJA02-MRJ02 | `IAM`=121（覆盖 CHAMBRE+IMMEUBLE）、`INW`=1（CHAMBRE） |
| HCA02 | `IMB`=69（IMMEUBLE）、`CHA`=18（CHAMBRE）、`NI`=16（AUTRE+IMMEUBLE）、`FAC`=2（ANCRAGE FACADE） |
| HCA03 | `IMB`=97（IMMEUBLE）、`CHA`=29（CHAMBRE） |
| Plan_de_récolement | `IAM`=139（ANCRAGE FACADE+CHAMBRE+IMMEUBLE）、`INWI`=2（CHAMBRE） |

**前缀 → 支撑点类型映射**（`config/value_domains/l_ptc_type.csv` 值域：APPUI/CHAMBRE/ANCRAGE FACADE/IMMEUBLE/AUTRE）：

| CODE 前缀 | 对应类型 | 含义 |
|---|---|---|
| `IMB` | IMMEUBLE | 楼宇支撑 |
| `CHA` | CHAMBRE | 人井/手孔 |
| `FAC` | ANCRAGE FACADE | 墙挂锚固 |
| `NI` | AUTRE | 其他（非标） |
| `IAM` | 通用（混用 IMMEUBLE+CHAMBRE+FACADE） | 支撑点通用代号 |
| `INW`/`INWI` | CHAMBRE | 井（变体） |

**规律（关键）**：PTECH 前缀到类型的映射**不干净**——EJA02 和 Plan 用单一通用前缀 `IAM` 兜所有支撑点，HCA02/HCA03 才按类型细分 `IMB/CHA/FAC/NI`。同一类型（CHAMBRE）在 4 图里出现 `CHA`、`IAM`、`INW`、`INWI` 四种写法。**APPUI（电杆）在 4 张 golden 里没有出现**（虽然值域里有）。

### 6. SITE 站点 / ZNRO NRO片区 / ZPM PM片区（各 1~3 条）

**结构模板**：`<项目>-<子项目>`（= 项目代号本身，无类型词、无序号）

| 层 | EJA02-MRJ02 | HCA02 | HCA03 | Plan_de_récolement |
|---|---|---|---|---|
| SITE | `EJA02-MRJ02` | `BRD02-HCA02` | `BRD02-HCA03` | `JAD-MAR1076` |
| ZNRO | `EJA02-MRJ02` | `BRD02-HCA02` | `BRD02-HCA03` | `JAD-MAR1076` |
| ZPM | `EJA02-MRJ02` | `BRD02-HCA02` | `BRD02-HCA03` | `JAD-MAR-0001`（3 段，2 条） |

**规律**：区域面层的 CODE = 项目代号，因为它们全工程唯一。Plan_de_récolement 的 ZPM 额外带序号段（`JAD-MAR-0001`），是特例。

## 三、跨层规律总结

### 规律 1 — 类型词法语缩写表（跨层）

| 缩写 | 法语全称 | 语义 | 层 |
|---|---|---|---|
| `CDI` | Câble de Distribution | 配线光缆 | CABLE |
| `CRA`/`CDR` | Câble de Raccordement | 引入缆 | CABLE |
| `CTR` | Câble de Transport | 传输光缆 | CABLE |
| `PBO` | Point de Branchement Optique | 光分纤箱 | BOITE |
| `BPE` | Boîtier de Protection d'Épissure | 接头盒 | BOITE |
| `BAT` | Bâtiment | 建筑/楼宇 | IMB |
| `IMB` | Immeuble | 楼宇支撑 | PTECH |
| `CHA` | Chambre | 人井/手孔 | PTECH |
| `FAC` | Ancrage Façade | 墙挂锚固 | PTECH |
| `IAM` | （支撑点通用） | 支撑点 | PTECH |
| `UNF`/`INF` | Unified / Infrastructure | 载体+基础设施 | INFRASTRUCTURE |

### 规律 2 — 类型词「位置」分三种模式

1. **类型词作前缀**（最常见）：CABLE（`CDI-...`）、BOITE（`PBO-...`）、PTECH（`CHA-...`）。
2. **项目代号作前缀、类型词居中**：IMB（`EJA02-MRJ02-BAT-...`）。
3. **纯项目代号、无类型词**：SITE/ZNRO/ZPM（`BRD02-HCA02`）。

### 规律 3 — 项目代号 3 套命名体系

| 体系 | 项目代号 | 载体代号 | 出现图 |
|---|---|---|---|
| A | `EJA02-MRJ02` | `UNF`（CABLE）/ `EJA02`（IMB） | EJA02-MRJ02 |
| B | `BRD02-HCA02` / `BRD02-HCA03` | `UNF` | HCA02、HCA03 |
| C | `JAD-MAR` | `JAD` | Plan_de_récolement |

### 规律 4 — 序号格式

- 变长序号为主（`468`、`001`、`0001`、`2020`）。
- INFRASTRUCTURE 严格定长（6 位或 4 位，按图分）。
- IMB/BOITE 多为 4 位（Plan_de_récolement）或变长（HCA02）。

### 规律 5 — 命名一致性排行（规整 → 混乱）

```
INFRASTRUCTURE（UNF-INF-序号，极规整）
  > BOITE（PBO/BPE，前缀=类型，100%一致）
  > CABLE（CDI 为主，RACCORDEMENT 有 CRA/CDR 两拼写）
  > IMB（BAT 居中，但前缀是项目代号，位置模式特殊）
  > PTECH（前缀混乱，同一类型 4 种写法）
```

## 四、与当前 CODE 提取配置的缺口对照

`cad2gis/utils.py` 的 `DEFAULT_CODE_PREFIXES = (PBO, PB0, PM, BPE, BPI, PTO, CDI, BAT)`：

| golden 实际类型词 | 是否在白名单 | 缺口 |
|---|---|---|
| PBO / BPE / CDI / BAT | ✅ | — |
| CRA / CDR / CTR（CABLE） | ❌ | 缺 3 个 CABLE 前缀 |
| UNF / INF（INFRASTRUCTURE） | ❌ | 缺 INFRA 载体 |
| IAM / IMB / CHA / FAC / NI / INW（PTECH） | ❌ | PTECH 全缺 |
| PM / BPI / PTO（白名单里有） | golden 未出现 | 可能来自我方原始 CAD |

**额外结构问题**：`build_code_regex` 只认「前缀紧跟数字」（`前缀-?\d+`），golden 长码 `CDI-UNF-...-2020` 前缀后跟多段字母，实测返回 `None`（见 `code_extraction_analysis.md` 与本次实测）。

## 五、结论（改 CODE 提取模板的行动项）

1. 白名单补 `CRA`、`CDR`、`CTR`（CABLE 全类型）。
2. 白名单补 `UNF`（INFRASTRUCTURE 载体，匹配 `UNF-INF-<序号>`）。
3. 白名单补 PTECH 前缀 `IMB`、`CHA`、`FAC`、`IAM`、`NI`、`INW`、`INWI`。
4. `build_code_regex` 放宽为「前缀 + 多段字母/数字 + 末段数字」的长码结构，覆盖 `CDI-UNF-EJA02-MRJ02-02-2020` 和 `BPE-BRD02-HCA02-T3-01`。
5. 注意 `BAT` 在中段（`EJA02-MRJ02-BAT-00258`），前导段允许含数字（当前 `[A-Za-z]+` 不含数字，`EJA02` 会匹配失败）。
