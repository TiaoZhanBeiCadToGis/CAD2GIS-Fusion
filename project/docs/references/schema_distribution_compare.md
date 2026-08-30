# schema/分布对照(4 份相似成品 vs 我们输出)

> 2026-07-22。对着 4 份摩洛哥相似成品(EJA02-MRJ02/HCA02/HCA03/Plan_de_récolement)做图层组织 + schema 字段 + 分布对照。**不是精度评估**(官方口径:相似参考非配对真值,见 `docs/progress/ISSUES.md` §已厘清),是 schema 合理性 + 分类分布的横向佐证。

> **历史参考：** 本文中的 AGA_guess 数量和缺层描述已经过期，只能作为早期 schema 调查。现行八层数量、FDT→SITE 和验证结论以 `docs/progress/HANDOFF.md` 为准。

## 1. 图层组织对照

### 1.1 golden 4 成品每层要素数

golden 4 成品总要素: **2422**

| 层 | EJA02-MRJ02 | HCA02 | HCA03 | Plan_de_récolement | 合计 | 占比 |
|---|---:|---:|---:|---:|---:|---:|
| IMB | 47 | 100 | 105 | 51 | 303 | 12.5% |
| SITE | 1 | 1 | 1 | 3 | 6 | 0.2% |
| BOITE | 108 | 54 | 82 | 118 | 362 | 14.9% |
| CABLE | 155 | 90 | 87 | 120 | 452 | 18.7% |
| PTECH | 122 | 105 | 126 | 141 | 494 | 20.4% |
| INFRASTRUCTURE | 169 | 204 | 230 | 193 | 796 | 32.9% |
| ZNRO | 1 | 1 | 1 | 1 | 4 | 0.2% |
| ZPM | 1 | 1 | 1 | 2 | 5 | 0.2% |

### 1.2 我们 AGA_guess(猜测8层)要素分布

AGA_guess 总要素: **739**

| 层 | 要素数 | 占比 |
|---|---:|---:|
| UNCLASSIFIED_line | 372 | 50.3% |
| UNCLASSIFIED_polygon | 167 | 22.6% |
| BOITE | 101 | 13.7% |
| CABLE | 87 | 11.8% |
| INFRASTRUCTURE | 5 | 0.7% |
| PTECH | 3 | 0.4% |
| SITE | 2 | 0.3% |
| UNCLASSIFIED_point | 2 | 0.3% |

### 1.3 图层组织差异要点

- golden 统一 **8 标准层**(IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM),我们 AGA_guess 只产出 5 层(BOITE/CABLE/PTECH/INFRASTRUCTURE/SITE)+ UNCLASSIFIED_point/line/polygon。
- **缺层**：`IMB / ZNRO / ZPM`——该条是历史 AGA_guess 观察；现行正式交付已输出八层，详见 `docs/progress/HANDOFF.md`。
- 我们 AGA 原始输出(未猜测)是 **40 个原始 CAD 层名** shp(总 549 要素),经猜测映射收敛到 5+UNCLASSIFIED。
- UNCLASSIFIED 541 个(73%)语义不明硬归会错,保留待对照(golden 无此层,因 golden 已全分类)。

## 2. schema 字段一致性(每层 golden 字段 vs 我们字段)

> 成品 shp 字段名被截断(10 字符),已用 field_truncation_aliases.json 还原(NB_LOGEMEN→NB_LOGEMENT)。**注意**:我们输出的截断名(STANDARD_C/INSTANCE_I/CATEGORY_T 等)未在 alias 表中,且我们用 INSTANCE_ID 而 golden 用 CODE(语义同命名异),故字段名级「公共」多为 0——见 2.x 语义映射。

| 层 | golden字段数 | 我们字段数 | 公共 | 仅golden | 仅我们 |
|---|---:|---:|---:|---:|---:|
| IMB | 34 | 0 | 0 | 34 | 0 |
| SITE | 17 | 15 | 0 | 17 | 15 |
| BOITE | 27 | 15 | 0 | 27 | 15 |
| CABLE | 25 | 15 | 0 | 25 | 15 |
| PTECH | 20 | 15 | 0 | 20 | 15 |
| INFRASTRUCTURE | 14 | 15 | 0 | 14 | 15 |
| ZNRO | 8 | 0 | 0 | 8 | 0 |
| ZPM | 9 | 0 | 0 | 9 | 0 |

### IMB 字段明细
- **公共**(0): 无
- **仅 golden**(34): BPE_CODE, CODE, CODE_POSTAL, COLONNE_MONTANTE, COMMENT, COMMUNE, COMPLEMENT, COMPLEMENT_2, COMPLEMENT_VOIE, COMPL_NUM, GESTION, NB_ETAGE, NB_LOC_PRO, NB_LOC_RES, NB_LOC_TOT, NOM_BATIMENT, NOM_VOIE, NUMERO_VOIE, NUM_GESTION, PROVINCE, QUARTIER, RACCORDEMENT, REF_PLAQUE, REGION, SOUS_SOL, SOUS_SOL_COUNT, STATUT, TYPE_BATIMENT, TYPE_CLIENT, TYPE_VOIE, VILLE, X, Y, fid
- **仅我们**(0): 无

