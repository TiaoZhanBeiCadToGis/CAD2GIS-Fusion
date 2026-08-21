# 四张摩洛哥 golden 图纸 8 图层综合分析与 CODE 命名规律

> **只读参考**（`docs/references/`）。本文把两份独立工作合成一处：
> 1. **字段级规格** —— GIS 组长解析的《图层表字段说明和数据校验规则.xlsx》+ 4 张图纸逐层字段拆解（`docs/references/八个图层分析/*.docx`）。
> 2. **CODE 实测** —— 我对 golden Shapefile `CODE` 字段的全量统计（详见 `code_naming_golden_analysis.md`）。
>
> 生成日期 2026-08-16。数据来源：`data/reference/golden/{EJA02-MRJ02,HCA02,HCA03,Plan_de_récolement}/Shape/*.shp` + `data/reference/field_specs/图层表字段说明和数据校验规则.xlsx`。

---

## 一、业务链路与 8 图层总览

FTTH 光纤到户从「机房」到「住户」的物理层级，正是 8 个标准图层的由来：

```
[机房 NRO]  ──(ZNRO 机房片区)──► ZPM 光交片区 ──(SITE 光交)──► CABLE 配线光缆
                                                                      │
      ┌───────────────────────────────────────────────────────────────┤
      ▼                                                               ▼
   BOITE 分光箱 ──► IMB 楼栋 ──► 住户                          BOITE 分光箱 ──► IMB 楼栋

[承载层，与光缆伴生但独立]：INFRASTRUCTURE 管道/架空线路 ──► PTECH 杆/井（物理支撑点）
```

| 标准层 | 中文 | 几何 | 现实对应 | 业务角色 |
|---|---|---|---|---|
| **ZNRO** | NRO 机房片区 | 面 | 一个机房的覆盖范围 | 逻辑分区（全工程 1~2 个） |
| **ZPM** | PM 光交片区 | 面 | 一个光交箱的覆盖范围 | 逻辑分区 |
| **SITE** | 站点/光交 | 点 | PM 光交箱（Point de Mutualisation） | 配线起点 |
| **CABLE** | 光缆 | 线 | 主干/配线/入户光缆 | 传输介质 |
| **BOITE** | 箱体 | 点 | PBO 分光箱 / BPE 接头盒 | 分光/熔接点 |
| **IMB** | 楼宇 | 点 | 楼栋（Bâtiment） | 业务终点 |
| **PTECH** | 技术点/支撑点 | 点 | 人井、手孔、电杆、墙挂锚固 | 物理承载点 |
| **INFRASTRUCTURE** | 基础设施/管线 | 线 | 管道（地下）、架空线路 | 物理承载路径 |

> 关键点：**面层（ZNRO/ZPM）是逻辑分区，点线层是物理实体**。ZNRO/ZPM 每图只有 1~2 个（全工程唯一），点线层才是数据密集层。

---

## 二、跨图层关联字段（外键关系 = schema 骨架）

8 个图层不是孤立的，是靠一组外键字段互相咬合的关系型模型。**这是设计检查（design_checker）校验规则的来源**，也是「为什么字段填不全会连锁报错」的根因。

| 关联字段 | 指向 | 关系 | 语义 |
|---|---|---|---|
| `SITE.CODE` = `ZPM.CODE` | ZPM | 1:1 | 光交箱与片区一一对应 |
| `ZPM.REF_SRO` = `SITE.CODE` | SITE | →SITE | 片区归属光交 |
| `BOITE.REF_PM` | SITE.CODE | →SITE | 箱体归属哪个光交 |
| `CABLE.REF_PM` | SITE.CODE | →SITE | 光缆归属哪个光交 |
| `CABLE.ORIGINE` / `CABLE.EXTREMITE` | BOITE.CODE / SITE.CODE | 端点引用 | 光缆起止点 |
| `CABLE.CODE_INFRA` | PTECH.CODE | →PTECH | 光缆敷设承载点 |
| `INFRASTRUCTURE.ORIGINE` / `EXTREMITE` | PTECH.CODE | 端点引用 | 管道起止人井/杆 |
| `BOITE.CODE_PTC` | PTECH.CODE | →PTECH | 箱体安装支撑点 |
| `BOITE.CABLE_AMONT` | CABLE.CODE | →CABLE | 上游入箱光缆 |
| `IMB.BPE_CODE` | BOITE.CODE | →BOITE | 楼栋接入哪个接头盒 |
| `*.REF_NRO`（BOITE/CABLE/SITE/ZPM） | ZNRO.REF_NRO | →ZNRO | 归属机房片区 |
| `*.REF_PLAQUE`（多图层） | 片区面板编号 | 分组 | 按片区统计/成图 |

