# 开发进度追踪

> 每次开发会话结束后更新本文档。最新状态在最上方。

---

## 2026-07-21

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 36 | pytest 测试套件 | `tests/`(13文件)+`pytest.ini`+`tests/conftest.py` | 从零建立测试基础设施（旧 `tests/__pycache__` 仅有 2 个 Python 3.9 时代 `.pyc` 残骸，import 自旧包名 `cad2gis_converter` 且 magic 不兼容，不可恢复）。13 测试文件 141 用例覆盖 models/层1-6/标注/拓扑/主动学习/端到端。`conftest.py` 提供 `app_config` 真配置 + CADPrimitive 工厂(`make_point/line/polygon/text`)+ `small_dxf`(ezdxf 动态生成 5 实体，不入库)；**每层建立固定输入输出样例(golden)**。LLM 用注入 `_FakeLLM` 对象 mock 不联网；active_learning `update` 在 tmp_path 拷贝配置上验证 apply/dry_run/去重。`pytest.ini` 设 `pythonpath=.`+`testpaths=tests`+抑制 shapefile launder warning | ✅ 141 passed in 3.29s |
| 37 | 断线合并 bug 修复 | `cad2gis/preprocessor.py` | `_merge_linestrings` 的 MultiLineString 分支原直接 `return list(merged.geoms)` 未调 linemerge，致端点相接两段不合并（与 #22 "unary_union+linemerge" 意图不符）。修复：该分支增加 linemerge 尝试，同向连续段合并成单条 | ✅ `test_merges_connected_segments` 验证 2 段→1 条 |

### 关键决策记录

17. **测试驱动发现并修复 merge_broken_lines bug**：写 `test_merges_connected_segments` 时发现端点相接两段经 `unary_union` 返回 MultiLineString，而 `_merge_linestrings` MultiLineString 分支未调 linemerge（仅 GeometryCollection 分支调），断线连接对端点相接段不生效。修复该分支（#37）。这是测试套件首个副产物——护栏先于功能扩展。
18. **断言以 target_code 数值为准**：`default_rules.json` 的 `target_name`（建筑物/接头盒/光交箱）与 `standard_categories` 的 `name`（机房/箱体）对同码命名不一致，测试断言统一用 `target_code` 数值（4101011/4303013 等），不硬断言 name 字符串，避免命名漂移误红。
19. **小 DXF 动态生成而非入库**：`.gitignore` 忽略 `*.dxf`，静态 DXF 不入库。`conftest.small_dxf` 用 ezdxf 在 tmp_path 动态生成（2 POINT+2 LWPOLYLINE+1 TEXT），可复现且不依赖 git；工厂 fixture 造内存 CADPrimitive 供层2/3/5/6 精确控制输入。端到端断言坐标转 WGS84（决策#15 回归点）、TEXT 不进 gis_features、映射率>0。
20. **置信度样例反映 STD-14 设计**：层3 测试中 IMB 纯几何 prim 的 conf=(0.75×0.5+0×0.3)×0.95=0.356<0.6 → review_required=True；需带 xdata+text+block_attrs（n2=0.9）才 conf>0.6。测试如实反映"纯几何图层不足以高置信，需语义佐证"的 n1∧n2 设计，而非造一个虚假高置信样例。

---