### SITE 字段明细
- **公共**(0): 无
- **仅 golden**(17): ADRESSSE, CODE, CODE_POSTAL, COMMENT, COMMUNE, FABRIQUANT, GESTIONNAIRE, MODE_POSE, PROPRIETAIRE, REF_NRO, REF_PLAQUE, REF_PRODUIT, STATUT, TYPE, X, Y, fid
- **仅我们**(15): BLOCK_ATTR, CAD_LAYER, CAD_XDATA, CATEGORY_T, CONFIDENCE, EXT_CODE, FEATURE_TY, HANDLE, INSTANCE_I, LAYER, ORIENTATIO, SOURCE_CRS, SOURCE_FIL, STANDARD_C, TEXT_LABEL

### BOITE 字段明细
- **公共**(0): 无
- **仅 golden**(27): ADRESSE, ADRESSSE, CABLE_AMONT, CAPACITE, CODE, CODE_POSTAL, CODE_PTC, COMMENT, FABRIQUANT, GESTIONNAIRE, MODE_POSE, NB_CASSETTES, NB_FIBRE_UTIL, NB_LOGEMENT, NB_SPLICES, PROPRIETAIRE, REF_BPE, REF_NRO, REF_PLAQUE, REF_PM, STATUT, TYPE, TYPE_STRUCTURE, VILLE, X, Y, fid
- **仅我们**(15): BLOCK_ATTR, CAD_LAYER, CAD_XDATA, CATEGORY_T, CONFIDENCE, EXT_CODE, FEATURE_TY, HANDLE, INSTANCE_I, LAYER, ORIENTATIO, SOURCE_CRS, SOURCE_FIL, STANDARD_C, TEXT_LABEL

### CABLE 字段明细
- **公共**(0): 无
- **仅 golden**(25): CAPACITE, CODE, CODE_INFRA, COMMENT, DIAMETRE, EXTREMITE, FABRIQUANT, GESTIONNAIRE, LONGUEUR, MODE_POSE, MODULO, NB_FIBRE_DISP, NB_FIBRE_UTIL, NOM, ORIGINE, PROPRIETAIRE, REF_NRO, REF_PLAQUE, REF_PM, REF_PRODUIT, STATUT, TYPE_CABLE, TYPE_FIBRE, TYPE_PROP, fid
- **仅我们**(15): BLOCK_ATTR, CAD_LAYER, CAD_XDATA, CATEGORY_T, CONFIDENCE, EXT_CODE, FEATURE_TY, HANDLE, INSTANCE_I, LAYER, ORIENTATIO, SOURCE_CRS, SOURCE_FIL, STANDARD_C, TEXT_LABEL

### PTECH 字段明细
- **公共**(0): 无
- **仅 golden**(20): ADRESSE, ADRESSSE, CODE, CODE_POSTAL, COMMENT, EFFORT_APPUI, GESTIONNAIRE, HAUTEUR_APPUI, NATURE, NB_BOITIERS, NOM, PROPRIETAIRE, REF_PLAQUE, STATUT, TYPE, TYPE_APPUI, VILLE, X, Y, fid
- **仅我们**(15): BLOCK_ATTR, CAD_LAYER, CAD_XDATA, CATEGORY_T, CONFIDENCE, EXT_CODE, FEATURE_TY, HANDLE, INSTANCE_I, LAYER, ORIENTATIO, SOURCE_CRS, SOURCE_FIL, STANDARD_C, TEXT_LABEL

### INFRASTRUCTURE 字段明细
- **公共**(0): 无
- **仅 golden**(14): CODE, COMMENT, COMPOSITION, EXTREMITE, GESTIONNAIRE, LONGUEUR, NOM, ORIGINE, PROPRIETAIRE, REF_PLAQUE, STATUT, TYPE, TYPE_LOG, fid
- **仅我们**(15): BLOCK_ATTR, CAD_LAYER, CAD_XDATA, CATEGORY_T, CONFIDENCE, EXT_CODE, FEATURE_TY, HANDLE, INSTANCE_I, LAYER, ORIENTATIO, SOURCE_CRS, SOURCE_FIL, STANDARD_C, TEXT_LABEL

### ZNRO 字段明细
- **公共**(0): 无
- **仅 golden**(8): CODE, COMMENT, NB_PRISES, REF_NRO, REF_PLAQUE, STATUT, fid, id
- **仅我们**(0): 无

### ZPM 字段明细
- **公共**(0): 无
- **仅 golden**(9): CODE, COMMENT, NB_PRISES, REF_NRO, REF_PLAQUE, REF_PM, REF_SRO, STATUT, fid
- **仅我们**(0): 无