**规律总结**：整个模型以 `SITE.CODE`（光交）为核心枢纽——向上挂 ZPM/ZNRO，向下连 CABLE→BOITE→IMB，物理上由 PTECH→INFRASTRUCTURE 承载。任何一层的 CODE 缺失，都会让下游外键（ORIGINE/EXTREMITE/REF_PM/BPE_CODE）变成空引用，这是当前 3078/3835 验证错误的直接来源。

---

## 三、逐层字段 + CODE 命名 + 校验速查

> 「填写规范 CODE」= xlsx 字段说明给的示例格式；「golden 实测」= 我统计的真实 CODE 值。**两者在 CABLE/PTECH/BOITE 三处不一致**，见第四节。

### 1. ZNRO — NRO 机房片区（面）

- **核心字段**：`CODE`、`REF_PLAQUE`、`REF_NRO`、`STATUT`、`NB_PRISES`、`COMMENT`
- **填写规范 CODE**：`TNG01-BOK01`（城市 3 位 + 片区）
- **golden 实测**：`EJA02-MRJ02` / `BRD02-HCA02` / `BRD02-HCA03` / `JAD-MAR1076`（= 项目代号本身）
- **校验**：CODE 唯一；是其他层 `REF_NRO` 的参照锚点。

### 2. ZPM — PM 光交片区（面）

- **核心字段**：`CODE`、`REF_PLAQUE`、`REF_NRO`、`REF_SRO`、`STATUT`、`NB_PRISES`、`COMMENT`
- **填写规范 CODE**：`TNG01-BOK01`
- **golden 实测**：`EJA02-MRJ02` / `BRD02-HCA02` / `BRD02-HCA03` / `JAD-MAR-0001`（Plan 图 ZPM 多一段序号，特例）
- **校验**：`REF_SRO` = `SITE.CODE`；`CODE` 唯一。

### 3. SITE — 站点/光交（点）

- **核心字段**：`CODE`、`REF_PLAQUE`、`REF_NRO`、`TYPE`（PM 光交）、`FABRIQUANT`、`REF_PRODUIT`、`MODE_POSE`、`STATUT`、`PROPRIETAIRE`、`GESTIONNAIRE`、`ADRESSSE`、`COMMUNE`、`CODE_POSTAL`、`X`、`Y`、`COMMENT`
- **填写规范 CODE**：`TNG01-BOK01`
- **golden 实测**：同 ZNRO/ZPM（项目代号，每图 1~3 个）
- **校验**：`CODE` = `ZPM.CODE`；是 `BOITE.REF_PM`、`CABLE.REF_PM` 的外键。

### 4. CABLE — 光缆（线）

- **核心字段**：`CODE`、`NOM`、`REF_PLAQUE`、`REF_NRO`、`REF_PM`、`CODE_INFRA`、`ORIGINE`、`EXTREMITE`、`TYPE_CABLE`、`DIAMETRE`、`MODE_POSE`、`CAPACITE`、`MODULO`、`FABRIQUANT`、`REF_PRODUIT`、`TYPE_FIBRE`、`NB_FIBRE_UTIL`、`NB_FIBRE_DISP`、`STATUT`、`PROPRIETAIRE`、`GESTIONNAIRE`、`TYPE_PROP`、`LONGUEUR`、`COMMENT`
- **填写规范 CODE**（xlsx）：
  - 主干：`TRAN-<城市3位>-<片区PM>-<流水号>`
  - 配线：`DIS-<城市3位>-<片区PM>-<流水号>`
  - 入户：`USER-<城市3位>-<片区PM>-<流水号>`
