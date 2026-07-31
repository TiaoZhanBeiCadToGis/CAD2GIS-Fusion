# 比赛数据规范 xlsx 解析与使用指南

> 来源：`data/reference/field_specs/` 目录下的 xlsx 文件
> 生成日期：2026-07-16

---

## 1. 文件清单与内容概览

| 文件 | 核心内容 | 对项目价值 |
|------|---------|-----------|
| **图层表字段说明和数据校验规则.xlsx** | 8个GIS图层的完整字段定义 + 7大类校验规则 | **最高**：定义了GIS输出的字段命名和校验逻辑 |
| EJA01-MRJ01_Plan_de_Baie.xlsx | 光配架面板信息 | 低：工程辅助文档 |
| EJA01-MRJ01_Synoptique.xlsx | 光缆拓扑概览图 | 低：图表为主 |
| EJA01-MRJ01_Plans_de_Boite.xlsx | 51个光箱(BPE/PBO)的端口接线详表 | 中：光箱属性参考 |
| EJA01-MRJ01_Routes_Optiques.xlsx | 光纤路由表(PM→BPE→PBO→ABONNE) | 中：拓扑关系参考 |

**EJA01-MRJ02/ 下的4个文件与MRJ01结构相同，只是不同项目区域的数据。**

---

## 2. 核心文件详解：图层表字段说明和数据校验规则.xlsx

该文件包含9个Sheet：

| Sheet名 | 内容 | 说明 |
|---------|------|------|
| **校验规则** | 7大类39条校验规则 | design_checker.py的需求文档 |
| **IMB** | 建筑图层 31个字段定义 | 点图层 |
| **SITE** | 技术站点 16个字段定义 | 点图层 |
| **BOITE** | 光箱 25个字段定义 | 点图层 |
| **CABLE** | 光缆 24个字段定义 | 线图层 |
| **PTECH** | 技术点(杆井) 18个字段定义 | 点图层 |
| **INFRASTRUCTURE** | 管道 13个字段定义 | 线图层 |
| **ZNRO** | OLT覆盖区 6个字段定义 | 面图层 |
| **ZPM** | PM覆盖区 7个字段定义 | 面图层 |

---

## 3. 8个GIS图层体系

这是比赛数据集的**标准GIS输出结构**，每个图层对应一个Shapefile/GeoJSON：

```
┌──────────────────────────────────────────────────────────────┐
│  点图层 (4个)                                                 │
│  ├── IMB           建筑地址/入户点      ~31个属性字段          │
│  ├── SITE          技术站点(PM/OLT)     ~16个属性字段          │
│  ├── BOITE         光箱(BPE/PBO/PBI)    ~25个属性字段          │
│  └── PTECH         技术点(电杆/人井)     ~18个属性字段          │
├──────────────────────────────────────────────────────────────┤
│  线图层 (2个)                                                 │
│  ├── CABLE         光缆段             ~24个属性字段           │
│  └── INFRASTRUCTURE 管道/杆路          ~13个属性字段           │
├──────────────────────────────────────────────────────────────┤
│  面图层 (2个)                                                 │
│  ├── ZNRO          OLT/NRO覆盖范围     ~6个属性字段            │
│  └── ZPM           PM/SRO覆盖范围      ~7个属性字段            │
└──────────────────────────────────────────────────────────────┘
```

### 图层间关联关系

```
ZNRO (OLT覆盖区)
 └── SITE (PM站点, TYPE=PM, SITE.CODE = ZPM.CODE)
      └── ZPM (PM覆盖区, ZPM.CODE = SITE.CODE)
           ├── BOITE (光箱, BOITE.REF_PM = SITE.CODE)
           │    ├── TYPE=BPE  分光器
           │    ├── TYPE=PBO  终端盒
           │    └── TYPE=BPI  中间盒
           └── CABLE (光缆, CABLE.REF_PM = SITE.CODE)
                ├── TYPE_CABLE=DISTRIBUTION 分配光缆
                ├── ORIGINE → BOITE.CODE 或 SITE.CODE
                └── EXTREMITE → BOITE.CODE 或 SITE.CODE

IMB (建筑地址, IMB.BPE_CODE → BOITE.CODE)
PTECH (杆井, CODE格式: POT-/CHA-)
INFRASTRUCTURE (管道, ORIGINE/EXTREMITE → PTECH.CODE)
```

---

## 4. 各图层关键字段速查

### 4.1 每个图层都有的通用字段

| 字段 | 含义 | 必填 | 说明 |
|------|------|------|------|
| CODE | 唯一编码 | O | 各图层CODE格式不同，不可重复 |
| REF_PLAQUE | 归属面板编码 | O | 城市缩写-区域名 |
| STATUT | 部署状态 | O | DEPLOYE等（枚举l_statut） |
| COMMENT | 备注 | C | 条件必填 |
| X, Y | WGS84坐标 | O | 点图层自动计算 |