## 2026-07-20

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 29 | 标准分类体系补全 | `config/default_config.yaml` | `standard_categories` 由 3 条扩展到 14 条，覆盖 layer_mapping.csv / encoding_mapping.csv / default_rules.json 出现的全部 target_code；区分 YSDM(41/42/43 前缀) 与 GB/T(末位=ext) 两套编码体系并加注释 | ✅ 14 个 target_code 100% 覆盖，脚本校验无遗漏 |
| 30 | 面积阈值坐标系修复 | `cad2gis/preprocessor.py` + `cad2gis/pipeline.py` | `preprocess` 增 `do_reproject` 参数(pipeline 传 False 保留源投影坐标系)；新增 `pipeline._stage4_reproject` 在 semantic_map 之后、output 之前转换坐标，保证 `area_min=50` / `area>50` 按源投影坐标系米²比较 | ✅ 端到端映射率 90%→100%；Layer1 1:n 面积过滤(Point≤50→BOITE / Polygon>50→ZPM)验证通过；无 reproject 路径(target_epsg=null)正常 |
| 31 | 编码体系复核修正 | `config/layer_mapping.csv`+`default_rules.json`+`default_config.yaml`+`docs/development-standards.md`+`docs/pipeline-dataflow.md` | 四类问题修正：(1)跨表冲突统一(光交箱/基站/机房/管孔重指,删配电站)；(2)图层名与FTTH域语义对齐(xlsx OBJET 证据:IMB=楼宇非基站、ZNRO=NRO片区非机房、BOITE=箱体、ZPM=SRO片区)；(3)STD-02措辞修正(ext_code字段为几何权威,第7位历史子类标识)；(4)未分类点回退独立码4101000(ext=0)。新增4101000/4305011两码。pipeline-dataflow 8位编码示例→7位 | ✅ 16码全有名/单规范名/ext↔几何一致;端到端映射率100% |
| 32 | 设计文档历史值对齐 | `docs/技术路线_方案 .md` | Table1(要素重分类对照表)后插入修订标注：原设计表保留为历史记录，附「历史值→现值对照表」(9行:道路/光缆段/Layer1/基站/光交箱/管道/机房/配电站)与结构性变更说明(PT/LN/PL→8层名)，指向 config/layer_mapping.csv 为准与 #31 | ✅ 历史编码(4401001/4102021/4202012)仅存于Table1,正文举例未动 |
| 33 | 标注空间关联模块 | `cad2gis/annotation_processor.py`+`cad2gis/pipeline.py` | 新增 AnnotationProcessor 四步法(classify_annotation 6类正则→CAPACITE/NB_ETAGES/MATERIAL/CODE/SPECIFICATION/ANNO_NAME；spatial_join STRtree近邻+距离过滤+空列表防护；apply_to_features 写 fixed_props 不覆盖语义已有值+TEXT_LABELS)。pipeline stage5 拆为 5a build / 5b write，插入 _stage3b_annotation 在 build 后 reproject 前(按源投影坐标系米)。原 semantic_mapper 的 annotations 参数从未消费问题修复 | ✅ 7类分类+spatial_join+apply+process 单测全绿；端到端标注 1个→1要素，TEXT_LABELS 由空→['基站设备']，映射率100%不回归 |
| 34 | 网络拓扑构建模块 | `cad2gis/topology_builder.py`+`pipeline.py`+`preprocessor.py` | 新增 TopologyBuilder 四步法(extract_endpoints 线端点提取→_cluster_points 并查集+STRtree 聚类去重→NODE编号→上下游关联+connected_edges回填)。输入 List[GISFeature] 线要素,用 shapely STRtree 不引入 scipy。pipeline 加 _stage5c_topology(reproject 前构建,tolerance 按源投影米)。**修复 stage4 reproject 漏转 gis_features bug**:原仅转 cleaned_primitives,而 gis_features.geometry 引用源坐标不可变对象未跟随,致输出声明WGS84实为源坐标(4547大数);preprocessor 抽出通用 reproject_geometries(任意带.geometry对象),stage4 改转 gis_features+network_nodes/edges | ✅ 5类单测全绿(端点/聚类/相连线段节点合并/空防护/串联);端到端坐标 500000,3000000→114.0,27.11(WGS84);2线→4节点2边;映射率100%不回归 |
| 35 | 主动学习闭环模块 | `cad2gis/active_learning.py` | 新增 ActiveLearner 三步法(select_active_samples 低置信/review_required 筛选+置信度升序;apply_human_feedback 人工确认→layer/text/geometry 规则建议+JSONL反馈日志;update_rules 增量回写 layer_mapping.csv/default_rules.json 去重)。默认 apply=False(dry_run)不破坏既有规则。离线工具不接入 pipeline.run()(pipeline 已统计 n_review) | ✅ 5节单测全绿(筛选升序/primitives补全/layer+text建议/dry_run/apply去重+写入/闭环);CSV source_layer+geometry_type 去重、JSON pattern 去重验证通过 |

### 关键决策记录

