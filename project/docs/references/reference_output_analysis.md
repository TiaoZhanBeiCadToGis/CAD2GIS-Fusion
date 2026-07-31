# 赛方 GIS 成品图纸解读报告

> 基于 `data/reference/`(golden 成品 + field_specs 字段说明)实测,2026-07-21。
> 4 份摩洛哥 FTTH 成品 GIS + 2 份 CAD 输入(印尼/摩洛哥,在 `data/cad_input/`)。
> 本报告是评估基准(Ground Truth)的来源,也是 layer_fields.json / CODE 体系 / 坐标系决策的依据。

## 0. 文件清单

| 角色 | 目录 | 文件 |
|---|---|---|
| CAD 输入 | `data/cad_input/` | 印尼 `APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg`、摩洛哥 `AGA-Al Baraka TR2-含坐标系.dwg` |
| GIS 成品(标准答案) | `data/reference/golden/` | EJA01(`Plan_de_récolement`)、EJA02-MRJ02、HCA02、HCA03 |
| 字段说明 | `data/reference/field_specs/` | `图层表字段说明和数据校验规则.xlsx` 等 |

CAD 输入为 `.dwg`,ezdxf 读不了二进制 DWG;经 ODA File Converter 转 DXF 后可解析(见第10节)。下文分析基于 4 份 GIS 成品(Shapefile)。

## 1. 坐标系实测(关键修正)

用户初始说明:摩洛哥 EPSG:26191/26192。**实测全部不符**——4 份成品的 `.prj` 一致声明 `GCS_WGS_1984 + Degree`,即 EPSG:4326 经纬度,坐标值(摩洛哥 El Jadida x≈-8.53 y≈33.22)印证。

| 成品 | .prj 实测 |
|---|---|
| EJA01 / EJA02 / HCA02 / HCA03 | 全部 EPSG:4326(WGS84 经纬度) |

结论:4 份摩洛哥成品统一用 4326,无 26191/26192。坐标透传决策成立且无冲突(同 CRS)。26191/26192 若存在于原始 CAD 输入,属输入侧问题,按"沿用官方坐标系"原则透传不重投影。

## 2. 8 层记录数矩阵

4 份成品均为标准 8 层(EJA01 多一个 0 记录空壳 `_IMB`),合计约 2422 要素。

| 图层 | 几何 | EJA01 | EJA02 | HCA02 | HCA03 |
|---|---|---|---|---|---|
| IMB | Point | 51 | 47 | 100 | 105 |
| SITE | Point | 3 | 1 | 1 | 1 |
| BOITE | Point | 118 | 108 | 54 | 82 |
| PTECH | Point | 141 | 122 | 105 | 126 |
| CABLE | Line | 120 | 155 | 90 | 87 |
| INFRASTRUCTURE | Line | 193 | 169 | 204 | 230 |
| ZNRO | Polygon | 1 | 1 | 1 | 1 |
| ZPM | Polygon | 2 | 1 | 1 | 1 |

项目 `layer_mapping.csv` 的 gis_layer_type 设计与成品 8 层完全吻合,无需改。

## 3. 字段一致性(schema 跨工程稳定)

4 份字段集合高度一致,`layer_fields.json` 可跨工程复用。差异极小:

| 图层 | 共有字段 | 差异(仅命名/拼写) |
|---|---|---|
| IMB | 29 | `COMPLEMEN`(EJA)vs `COMPL_NUM`(HCA) |
| SITE | 16 | `fid`(EJA)vs `id`(HCA) |
| BOITE | 24 | `ADRESSSE`(EJA 拼错)vs `ADRESSE`(HCA 正确) |
| PTECH | 17 | 同上 ADRESSSE 拼写 |
| CABLE | 24 | fid vs id |
| INFRASTRUCTURE | 13 | fid vs id |
| ZNRO | 6 | fid vs id |
| ZPM | 6 | `REF_PM`(EJA01 笔误)vs `REF_SRO`(其余3份正确) |