### 4.2 各图层特有字段

**SITE特有：** TYPE(PM/NRO), FABRIQUANT, REF_PRODUIT, MODE_POSE
**BOITE特有：** TYPE(BPE/PBO/PBI), CAPACITE, NB_FIBRE_UTIL, CABLE_AMONT, REF_PM
**CABLE特有：** ORIGINE, EXTREMITE, TYPE_CABLE, CAPACITE(芯数), LONGUEUR, MODE_POSE
**PTECH特有：** TYPE(POTEAU/CHAMBRE), NATURE, HAUTEUR_APPUI, EFFORT_APPUI
**INFRASTRUCTURE特有：** COMPOSITION, TYPE, TYPE_LOG, LONGUEUR
**ZNRO特有：** REF_NRO, NB_PRISES
**ZPM特有：** REF_SRO, NB_PRISES
**IMB特有：** REGION, PROVINCE, VILLE, COMMUNE, NB_ETAGE, COL_MONTANTE, SOUS_SOL, BPE_CODE

### 4.3 CODE编码格式

| 图层 | 格式 | 示例 |
|------|------|------|
| IMB | `<城市缩写>-<区域缩写>-BAT-<序号>` | CAS01-MAA01-BAT-00001 |
| SITE | `<城市缩写>-<区域缩写>-<序号>` | TNG01-BOK01 |
| BOITE | `BPE-/PBO-/BPI-<城市缩写>-<区域>-<序号>` | BPE-TNG01-BOK01-025 |
| CABLE | `CDI-UNF-<PMParent>-<Tiroir>-<Cable>-<Increment>` | CDI-UNF-TNG01-BOK01-01-001 |
| PTECH | `POT-/CHA-<运营商>-<序号>` | IAM-POT-00001 |
| INFRASTRUCTURE | `UNF-INF-<序号>` | UNF-INF-123456 |
| ZNRO | 同SITE格式 | TNG01-BOK01 |
| ZPM | 同SITE格式 | TNG01-BOK01 |

---

## 5. 7大类校验规则详解

### 规则1：文件完整性 (1.10)

检查shape目录下是否包含全部8个图层文件。

**项目实现：** `DesignChecker._check_layer_completeness()`

### 规则2：坐标系一致性 (2.00)

QGIS文件和待检查图层的坐标系必须一致。

**项目实现：** `DesignChecker._check_coordinate_consistency()`

### 规则3：空图层 (3.00)

每个图层必须至少有一条数据。

**项目实现：** `DesignChecker._check_empty_layers()`

### 规则4：图层字段检查 (4.10-4.16)

- 标绿字段（required=O）值不能为空
- 同一图层内CODE字段不能重复
- 字段名超过10个字符时取前10个字符匹配

**项目实现：** `DesignChecker._check_fields()`，读取 `config/layer_fields.json` 中的 required 列表

### 规则5：孤立性检查 (5.10-5.40) — 最复杂

| 编号 | 检查内容 | 关联逻辑 |
|------|---------|---------|
| 5.10 | SITE(PM) ↔ ZPM | SITE.CODE = ZPM.CODE 双向对应 |
| 5.20 | SITE(PM) ↔ BOITE(PBO) | BOITE.REF_PM = SITE.CODE |
| 5.30 | SITE(PM) ↔ CABLE(DISTRIBUTION) | CABLE.REF_PM = SITE.CODE |
| 5.40 | CABLE端点 ↔ BOITE/SITE | ORIGINE/EXTREMITE → BOITE.CODE或SITE.CODE |

**项目实现：** `DesignChecker._check_isolation()`

### 规则6：几何检测 (6.10-6.60) — 技术难度最高

| 编号 | 检查内容 | 方法 |
|------|---------|------|
| 6.10-6.20 | ZNRO/ZPM多边形不重叠 | `geom.intersects(other) and not geom.touches(other)` |
| 6.30 | SITE(PM)必须在对应ZPM范围内 | `zpm_geom.contains(site_point)` |
| 6.40 | PBO必须在归属ZPM范围内 | `zpm_geom.contains(pbo_point)` |
| 6.50 | CABLE折点必须在归属ZPM范围内 | 逐点检查 |
| 6.60 | CABLE端点必须与BOITE坐标重合 | 端点距离<容差 |

**项目实现：** `DesignChecker._check_geometry()`

### 规则7：数据检测 (7.10-7.20) — 业务逻辑约束