11. **面积阈值坐标系：reproject 推迟到语义映射之后**：rule_engine 的 `area_min=50` / `area>50` 与闭合线→面阈值均按"平方米"设计。原 pipeline 在 preprocess 末尾 reproject 到 WGS84 后再做语义映射，Polygon 面积变度²导致大面积地物 `geometry_pattern` 失配(映射率仅 90%)。修正：`preprocess` 增 `do_reproject` 开关(pipeline 传 False 保留源投影坐标系米)，新增 `pipeline._stage4_reproject` 在 semantic_map 之后、output 之前转换坐标。design_checker 仅用拓扑谓词(`contains`/`intersects`/`touches`，CRS 不变)与一处 `equals_exact(0.001)`(坐标重合判定，reproject 为双射不影响重合性)，在任一坐标系下均成立，故运行于目标坐标系(WGS84)不影响校验。
12. **standard_categories 两套编码体系并存**：YSDM 通信要素代码(41/42/43 前缀 → Point/Line/Polygon，ext=1/3/7) 与 encoding_mapping 的 GB/T 基础地理代码(ext=编码末位) 混用。`3101013 一般房屋` ext=3(GB/T 末位) 与 geometry=Polygon 在 YSDM 体系下看似矛盾，实为两套体系并存，忠实保留不强行改写。`standard_categories` 仅 `code`+`name` 被 `semantic_mapper._resolve_feature_name` 使用(避免 feature_type 退化为"未分类")，`ext_code`+`geometry` 供 `llm_engine` prompt schema 展示。
13. **编码体系复核（layer_mapping 语义映射）**：xlsx 无 YSDM/编码列（仅字段定义+校验规则），故"实际编码体系"= 项目设计的 YSDM 方案（`技术路线_方案.md`+STD-02），无外部发布标准可对照。复核发现四类问题并修正（见#31）：①跨表语义冲突（同一概念在三表编码不一）；②图层名与 FTTH 域语义失配（以 xlsx `OBJET:` 表头为权威证据，如 IMB=IMMEUBLE 楼宇却名为基站）；③STD-02"第7位=ExtCode"未被实际编码遵循（线码末位1/2、面码末位3/1，ext_code 实为独立字段）；④未分类点回退错占 4101011。三项用户决策：结构→修规范措辞（保留所有编码）；IMB/基站→4101011 改名"楼宇"+基站重指 4102011(SITE)；ZNRO/机房→拆分（4303013=机房/建筑物，ZNRO 新增 4305011 NRO片区）。新增 4101000(未分类点,ext=0 NO_DETAIL)、4305011(NRO片区)；删配电站（电力设施非通信域）。`技术路线_方案.md` 原设计（如机房→4303013、管道→4401001）为历史记录不改。
14. **标注关联独立阶段 + reproject 前执行**：annotation_processor 作为 _stage3b 独立阶段，在 GISFeature 构建(5a)后、坐标转换(层4)前执行——`annotation_max_distance=5.0` 按源投影坐标系米，与面积阈值同理需在 reproject 前比较。关联对象为 GISFeature（语义映射后），结构化值写 fixed_props 且**不覆盖语义已有值**（语义映射优先于标注推断）；CODE 仅当要素无值时写。原 semantic_mapper.map_all 接收 annotations 参数但从未消费（信息全丢），现修复。pipeline stage5 拆为 5a(build)/5b(write) 以让标注插在中间。
15. **拓扑构建 reproject 前执行 + 修复 gis_features 坐标 bug**：topology_tolerance=0.01 按源投影坐标系米设计(与 merge_tolerance 一致),故 _stage5c_topology 在 _stage4_reproject 前执行(决策#11/#14 同理)。节点/边几何随后由 stage4 转至目标坐标系。实现中发现并修复 stage4 原有 bug：build_gis_feature 用 `geometry=prim.geometry` 引用源坐标不可变几何对象,而 reproject 给 prim.geometry 赋新对象后 gis_features.geometry 仍指旧(源坐标)对象——输出声明 CRS84 实为 EPSG:4547 坐标(端到端核对:输出 500000,3000000 而非经纬度)。修正:preprocessor 抽出 reproject_geometries(泛型,接受 CADPrimitive/GISFeature/NetworkNode/NetworkEdge 任意带 .geometry 对象),reproject 委托它;stage4 改为转 gis_features+network_nodes/edges(cleaned_primitives 下游无人用不再转)。reproject 为双射,共点性不变,故拓扑聚类在源坐标系结果与目标坐标系一致。设计原型用 scipy KDTree 且 _cluster_points 未实现,改用 shapely STRtree(与 annotation_processor/design_checker 一致,不引入 scipy 依赖),并查集做距离聚类,每簇取质心为代表节点。
16. **主动学习闭环 + 安全回写**：active_learning 三步(select→feedback→update)实现"映射→低置信筛选→人工确认→回写规则"闭环(参照STD-15/30)。安全设计:update_rules 默认 apply=False(dry_run)仅返回统计,apply=True 才写文件;回写 layer_mapping.csv 用追加模式(source_layer+geometry_type 去重,已存在则跳过,不重写既有行),default_rules.json 读后追加 pattern 去重再写回;空 source_layer 的 layer 规则被跳过(无法做映射)。category_type 由几何推断(Point=thing/线面=stuff)。本模块为离线产品化工具,不接入 pipeline.run() 主路径(pipeline 已在 stage3 统计 n_review 待复核数);前端按需调 select 拉样本、feedback 提交、update 合并规则。

---

## 2026-07-19

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 20 | xlsx↔json 对比修正 | `config/layer_fields.json` | 区分两套必填口径：`required`(字段表Obligatoire列) vs `rule_required`(校验规则sheet4.x)；8层124字段加 rule_required；BOITE 4错位行+ZNRO COMMENT 标 source=xlsx_inferred；ZPM 加 _rule_note(REF_PM→REF_SRO 笔误)；_meta 补口径说明与法英类型映射 | ✅ 124字段与xlsx规则4.x 100%对齐 |
| 21 | 规则4字段检查修正 | `cad2gis/design_checker.py` | `_check_fields` 必填判定由 `required==O` 改为 `rule_required==O`(严格对齐xlsx规则4.x,不回退required)；新增 `FIELD_ALIASES_BY_LAYER` 实现ZPM REF_PM↔REF_SRO 双向兜底；空值判定改用 strip()；新增 `_has_value` 方法 | ✅ 5用例冒烟测试+CODE唯一性回归全绿 |
| 22 | 预处理层 | `cad2gis/preprocessor.py` | 8函数：precheck_quality(5类问题)/fix_geometries/fix_closed_polyline/create_hole_polygon/merge_broken_lines/remove_duplicates/reproject/preprocess。参照 STD-16/07/17 | ✅ 冒烟测试全绿(预检/闭合转面/带洞/去重/坐标转换/端到端) |
| 23 | 规则引擎 | `cad2gis/rule_engine.py` | 4路匹配(layer/xdata/text/geometry)+filter_condition解析+1:n过滤+n:1聚合。短路优先级:几何兜底放最后避免压过精确匹配。参照 STD-12/13/09 | ✅ 13用例全绿(精确/n:1/1:n过滤/几何fallback/文字优先/XData/优先级/filter) |
| 24 | GIS输出层 | `cad2gis/output_writer.py` | build_gis_feature(双层结构)+write_geojson/write_gpkg/write_gpkg_by_layer/write_output。固定字段+JSON兜底字段(CAD_XDATA/BLOCK_ATTRS/TEXT_LABELS)。参照 STD-18/10 | ✅ 三格式全绿(单/多图层GPKG、Shapefile) |
| 25 | LLM引擎 | `cad2gis/llm_engine.py` | build_prompt/call_llm(OpenAI兼容API)/parse_response/enhance。API不可用时优雅降级。参照 STD-15/10/02 | ✅ prompt构建+响应解析验证(mock LLM路径) |
| 26 | 双引擎融合 | `cad2gis/semantic_mapper.py` | apply_rule_engine/apply_llm_if_needed/fuse_results/map_all。规则优先+LLM补充+置信度综合(N₁∧N₂∧R)+BFR冲突消解。参照 STD-14/15/13/30 | ✅ 纯规则+mock LLM路径全绿(置信度阈值/触发/不触发/encoding优先级) |
| 27 | 总调度器+CLI | `cad2gis/pipeline.py`+`__main__.py` | 串联1→6层+命令行入口。修复原始layer→标准GIS图层分组映射。`python -m cad2gis.pipeline -i x.dxf -o x.geojson` 可运行 | ✅ 端到端跑通(10图元→10要素,映射率90%,85校验项) |
| 28 | design_checker 映射率修复 | `cad2gis/design_checker.py` | _build_report 映射率由 `total-字段检查项数` 改为 `standard_code非空图元数`(解耦字段缺失,修复负值bug) | ✅ 映射率0%~100%区间正常 |

### 关键决策记录

6. **`required` 与 `rule_required` 双口径分离**：xlsx 字段表的 Obligatoire 列(O/C/N)反映"字段定义层面必填性"，而校验规则 sheet 4.x 的"必填非空字段清单"口径更宽(含部分 required=C/N 的字段，如 BOITE.REF_NRO、PTECH.NB_BOITIERS、IMB.VILLE 等 20 个字段)。两者混用会导致 design_checker 既漏检(漏掉 required=C/N 但规则必填的字段)又误伤(required=O 但规则4未列的字段如 IMB.NOM_BATIMENT/QUARTIER)。修正：layer_fields.json 分别记录，design_checker 规则4严格用 rule_required。
7. **xlsx 错位行标注来源**：BOITE 的 TYPE_STRUCTURE/NB_LOGEMENT/NB_SPLICES/NB_FIBRE_UTIL 及 ZNRO.COMMENT 在 xlsx 原表列对齐错乱，json 已人工校正取值并标 `source: xlsx_inferred`，design_checker 对此类字段只做软告警。
8. **ZPM REF_PM/REF_SRO 笔误兼容**：xlsx 校验规则4.11原文把 REF_SRO 误写为 REF_PM(ZPM 别名 ZASRO，字段表无 REF_PM)。design_checker 加图层感知别名表，ZPM 层 REF_PM↔REF_SRO 双向兜底，任一非空即视为有值，避免对真实数据误报缺失。
9. **规则引擎短路优先级（几何兜底）**：RuleEngine.match 不取"R值最高"，而按 layer→xdata→text→geometry 短路返回首个命中。R值留给 semantic_mapper 的置信度综合阶段 (N₁×0.5+N₂×0.3)×R 使用。避免几何 fallback("未分类点" R=0.70)压过精确文字匹配(R=0.65)。R值降序仅在同层比较时成立。
10. **原始layer→标准GIS图层分组**：design_checker 按8标准层(IMB/SITE...)分组，但 GISFeature.layer 是原始CAD图层名。pipeline 用 layer_mapping.csv 的 gis_layer_type 列做原始层→标准层映射后分组，解决设计检查与原始图层名失配。

### 发现的 xlsx 原表缺陷（已全部兼容处理）

- **BOITE 列错位**：NB_LOGEMENT/NB_SPLICES/TYPE_STRUCTURE 整行残缺，NB_FIBRE_UTIL 行值左移(3/Saisie libre/O)
- **ZNRO 多1列**：COMMENT 行整体右移错位，type/length 落到错误列
- **ZPM 笔误**：规则4.11 必填字段写 REF_PM，实为 REF_SRO
- **IMB 规则4笔误**：原文 CODE_VOIE 在字段表不存在(应为 NOM_VOIE)，备注已说明"图层中不存在的字段名"

### 已知待优化项（不阻塞，记录备改）

- ✅ **[已修复 2026-07-20] 面积阈值坐标系失配**：见 #30。geometry_patterns 的 area_min=50 原在 reproject 到 WGS84 后比较致度²失效，现 reproject 推迟到 semantic_map 之后。
- ✅ **[已修复 2026-07-20] 闭合线→面 + reproject 顺序**：见 #30。转面阈值与下游面积比较均在源投影坐标系(米)下执行。
- ✅ **[已修复 2026-07-20] standard_categories 未补全**：见 #29。已扩展到 14 条全覆盖。
- ✅ **[已修复 2026-07-20] layer_mapping 语义映射与编码体系复核**：见 #31。IMB→4101011 改名"楼宇"、ZNRO→4305011 NRO片区、跨表冲突统一、STD-02 措辞修正。
- **IMB 层映射仅覆盖 Point（已知特性）**：layer_mapping 的 IMB 行 geometry_type=Point → 4101011 楼宇；IMB 作为建筑轮廓 Polygon 时不匹配该行，走 geometry_pattern 回退 → 4303013 机房/建筑物（per 决策#13，4303013 为建筑面码）。若实际 IMB 数据以 Polygon 为主且需在 IMB 层级高置信识别（R=0.95 而非回退 R=0.70），可补 `IMB,Polygon,4303013` 行；当前不补以避免 IMB Point/Polygon 同名分裂（Point→楼宇、Polygon→机房）。

---

## 2026-07-16

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 17 | 开源插件归档 | `docs/references/` | cad_to_gis_convert/ 和 lib/cad_to_gis_convert/ 两份副本合并为一份，移至 docs/references/ | 目录结构验证 |
| 18 | 开源插件文档 | `docs/references/README.md` | 完整说明：架构、与本项目关系、冲突分析、可参考算法、使用方式 | 已评审 |
| 19 | 项目引用更新 | README.md, architecture.md, development-roadmap.md | 所有 lib/ 引用更新为 docs/references/ | 已验证 |

### 关键决策记录

5. **开源插件代码归档至 docs/references/**：两份副本完全相同，保留一份作为参考实现。lib/ 目录已清空。项目完全解耦，不依赖开源插件任何代码。

---

## 2026-07-15

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 1 | 开发参照标准 | `docs/development-standards.md` | 26条[STD-XX]标准，每条含学术来源+[WHY-XX]理由 | 已评审 |
| 2 | 数据模型 | `cad2gis/models.py` | ExtCode、CADPrimitive、SemanticResult、GISFeature、ConfidenceFramework、ErrorAnalysis等全部数据类 | ✅ 单元验证通过 |
| 3 | 自定义异常 | `cad2gis/exceptions.py` | 4层继承10个异常类 | ✅ import验证 |
| 4 | 工具函数 | `cad2gis/utils.py` | 方向角转换、XData解析、图层名清洗 | ✅ 方向角转换验证通过 |
| 5 | 配置加载 | `cad2gis/config.py` | YAML/CSV/JSON加载、AppConfig类 | ✅ 映射表加载验证通过 |
| 6 | 流水线上下文 | `cad2gis/context.py` | PipelineContext跨模块状态传递 | ✅ summary验证通过 |
| 7 | 输入解析 | `cad2gis/input_parser.py` | DXF解析主入口、4路几何路由、INSERT位置重采集、闭合保守处理、方向角提取、XData解析 | ⚠️ 需真实DXF验证 |
| 8 | 配置骨架 | `config/default_config.yaml` | 全局参数 | 已创建 |
| 9 | 映射表初版 | `config/layer_mapping.csv` | 10条示例规则 | 已创建，需补全 |
| 10 | 编码映射初版 | `config/encoding_mapping.csv` | 4条示例规则 | 已创建，需补全 |
| 11 | 规则集初版 | `config/default_rules.json` | 文字模式+几何模式规则 | 已创建 |
| 12 | LLM Prompt | `config/llm_prompts.yaml` | 分类prompt模板 | 已创建 |
| 13 | 架构文档 | `docs/architecture.md` | 技术架构完整记录 | 已更新 |
| 14 | 开发路线图v2 | `docs/development-roadmap.md` | 核心变化：不复用开源插件解析逻辑 | 已更新 |
| 15 | 虚拟环境 | `.venv/` | Python 3.12.6 + 核心依赖安装 | ✅ 验证通过 |
| 16 | IDE配置 | `.idea/` | PyCharm解释器指向.venv | 已配置 |

### 关键决策记录

1. **不复用开源插件的`precise_convert()`**：它不暴露Handle/XData/方向角，INSERT展开逻辑与本方案冲突
2. **input_parser.py用ezdxf从头实现**：开源插件仅提供DWG→DXF转换
3. **output_writer计划用GeoPandas直写**：保证双层结构不被开源插件的字段清洗逻辑破坏
4. **DWG→DXF转换完全解耦**：`cad2gis/dwg_converter.py`独立实现，不再调用lib/的dwg_support.py

---

## 2026-07-15 /

### 已完成

- 项目目录结构梳理
- README.md理解（6层流水线架构设计）
- 开源插件代码阅读（cad_to_gis_convert v1.4.0）
- 项目现状评估：核心代码全部为空，开源插件已完成