关键证据:ZPM 字段 4 份里 3 份用 `REF_SRO`,仅 EJA01 笔误成 `REF_PM`。项目已做 REF_PM↔REF_SRO 双向兜底(决策#8),实测印证正确。建议 design_checker 同理加 `ADRESSSE↔ADRESSE`、`COMPLEMEN↔COMPL_NUM` 别名。

## 4. CODE 体系实测规律 + 双字段方案

### 4.1 CODE 命名跨工程不统一,但类型前缀稳定

| 图层 | EJA01 | EJA02 | HCA02 | HCA03 | 稳定前缀 |
|---|---|---|---|---|---|
| IMB | JAD-MAR-BAT-0001 | EJA02-MRJ02-BAT-00258 | BRD02-HCA02-BAT-0069 | BRD02-HCA03-BAT-0001 | `BAT-` |
| BOITE | BPE-JAD-MAR-1021 | PBO-EJA02-MRJ02-468 | PBO-BRD02-HCA02-731 | BPE-BRD02-HCA03-T1-01 | `BPE/PBO/BPI/PTO` |
| CABLE | CDI-JAD-MAR-01-0001 | CDI-UNF-EJA02-MRJ02-02-2020 | CDI-UNF-BRD02-HCA02-08-004-16F-0525 | CDI-UNF-BRD02-HCA03-02-002-16F-0325 | `CDI-` |
| PTECH | IAM-CHA-001 | IAM-FAC-468 | NI-UNF-030 | IMB-UNF-094 | `IAM/NI/IMB`(乱) |
| SITE | JAD-MAR1076 | EJA02-MRJ02 | BRD02-HCA02 | BRD02-HCA03 | 工程代号 |

规律:工程代号作前缀(JAD-MAR / EJA02-MRJ02 / BRD02-HCAxx),类型词(BAT/BPE/CDI/IAM)位置不定但都出现。

### 4.2 双字段方案(已确认)

法国 FTTH CODE(实例编号)与中国 YSDM 码(分类码)是两个维度,不冲突,并存:

| 字段 | 来源 | 用途 |
|---|---|---|
| `STANDARD_CODE` | 项目语义映射产出(YSDM 7位) | 学术分类、论文对标 |
| `INSTANCE_CODE` | 从输入 CAD 的 TEXT/块属性提取 | 工程主键、拓扑引用、与赛方成品逐要素比对 |
| `TYPE` | 从 CODE 前缀或码表提取 | 子类型枚举(值域校验) |

### 4.3 类型前缀 → 分类映射(可直接做 rule_engine 匹配维度)

CODE 前缀比图层名更直接的分类信号:

| 前缀 | → 图层 | → YSDM |
|---|---|---|
| `BAT-` | IMB | 4101011 |
| `BPE/PBO/BPI/PTO` | BOITE | 4103011 |
| `CDI-` | CABLE | 4203011 |
| `IAM-`/`NI-`/`IMB-`(PTECH 前缀) | PTECH | 4104011 |
| `UNF-INF-` | INFRASTRUCTURE | 4204011 |

建议 rule_engine 新增 `match_by_code_prefix`,与 layer/xdata/text/geometry 四路并列。INSTANCE_CODE 提取正则(按图层):

```
IMB:           BAT-\d+
BOITE:         (BPE|PBO|BPI|PTO).*
CABLE:         CDI-.*
PTECH:         (IAM|NI|IMB)-.*
INFRASTRUCTURE:UNF-INF-\d+
```

印尼/摩洛哥 CAD 输入编号格式可能不同,待转换器装好后用 2 份输入验证泛化性。

## 5. 字段截断映射表(Shapefile 10 字符限制)

成品 shp 字段名全被截断,项目 `layer_fields.json` 用全名,必须建别名表(14 处):

| 成品(截断) | 全名 | 图层 |
|---|---|---|
| NB_LOGEMEN | NB_LOGEMENT | BOITE |
| NB_FIBRE_U | NB_FIBRE_UTIL | BOITE/CABLE |
| FABRIQUANT | FABRICANT(成品拼错) | BOITE/SITE |
| PROPRIETAI | PROPRIETAIRE | 多层 |
| GESTIONNAI | GESTIONNAIRE | 多层 |
| CODE_POSTA | CODE_POSTAL | 多层 |
| TYPE_STRUC | TYPE_STRUCTURE | BOITE |
| REF_PRODUI | REF_PRODUIT | BOITE/SITE |
| NOM_BATIME | NOM_BATIMENT | IMB |
| RACCORDEME | RACCORDEMENT | IMB |
| COL_MONTAN | COLONNE_MONTANTE | IMB |
| CABLE_AMON | CABLE_AMONT | BOITE |
| HAUTEUR_AP | HAUTEUR_APPUI | PTECH |
| NB_BOITIER | NB_BOITIERS | PTECH |

## 6. 拓扑引用字段(成品用 CODE 主键,非几何端点)

成品靠字段引用 CODE 建立要素间关系,项目 `topology_builder` 现仅做几何端点聚类,需补这些字段:

| 字段 | 所在图层 | 引用目标 |
|---|---|---|
| ORIGINE | CABLE/INFRASTRUCTURE | BOITE.CODE / PTECH.CODE |
| EXTREMITE | CABLE/INFRASTRUCTURE | BOITE.CODE / PTECH.CODE |
| CABLE_AMON | BOITE | CABLE.CODE |
| BPE_CODE | IMB | BOITE.CODE |
| CODE_PTC | BOITE | PTECH.CODE |
| REF_NRO | 多层 | SITE/ZNRO |
| REF_PM | 多层 | ZPM |

## 7. 枚举码表(13 个 csv,值域校验真值来源)

成品自带 `l_*.csv` 码表,直接供 design_checker 值域校验:

| 码表 | 枚举数 | 示例 |
|---|---|---|
| l_cable_type | 5 | TRANSPORT/DISTRIBUTION/RACCORDEMENT/VERTICALITE/COLLECTE |
| l_fibre_type | 14 | G652/G652A/.../G657B3 |
| l_imb_type | 5 | RESIDENTIEL/PROFESSIONNEL/ADMINISTRATION/ENTREPRISE/OPERATEUR |
| l_imb_bat | 22 | IMMEUBLE/VILLA/BATIMENT R+1/.../PYLONE |
| l_ptc_nature | 100+ | A1/.../D5C/J2C/.../PBOI(技术点子类) |
| l_ptc_type | 5 | APPUI/CHAMBRE/ANCRAGE FACADE/IMMEUBLE/AUTRE |
| l_site_type | 6 | NRO/PM/ARMOIRE DE RUE/BATIMENT/LOCAL TECHNIQUE/SHELTER |
| l_statut | 3 | DEPLOYE/EN COURS DE DEPLOIEMENT/EN PROJET |
| l_mode_pose | 5 | SOUTERRAIN/AERIEN/FACADE/IMMEUBLE/COLONNE MONTANTE |
| Type boite | 4 | BPE/PBO/BPI/PTO |

## 8. 对项目模块的影响清单

| # | 模块 | 改动 | 优先级 | 状态 |
|---|---|---|---|---|
| 1 | config | source/target_epsg 透传(null) | 高 | ✅ 已完成 |
| 2 | pipeline | reproject 默认透传(stage4 短路),加 SOURCE_CRS 元字段 | 高 | ✅ 已完成 |
| 3 | output_writer | CRS 透传不硬编码 4326;输出 SOURCE_CRS 元字段 | 高 | ✅ 已完成(坐标部分) |
| 3b | output_writer | INSTANCE_CODE 字段输出(build_gis_feature 从 prim.instance_code 填) | 高 | ✅ 已完成 |
| 4 | rule_engine | 新增 `match_by_code_prefix`(BAT/BPE/CDI/IAM 前缀→分类,R=0.85,插 exact_layer 后) | 高 | ✅ 已完成 |
| 5 | annotation_processor/input_parser | INSTANCE_CODE 提取(INSERT 块属性路径;stage3b 兜底 TEXT CODE) | 高 | ✅ 已完成(INSERT 路径) |
| 6 | topology_builder | 补 ORIGINE/EXTREMITE/CABLE_AMON/BPE_CODE/CODE_PTC 引用字段 | 中 | 延后(依赖 TEXT 预关联+instance_id 提升率 9%) |
| 7 | design_checker | 扩 FIELD_ALIASES(ADRESSSE↔ADRESSE 等)+ l_*.csv 值域校验 | 中 | ✅ 已完成 |
| 8 | layer_fields.json | 校准字段类型(int/float);补截断名别名表 | 中 | ✅ 截断别名done(字段类型延后) |
| 9 | dwg_converter | pipeline 接入 dwg_to_dxf;装 ODA 或 LibreDWG | 高(解锁 CAD 输入) | ✅ 已完成(ODA cmd 修复) |
| 10 | metrics(新) | precision/recall/F1/kappa + 对齐 + schema/分布评估 | 高(评估) | ✅ 框架就位(精度待配对数据) |

## 9. 待办(确认的决策,待代码落地)

- ✅ **坐标透传(已完成 2026-07-21)**:source/target_epsg 默认 null 透传不转换;输出带 SOURCE_CRS 元字段(文件级 GDF crs + 要素级 SOURCE_CRS);reproject 作为显式可选能力保留(`--source-epsg X --target-epsg 4326`)。详见 CHANGELOG #38。注:GeoJSON 格式规范天然默认 WGS84,文件 CRS 标记 4326 是格式行为非代码硬编码,真实 CRS 看 SOURCE_CRS 字段+坐标值;GPKG 能如实声明。
- ✅ **CODE 双字段(已完成 2026-07-21,INSERT 路径)**:STANDARD_CODE(YSDM 分类)+ INSTANCE_CODE(法国编号)双字段并存输出。rule_engine 新增 match_by_code_prefix(R=0.85,插 exact_layer 后,xdata 前),CODE 前缀→分类映射:BAT→IMB/4101011, BPE/PBO/BPI/PTO→BOITE/4103011, CDI→CABLE/4203011, IAM/NI→PTECH/4104011, UNF-INF→INFRASTRUCTURE/4204011。INSERT 块属性 CODE→prim.instance_code→feat.instance_id 全链路打通。**附带修复既有 bug**:input_parser 的 `entity.attribs()`(方法调用)在 ezdxf 新版是 list 属性导致静默失败,INSERT 块属性从没被提取过;改兼容写法。详见 CHANGELOG #39。**延后**:TEXT 标注 CODE 预关联路径(需 stage1/stage2 预 spatial_join,无真实 DWG 无法验证 CODE 是否在 TEXT),stage3b 现有 spatial_join 兜底把 TEXT CODE 写 instance_id;IMB- 前缀有歧义待真实数据定。
- CAD 输入:2 份 .dwg 待装转换器后解析,验证 CODE 提取正则泛化性
- gitignore:`*.shp/*.dwg` 默认不进 git;成品含摩洛哥运营商真实网络数据,公开仓库前确认脱敏

## 10. 真实 DWG 验证发现(2026-07-21,ODA 转换打通后)

DWG 集成完成(`dwg_converter` cmd 参数修复:ODA CLI 顺序 input/output/version/type/recurse/audit/filter,原 cmd filespec 与参数错位致 ODA 静默退出)。印尼+摩洛哥 2 份 DWG 端到端跑通,暴露 3 个真实数据问题:

| 维度 | 印尼(Gorontalo) | 摩洛哥(AGA-Al Baraka TR2) |
|---|---|---|
| 要素数 | 10175 | 739 |
| 映射率 | 98.1% | 99.9% |
| 图层名 | FDT STRUCTURE/FAT SP/NEW POLE/Base Map(印尼 FTTH 命名) | BOM/BOEDER/Slimbox/MICRO CABLE/FAT/FDT |
| CODE 格式 | P001/P057(无连字符短编号) | PBO112/PB01-1(PBO 前缀,部分有连字符) |
| instance_id 提取 | 9/10175(正则漏 P001 无连字符) | 30/739(漏 PBO112 无连字符) |
| standard_code 主体 | 4202012 未分类线 9685(95%) | 4202012 未分类线 463 + 4303013 机房 167 |

**核心发现**:
1. **图层名失配(最大问题)**:两国 DWG 图层名都不是项目预设的 IMB/SITE/BOITE 8 层,layer_mapping 完全失配,95%+ 走几何兜底(未分类线/点)。"映射率 98%/99%"是假象(几何兜底计入),真实分类正确率要对照赛方成品算(metrics 任务)。
2. **赛方做了图层重映射**:摩洛哥 DWG 用 BOM/Slimbox,但 GIS 成品用 IMB/SITE/BOITE——赛方 DWG→GIS 有图层重映射逻辑(BOM→BOITE? Slimbox→箱体?)。项目要 replicate 此映射,但两国 DWG 图层名互不相同,一套规则难覆盖。
3. **CODE 前缀跨工程一致是优势**:摩洛哥 DWG 的 PBO 前缀和成品 BOITE 的 PBO 一致,code_prefix 匹配跨工程鲁棒。但印尼 CODE 是 P001(无 FTTH 前缀),体系不同。
4. **CODE 提取正则泛化不足**:当前正则 `[A-Za-z][\w-]*-\d+[\w-]*` 要求连字符,漏 PBO112/P001 无连字符编号。需扩展(覆盖字母+数字无连字符)。

**待办(真实数据暴露)**:
- ✅ **CODE 提取正则泛化(已完成 2026-07-22)**:input_parser 正则加无连字符分支 `[A-Za-z]{2,4}\d{2,}`(PBO112),摩洛哥 instance_id 提取率 4%→9.1%;P001(1字母)太宽不收,待按图层名限定后扩展
- ✅ **layer_mapping 关键词匹配(已完成 2026-07-22,保守)**:rule_engine 新增 match_by_layer_keyword(CABLE→光缆/POLE→电杆/PIPE→管道,R=0.80,插 code_prefix 后),摩洛哥几何兜底 4202012 从 463→379 降 18%;模糊层(BOM/Slimbox/FDT/FAT)不收待配对验证
- ✅ **metrics 评估模块(已完成 2026-07-22,框架就位)**:`cad2gis/metrics.py` 实现 precision_recall_f1/confusion_matrix/cohen_kappa(宏平均+kappa 标准)+ 两种对齐(align_by_instance_code/align_by_geometry)+ 两种评估模式(evaluate_schema 字段一致性 / evaluate_distribution 分布对比,不配对可做;evaluate_accuracy 精度需配对)。赛方 DWG/成品不配对,真精度评估做不了,但:(1)计算逻辑经 geometry 自评估真实成品验证(51 对齐 precision/kappa=1.0);(2)schema 评估出印尼输出 vs 成品 IMB 仅1公共字段(印证字段差异);(3)分布评估出印尼 9685 几何兜底(4202012)。配对数据来即算真精度。详见 CHANGELOG #41。
- ✅ 设 ODA_CONVERTER 环境变量(已完成 2026-07-22):用户级持久,find_oda 自动找 D:\Tools\ODAFileConverter
- 延后:layer_fields.json 字段类型逐字段校准(工作量大);topology 引用字段 ORIGINE/EXTREMITE(依赖 TEXT 预关联+instance_id 提升率,现 14.3% #53 后,关联策略改进2待定)
- ✅ **CODE 正则白名单(已完成 2026-07-24,#53)**:旧泛正则 `[A-Za-z]{2,4}\d{2,}` + 连字符分支误收 18 个 Distribution 英文假码。改 `utils.build_code_regex` 白名单前缀(PBO/PB0/PM/BPE/BPI/PTO/CDI/BAT,尾段必须前缀+数字防英文单词)+ 可选前导连字符段(`JAD-MAR-BAT-0001` 全匹配),`default_config.yaml` 加 `code_prefixes` 可配(换数据改配置不改代码)。摩洛哥 AGA instance_id 提取率 9.9%→14.3%,假码全清,真 PBO/PB0 76 个全保留;改进2(按前缀选目标类型,让 CODE 挂箱体而非 LINE)待定。见 CHANGELOG #53。