- **golden 实测**（4 前缀，452 条）：

  | 前缀 | 语义 | TYPE_CABLE | 数量 |
  |---|---|---|---|
  | `CDI` | 配线光缆 Câble de Distribution | DISTRIBUTION | 360 |
  | `CRA` | 用户引入缆 Câble de Raccordement d'Abonné | RACCORDEMENT | 47 |
  | `CDR` | 引入缆（另一拼写） | RACCORDEMENT | 41 |
  | `CTR` | 传输光缆 Câble de Transport | TRANSPORT | 4 |

  **结构**：`<TYPE>-<载体UNF/JAD>-<项目>-<子区>-<段号>-<序号>[-<芯数>F-<日期>]`，如 `CDI-UNF-EJA02-MRJ02-02-2020`、`CRA-UNF-EJA02-MRJ02-02-243`。
- **校验**：`ORIGINE`/`EXTREMITE` 必须是 BOITE/SITE 的 CODE；`CODE_INFRA` 必须存在 PTECH。

### 5. BOITE — 箱体（点）

- **核心字段**：`CODE`、`CODE_PTC`、`REF_PLAQUE`、`REF_NRO`、`REF_PM`、`TYPE`（PBO/BPE/BPI）、`TYPE_STRUCTURE`、`MODE_POSE`、`CAPACITE`、`NB_LOGEMENT`、`NB_SPLICES`、`NB_FIBRE_UTIL`、`FABRIQUANT`、`REF_BPE`、`NB_CASSETTES_MAX`、`CABLE_AMONT`、`STATUT`、`PROPRIETAIRE`、`GESTIONNAIRE`、`ADRESSSE`、`VILLE`、`CODE_POSTAL`、`X`、`Y`、`COMMENT`
- **填写规范 CODE**：`PBO-TNG01-BOK01-025`（类型 + 城市 + 片区 PM + 序号）
- **golden 实测**（2 前缀，362 条）：

  | 前缀 | 语义 | 数量 |
  |---|---|---|
  | `PBO` | 光分纤箱 Point de Branchement Optique | 294 |
  | `BPE` | 接头盒 Boîtier de Protection d'Épissure | 68 |

  **结构**：`PBO-<项目>-<序号>`（如 `PBO-EJA02-MRJ02-468`、`PBO-JAD-MAR-0001`）；BPE 在 HCA02/HCA03 多一段抽屉 `BPE-BRD02-HCA02-T3-01`。前缀与 `TYPE` 字段 100% 一致。
- **校验**：CODE 唯一；`REF_PM` 必须存在 SITE；`CODE_PTC` 必须存在 PTECH。

### 6. IMB — 楼宇（点）

- **核心字段**：`CODE`、`REF_PLAQUE`、`BPE_CODE`、`REGION`、`PROVINCE`、`VILLE`、`COMMUNE`、`QUARTIER`、`CODE_POSTAL`、`NUMERO_VOIE`、`COMPLEMENT_NUM`、`TYPE_VOIE`、`NOM_VOIE`、`COMPLEMENT_VOIE`、`NOM_BATIMENT`、`TYPE_BATIMENT`、`TYPE_CLIENT`、`NB_LOC_RES`、`NB_LOC_PRO`、`NB_LOC_TOT`、`RACCORDEMENT`、`NB_ETAGE`、`COL_MONTANTE`、`SOUS_SOL`、`SOUS_SOL_COMMUN`、`STATUT`、`GESTION`、`NUM_GESTIONNAIRE`、`X`、`Y`、`COMMENT`
- **填写规范 CODE**：`CAS01-MAA01-BAT-00001`（城市 + 片区 + `BAT` + 序号）
- **golden 实测**（303 条）：`EJA02-MRJ02-BAT-00258` / `BRD02-HCA02-BAT-0069` / `JAD-MAR-BAT-0001` —— **`BAT` 居中，前缀是项目代号**（与 CABLE/BOITE「类型词在前」相反）。
- **校验**：`BPE_CODE` 必须存在 BOITE。

### 7. PTECH — 技术点/支撑点（点）