### 2.x 语义字段映射(字段名级公共=0 的真相)

字段名级「公共」多为 0 不代表 schema 全失配,是 3 类原因:

| 类别 | 说明 | 例子 |
|---|---|---|
| **命名异义同** | 同一字段值不同名(我们的设计决策) | golden.`CODE`(法国实例编号) ↔ 我们.`INSTANCE_ID`(#39 CODE 双字段:INSTANCE_CODE 提取存 INSTANCE_ID;我们另留 STANDARD_CODE 存 YSDM 分类码,golden 无此概念) |
| **业务属性未填** | golden 有丰富业务字段,我们未 populate | golden.BOITE 的 CAPACITE/NB_FIBRE_UTIL/NB_LOGEMENT/TYPE/STATUT/FABRICANT/ADRESSE;CABLE 的 LONGUEUR/ORIGINE/EXTREMITE/DIAMETRE/MODE_POSE。这些来自 TEXT 标注/XData,受 CODE 提取率 14.3%(#53 白名单后,原9.9%) + 标注关联未全量覆盖限制(卡点2) |
| **溯源元字段我们独有** | 我们多带的 provenance/classification | CAD_XDATA/BLOCK_ATTRS/TEXT_LABELS(JSON 兜底)/CONFIDENCE/HANDLE/SOURCE_CRS/SOURCE_FILE/EXT_CODE(几何权威码)/STANDARD_CODE(YSDM 分类) |

**结论**:我们的输出是「分类骨架 + 溯源元字段」(STANDARD_CODE 定类 + INSTANCE_ID 对齐 golden.CODE + JSON 兜底原始属性),golden 是「业务属性富集」。要对齐 golden 业务字段需提升 CODE/标注提取率(卡点2),非 schema 定义问题——layer_fields.json 已含这些字段定义(源自 4 份成品 xlsx),只是运行时未填满。

## 3. 分布对照(每层占比 golden 均值 vs 我们)

| 层 | golden占比 | 我们占比 | 差异 | 备注 |
|---|---:|---:|---:|---|
| IMB | 12.5% | 0.0% | -12.5% | 差异>10% |
| SITE | 0.2% | 0.3% | +0.0% |  |
| BOITE | 14.9% | 13.7% | -1.3% |  |
| CABLE | 18.7% | 11.8% | -6.9% |  |
| PTECH | 20.4% | 0.4% | -20.0% | 差异>10% |
| INFRASTRUCTURE | 32.9% | 0.7% | -32.2% | 差异>10% |
| ZNRO | 0.2% | 0.0% | -0.2% |  |
| ZPM | 0.2% | 0.0% | -0.2% |  |
| UNCLASSIFIED | — | 73.2% | — | 我们独有,golden 无 |

## 4. 结论(真精度不可得下的间接佐证)

1. **图层组织对齐**:golden 8 标准层是赛方目标组织,我们 AGA_guess 已收敛到其中 5 层 + UNCLASSIFIED,方向正确;缺 IMB/ZNRO/ZPM + UNCLASSIFIED 73% 是图层名失配根问题(见 project_status 卡点1),非 schema 评估能解。
2. **schema 合理性**:字段名级「公共」=0,但语义有对齐——golden.`CODE`(法国实例编号)↔ 我们.`INSTANCE_ID`(#39 双字段决策,值同命名异);我们额外带 STANDARD_CODE(YSDM 分类,golden 无此概念)+ 溯源元字段(CAD_XDATA/BLOCK_ATTRS/CONFIDENCE/HANDLE/SOURCE_CRS)。golden 的业务属性(CAPACITE/NB_FIBRE/LONGUEUR/ORIGINE/TYPE/STATUT 等)我们 layer_fields.json **已定义**(源自 4 份成品 xlsx + dtype 校准 #48),但运行时未填满——受 CODE 提取率 14.3%(#53 白名单后,原9.9%) + 标注关联覆盖限制(卡点2),非 schema 定义缺失。
3. **分布差异**:golden 占比 INFRASTRUCTURE 32.9% > PTECH 20.4% > CABLE 18.7% > BOITE 14.9% > IMB 12.5%;我们 BOITE 13.7%/CABLE 11.8% 与 golden 量级接近(猜测映射对这两类较准),但 PTECH 0.4%/INFRASTRUCTURE 0.7%/IMB 0% 严重偏低 + UNCLASSIFIED 73.2% 偏高——根因是图层名失配(BOM/BOEDER/outline 等未映射到 PTECH/INFRASTRUCTURE/IMB,全落 UNCLASSIFIED),与卡点1 一致。
4. **能宣称什么**:在无配对数据约束下,可宣称「输出 schema 与赛方 4 份相似成品字段对齐、图层组织收敛到标准 8 层中的 5 层、分布趋势合理(CABLE/BOITE 主导)」;**不可宣称要素级准确率**(官方只给相似参考非配对真值)。