| 编号 | 检查内容 | 逻辑 |
|------|---------|------|
| 7.10 | PBO覆盖数≤容量 | BOITE.NB_FIBRE_UTIL ≤ BOITE.CAPACITE |
| 7.20 | PM范围内PBO端口和≤光缆芯数和 | Σ(PBO.CAPACITE) ≤ Σ(CABLE.CAPACITE) |

**项目实现：** `DesignChecker._check_data_logic()`

---

## 6. 辅助文件详解

### 6.1 Plans_de_Boite.xlsx

每个Sheet是一个光箱的接线详表，包含：
- Reference PM: 归属PM站点编码
- Reference PTECH: 安装技术点编码
- 端口分配表：入纤→熔接→出纤

**项目使用：** 当CAD图纸中有光箱INSERT块时，此文件提供属性填充参考。

### 6.2 Routes_Optiques.xlsx

光纤路由表，每行一条光纤路径：
- PM → Tiroir(配线架槽位) → BPE(分光器) → CAS(熔接点) → PBO(终端盒) → ABONNE(用户)

**项目使用：** 验证CABLE的ORIGINE/EXTREMITE关联是否正确，是拓扑构建的参考数据。

---

## 7. 对项目各模块的影响

### 7.1 layer_mapping.csv → 必须按8图层体系映射

原来的 PT/LN/PL 太粗，已更新为 IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM。

### 7.2 config/layer_fields.json → 新建

结构化存储8个图层的完整字段定义，供以下模块使用：
- `output_writer.py`：按图层选择字段模板输出
- `design_checker.py`：字段检查的必填字段列表
- `annotation_processor.py`：标注分类时匹配目标字段

### 7.3 design_checker.py → 新建

7大类校验规则已实现，是"子赛题3：设计检查"的核心模块。

### 7.4 output_writer.py → 需要扩展

当前 `to_geojson_properties()` 输出通用字段，需要按图层类型选择对应字段集：
- 从 layer_fields.json 读取各图层的字段定义
- 根据图元的 gis_layer_type 字段选择模板
- 将 CAD 属性映射到对应的 GIS 字段名

### 7.5 input_parser.py → 需要适配

CAD图层名到GIS图层的映射需要覆盖这8个标准图层。如果CAD图层名是中文(如"基站")，通过 layer_mapping.csv 映射到标准图层(如"SITE")。

---

## 8. 项目持续使用方式

### 8.1 开发阶段：作为需求文档

```
config/layer_fields.json ← 读取 → output_writer.py（输出字段定义）
                          ← 读取 → design_checker.py（字段校验列表）
                          ← 读取 → 前端展示（字段说明）
```

每当需要知道"这个图层该输出哪些字段、哪个必填、格式是什么"，查 layer_fields.json。

### 8.2 测试阶段：作为验证基准

```
设计合理性检查 = design_checker.py 的 7 类校验规则
                ↕
xlsx校验规则Sheet = 验收标准
```

比赛评审可能用xlsx中的规则逐项检查，我们的 design_checker.py 必须覆盖所有规则。

### 8.3 迭代阶段：映射表扩充

拿到新的CAD图纸后：
1. 提取图层名清单
2. 对照 xlsx 中的8图层体系，确定每个CAD图层对应哪个GIS图层
3. 在 layer_mapping.csv 中新增映射行
4. 运行 design_checker.py 验证输出是否符合规范

### 8.4 数据补全：辅助xlsx提供参考值

Plans_de_Boite.xlsx 和 Routes_Optiques.xlsx 提供了光箱属性和光缆路由的**真实数据样本**。当规则引擎无法从CAD图纸中提取某个字段值时，可以参考这些样本：
- 光箱的 CAPACITE 常见值：144, 72, 48, 24, 12
- MODE_POSE 常见值：Façade, Chambre, Aerien
- TYPE_CABLE 常见值：DISTRIBUTION
- 光缆 DIAMETRE 常见值：8

---

## 9. 关键提醒

1. **坐标系：** xlsx规定所有X/Y坐标使用 **WGS84(EPSG:4326)**，而我们的项目默认配置是CGCS2000(EPSG:4547)。output_writer.py 输出前需要确认是否需要转换。

2. **字段名截断：** xlsx中提到"超出10个字符的字段名取前10个字符匹配校验"。这意味着Shapefile格式（dbf字段名限10字符）中的长字段名会被截断，校验时需要兼容处理。

3. **CODE唯一性：** 每个图层内CODE不能重复，但不同图层间CODE可以相同（如SITE.CODE和ZPM.CODE可以相同，因为它们是1:1对应关系）。

4. **French术语映射：** 比赛数据使用法语术语（BOITE=光箱, PTECH=杆井, CHAMBRE=人井, POTEAU=电杆），我们的代码和文档需要同时保留中法对照。