- **核心字段**：`CODE`、`NOM`、`REF_PLAQUE`、`TYPE`（APPUI 电杆 / CHAMBRE 手井 / IMMEUBLE / ANCRAGE FACADE / AUTRE）、`NATURE`、`HAUTEUR_APPUI`、`TYPE_APPUI`、`EFFORT_APPUI`、`NB_BOITIERS`、`STATUT`、`PROPRIETAIRE`、`GESTIONNAIRE`、`ADRESSSE`、`VILLE`、`CODE_POSTAL`、`X`、`Y`、`COMMENT`
- **填写规范 CODE**（xlsx）：手井 `CHA-<运营商>-<流水>`；电杆 `POT-<运营商>-<流水>`
- **golden 实测**（494 条，前缀最混乱）：

  | 前缀 | 对应类型 | 图分布 |
  |---|---|---|
  | `IAM` | 通用（混用 CHAMBRE+IMMEUBLE+FACADE） | EJA02、Plan |
  | `IMB` | IMMEUBLE | HCA02、HCA03 |
  | `CHA` | CHAMBRE | HCA02、HCA03 |
  | `FAC` | ANCRAGE FACADE | HCA02 |
  | `NI` | AUTRE/IMMEUBLE | HCA02 |
  | `INW`/`INWI` | CHAMBRE（井变体） | EJA02、Plan |

- **校验**：是 `INFRASTRUCTURE.ORIGINE/EXTREMITE`、`CABLE.CODE_INFRA`、`BOITE.CODE_PTC` 的外键锚点。

### 8. INFRASTRUCTURE — 基础设施/管线（线）

- **核心字段**：`CODE`、`NOM`、`REF_PLAQUE`、`ORIGINE`、`EXTREMITE`、`COMPOSITION`、`TYPE`（SOUTERRAIN 地下 / AERIEN 架空）、`TYPE_LOG`、`STATUT`、`PROPRIETAIRE`、`GESTIONNAIRE`、`LONGUEUR`、`COMMENT`
- **填写规范 CODE**：`UNF-INF-123456`
- **golden 实测**（796 条，唯一前缀，极规整）：`UNF-INF-<序号>`，EJA02/HCA02/HCA03 用 6 位（`000001`），Plan 用 4 位（`0001`）。
- **校验**：`ORIGINE`/`EXTREMITE` 必须存在 PTECH。

---

## 四、核心发现：xlsx 填写规范 vs golden 实测 的 CODE 命名差异

这是本文最重要的结论——**xlsx 的「填写规范」是通用模板（给画图人员的理论格式），而 golden 4 张图纸用的是各自项目的实际命名，两者在 3 处不一致**：

| 图层 | xlsx 填写规范（理论） | golden 实测（实际） | 差异性质 |
|---|---|---|---|
| **CABLE** | `TRAN-`/`DIS-`/`USER-`（主干/配线/入户） | `CTR-`/`CDI-`/`CRA-`/`CDR-` | **前缀体系完全不同**（xlsx 用英文/功能词，golden 用法语缩写） |
| **PTECH** | `CHA-`/`POT-`（手井/电杆） | `IAM-`/`IMB-`/`CHA-`/`FAC-`/`NI-`/`INW-` | golden 多 5 个前缀；`POT`(电杆) 在 golden **从未出现** |
| **BOITE** | `PBO-TNG01-BOK01-025`（城市 3 位 + 片区） | `PBO-EJA02-MRJ02-468`（项目代号 + 序号） | 命名体系：**地理分区 vs 项目代号** |
| SITE/ZNRO/ZPM | `TNG01-BOK01`（城市 + 片区） | `EJA02-MRJ02`（项目代号） | 同上，地理 vs 项目 |
| IMB | `CAS01-MAA01-BAT-00001` | `EJA02-MRJ02-BAT-00258` | 同上，但 `BAT` 居中这点一致 |
| INFRASTRUCTURE | `UNF-INF-123456` | `UNF-INF-000001` | ✅ **完全一致** |

**规律**：xlsx 模板用 `<城市3位缩写>-<片区PM编号>` 这种**地理命名**（`TNG01`=Tanger、`CAS01`=Casablanca、`MAA01`=Marrakech、`BOK01`=某片区），而 golden 实际用 `<项目代号>-<子项目>` 这种**项目命名**（`EJA02-MRJ02`、`BRD02-HCA02`、`JAD-MAR`）。原因是 xlsx 是赛方发的**通用字段规范**，golden 是**特定工程落地的实例**。两者结构相似（段数一致），但段的**语义**不同。

> **对开发的含义**：CODE 提取不能只认 xlsx 的 `TRAN/DIS/USER/POT` 前缀，也不能只认 golden 的 `CDI/CTR/CHA/IAM`——**两套都要兼容**，因为未来输入的 CAD 可能按任一套命名。

---

## 五、与当前代码/配置的缺口

### 1. CODE 提取白名单缺口（`cad2gis/utils.py`）

当前 `DEFAULT_CODE_PREFIXES = (PBO, PB0, PM, BPE, BPI, PTO, CDI, BAT)`：

| 前缀 | 当前是否在白名单 | 来源 |
|---|---|---|
| `PBO` / `BPE` / `CDI` / `BAT` | ✅ | golden + xlsx 都有 |
| `CRA` / `CDR` / `CTR`（CABLE 全类型） | ❌ | golden 实测 |
| `TRAN` / `DIS` / `USER`（xlsx 规范） | ❌ | xlsx 填写规范 |
| `UNF` / `INF`（INFRASTRUCTURE） | ❌ | golden 实测 |
| `IAM` / `IMB` / `CHA` / `FAC` / `NI` / `INW`（PTECH） | ❌ | golden 实测 |
| `POT`（PTECH 电杆） | ❌ | xlsx 填写规范 |

### 2. 正则结构缺口

`build_code_regex` 只认「前缀紧跟数字」（`前缀-?\d+`）。golden 长码 `CDI-UNF-EJA02-MRJ02-02-2020` 前缀后跟多段字母，实测返回 `None`。且 `BAT` 在中段、前导段含数字（`EJA02`），当前 `[A-Za-z]+` 不含数字也会匹配失败。

### 3. 字段填表率缺口

8 层字段中，外键字段（`ORIGINE`/`EXTREMITE`/`REF_PM`/`REF_NRO`/`CODE_INFRA`/`BPE_CODE`/`CODE_PTC`/`CABLE_AMONT`）在 golden 里大量为空——源 CAD 不画这些关联关系。这是 3078/3835 验证错误的主因，属**数据约束**而非算法缺陷。

---

## 六、行动项（按优先级）

1. **CODE 白名单双体系化**：在 `DEFAULT_CODE_PREFIXES` 补入 golden 前缀（`CRA`/`CDR`/`CTR`/`UNF`/`IAM`/`IMB`/`CHA`/`FAC`/`NI`/`INW`）+ xlsx 前缀（`TRAN`/`DIS`/`USER`/`POT`）。
2. **正则放宽**：`build_code_regex` 支持「前缀 + 多段字母/数字 + 末段数字」的长码，覆盖 `CDI-UNF-EJA02-MRJ02-02-2020`、`BPE-BRD02-HCA02-T3-01`、`EJA02-MRJ02-BAT-00258`。
3. **外键字段校验落地**：把第三节的跨层外键关系表转成 `design_checker` 的校验规则（ORIGINE/EXTREMITE/REF_PM/BPE_CODE 的引用完整性），量化赛题 3「关键风险准确率」。
4. **TYPE 前缀↔CODE 前缀一致性校验**：BOITE 层 `TYPE`(PBO/BPE) 与 CODE 前缀 100% 一致，可作为低成本正确率校验点。

---

## 七、相关文档

- `code_naming_golden_analysis.md` — 本文第四节的数据源头（逐层 CODE 全量统计 + 法语缩写表）
- `docs/references/八个图层分析/*.docx` — GIS 组长字段级拆解（本文第三节字段清单来源）
- `data/reference/field_specs/图层表字段说明和数据校验规则.xlsx` — 字段定义权威（O/C/N 必填 + 校验规则）
