# CAD2GIS 项目状态总览

> 截至 2026-07-27。已完成 + 待办汇总,后续推进参考。详细变更见 CHANGELOG.md(#1-#59),卡点/难点/待办集中清单见 ISSUES.md(2026-07-24),待办分解见 NEXT-STEPS.md,赛方数据解读见 reference_output_analysis.md。

## 1. 项目概览

- **目标**:电信工程 CAD(DWG/DXF)→ GIS 转换,FTTH 光纤到户,挑战杯竞赛
- **架构**:6 层流水线 input_parser → preprocessor → semantic_mapper(rule+llm) → annotation/topology → output_writer → design_checker
- **8 标准图层**:IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM
- **数据**:赛方给 4 份摩洛哥成品 GIS(2422 要素)+ 2 份 CAD 输入(印尼 Gorontalo + 摩洛哥 AGA)。**官方口径:摩洛哥 CAD 有"相似的GIS工程文件对应",非配对真值;印尼 CAD 无任何参考 GIS**(详见 README §5 末段 ⚠️ + 本文件 §4.1)。4 份成品价值=schema/字段/图层组织参照(已用于 layer_fields.json/value_domains),非要素级真值

## 2. 已完成

### 2.1 代码模块(22 个)
19 核心模块 + metrics(#41)+ dwg_converter/active_learning + report_writer(#48,融合队友)。全实现,端到端跑通。

### 2.2 里程碑(#1-#42)

| 阶段 | # | 内容 | 状态 |
|---|---|---|---|
| 基础 | 1-16 | 开发标准/数据模型/配置/映射表/输入解析/venv/IDE | ✅ |
| 解耦 | 17-19 | 开源插件归档,项目完全独立 | ✅ |
| 流水线 | 20-28 | 6 层全实现 + CLI 端到端(10图元→10要素,映射率100%) | ✅ |
| 增强 | 29-35 | 标准分类补全/坐标reproject/编码复核/标注关联/拓扑/主动学习 | ✅ |
| 测试 | 36-37 | pytest 套件(13文件)+ merge bug 修复 | ✅ |
| 坐标 | 38 | 坐标透传 + SOURCE_CRS 元字段(赛方实测4326,非重投影) | ✅ |
| CODE | 39 | CODE 双字段(INSTANCE_CODE 提取 + 前缀匹配 R=0.85) | ✅ |
| DWG | 40 | DWG 转换器接入(ODA cmd 参数修复,印尼+摩洛哥跑通) | ✅ |
| 评估 | 41 | metrics 模块(指标计算+对齐+schema/分布评估) | ✅ |
| 收尾 | 42 | 别名/截断名/正则泛化/关键词匹配 | ✅ |

### 2.3 测试 & 数据
- pytest **387 passed**(15 文件,每层 golden 样例)
- conftest 工厂(make_point/line/polygon/text)+ small_dxf(ezdxf 动态生成)
- LLM 用 _FakeLLM mock 不联网
- 真实 DWG 验证:印尼 10175 要素/98.1%、摩洛哥 739 要素/99.9% 端到端跑通

### 2.4 抽检闭环(#52→#59,完整链路)

| 指标 | 值 |
|---|---|
| 工具链 | `sample_for_inspection.py` → 人工标注 CSV → `close_inspection_loop.py accuracy/apply/curve` |
| 样本量 | 99 条(auto=70, review=29) |
| 可评估正确率 | **86.8%**(46/53, CI 75.2%-93.5%) |
| 不确定 | 46 条(0层无线索 20/BOM无编号 12/非FTTH图层 6/其他 8) |
| 修正规则 | `BOM,Polygon→4303013(机房)` 改为 `→4103011(箱体)` |
| 回写 | `layer_mapping.csv` + `active_learning_feedback.jsonl`(7条BOM修正) |
| CI 问题 | 宽度>18pp,需扩大样本到150-200条收窄至~10pp |

## 3. 真实数据能力盘点

| 能力 | 状态 |
|---|---|
| DWG→DXF(ODA 自动)→ pipeline → GPKG | ✅ |
| 坐标透传 + SOURCE_CRS 元字段(文件级+要素级) | ✅ |
| CODE 双字段(STANDARD_CODE YSDM + INSTANCE_CODE 法国编号) | ✅ INSERT 路径 |
| metrics precision/recall/F1/kappa 计算 | ✅ 计算逻辑验证(自评估1.0) |
| schema 一致性 + 分布评估(不配对可做) | ✅ |
| design_checker 别名(ADRESSSE↔ADRESSE 等)+ 值域校验(13码表) | ✅ |
| layer_keyword 关键词匹配(CABLE/POLE/PIPE) | ✅ 几何兜底降18% |
| CODE 正则泛化(PBO112 无连字符) | ✅ 提取率4%→9.1% |
| topology 引用字段 ORIGINE/EXTREMITE | ✅ 机制完整(13单测);覆盖率随 INSTANCE_ID 提升(#56 后 22%) |
| instance_id 填表率 | ✅ #56 两阶段提取(白名单→CODE值兜底),BOITE 21%→40%·机房 0→26%·总 7%→22% |
| 空字段文档化 | ✅ #57 HTML 报告 section 2e 三分类(✅CAD可填/🟡部分可填/⚫需业务库JOIN),JSON 同步输出 |
| 孤立性检查激活(_device_code 兜底 INSTANCE_ID) | ✅ 5.4/6.6 对 instance_id 设备生效 |
| CAD 输入审计(entity_inventory 全图元计数+未支持清单) | ✅ #48 移植队友;摩洛哥 AGA 与队友 entity_inventory 完全一致(INSERT108/LINE140/LWPOLYLINE254/...) |
| HTML/JSON 审计报告(丰富版6 section) | ✅ #48 移植队友;统计/CAD图元/图层分布/校验折叠/review_queue折叠/ErrorAnalysis三维度八分类 |
| review_queue 独立复核队列 | ✅ #48 复用 select_active_samples(零侵入不改字段);摩洛哥 739 项 |
| layer_fields.json dtype 校准 | ✅ #48 对齐4份成品实际 dtype;1硬错+4改名+aliases删2补4 |
| 版面过滤(ignored_name_patterns) | ✅ #49 移植队友;摩洛哥 AGA 过滤 208 版面要素(OUTLINE/COMPASS/BOEDER) |
| Evidence 证据链(仅报告) | ✅ #49 SemanticResult.evidence(kind/rule_id),review_queue 渲染;不进 GIS 输出列(用户决策) |
| 子类型 taxonomy(填 TYPE) | ✅ #49 移植队友;BOITE 补 keyword(BOX/CLOSURE/FDT)+subtype 提取;AGA BOITE 0→100 |
| IMB- 前缀(PTECH CODE 子型) | ✅ #49 实测确认是 PTECH CODE 前缀(HCA 166条),非图层名;补 code_prefix,对当前输入零影响 |
| HTTP 服务(services/ FastAPI 薄壳) | ✅ #50 POST /convert(上传或本地路径)+GET /files 下载+GET /health;薄壳包 run() 不实现算法;响应只吐 summary 聚合不暴露原始对象(锁接口契约) |
| 自动转换率口径(语义命中即自动) | ✅ #51 旧公式 N₂≈0 数学封顶致自动率曾为 0,改口径:语义命中且无冲突=自动,几何兜底/未命中/冲突=复核。BOM 按长度分流(箱体符号→BOITE/入户缆→CABLE/建筑→机房)+PBO 无连字符前缀+字段检查评分封顶。摩洛哥 AGA 0→91.53%(auto 486/531,health 0.75,#54 分组同源+#55 实跑验证);印尼 0→58.6%(auto 4064/6938,Base Map 制图底图 ignored,Line/Core 泛名层无语义线索留复核) |
| 配置校准(4套成品 → required/别名/值域) | ✅ #58 基于 `有问题字段校对.xlsx` 两Sheet:24字段 required 按4套共识重算(type_batiment N→O, ref_nro N→O, effort_appui O→N 等);4字段名对齐 xlsx 标准(col_montante/sous_sol_commun/num_gestionnaire/nb_cassettes_max,补 CODE_VOIE);别名 22→37条(补 ADRESSE/CODE_POSE/COMPL_VOIE/COMPL_NUM 等);新建 `l_boite_type_structure.csv` 值域码表(TRANSPORT/DISTRIBUTION,挂 design_checker);`value_domains_observed.json` 文档化 4 套成品观测值域 |

## 4. 待办(按依赖分类)

### 4.1 真精度评估——官方不可得(已厘清)
| 项 | 说明 | 现状 |
|---|---|---|
| 要素级真精度 | precision/recall/F1/kappa 需配对 DWG+成品对照 | **官方口径只给相似参考非配对真值,不会有配对数据**(见 README §5 末段 ⚠️)。这是赛题约束,非能力缺陷,不再作为待解锁卡点 |
| 竞赛"90%准确率" | 无配对数据无法严格验证 | 转以 schema 一致性 + 分布对照 + 设计检查覆盖率间接佐证(均不依赖配对) |
| 图层重映射验证 | BOM/Slimbox→标准层靠语义猜测 | 用 4 份相似成品的图层/字段组织做 schema 对照(猜测映射 vs 成品 BOITE schema),非要素对齐 |

**可做的评估(不依赖配对)**:evaluate_schema(字段一致性)+ evaluate_distribution(STANDARD_CODE 分布对照)+ design_checker 健康评分/值域校验/孤立性。metrics 模块的 align_by_instance_code/align_by_geometry(配对用)用不上。

### 4.2 需前置(完成后解锁其他)
| 项 | 说明 | 解锁什么 |
|---|---|---|
| ✅ TEXT 标注 CODE 预关联(#43) | stage2b link_codes_to_primitives(STRtree+code_re,不覆盖 INSERT) | instance_id 9.1%→9.9%(#43 摩洛哥微提升,TEXT CODE 少;#53 白名单后 14.3%);解锁 topology 引用字段 |
| ✅ topology 引用字段 ORIGINE/EXTREMITE(#44) | link_endpoints_to_devices(线端点→近邻设备 CODE)+ _device_code 兜底 + 6.6 共用容差 | 孤立性检查 5.4/6.6 对 instance_id 设备生效;摩洛哥 5/464 线(受限于 instance_id 14.3% #53 后+端点中位22米) |
| ✅ layer_fields.json 字段类型校准(#48) | 拿 4 份成品 dtype 校准 140 字段:1硬错+4改名对齐成品原样+10漂移保留+aliases删2补4 | 字段定义与赛方成品 dtype 对齐 |

### 4.3 可独立做(不依赖外部/前置)
| 项 | 说明 |
|---|---|
| ✅ IMB- 前缀规则(#49) | 实测确认是 PTECH CODE 子型前缀(HCA 166条),非图层名;已补 code_prefix IMB-→4104011 |
| ✅ 产品化 services(#50) | FastAPI 薄壳包 run(),锁接口契约(只吐 summary 聚合,不暴露 gis_features 原始对象);241 passed |
| 产品化 qgis_plugin/scripts | qgis_plugin 竞赛展示用(QGIS 插件 GUI,留 1-2 周调环境) |

## 5. 卡点总结

1. **图层名失配(已大幅改善 #51)**:BOM 按长度分流(箱体符号→BOITE/入户缆→CABLE/建筑→机房)+PBO 无连字符前缀+零碎层 keyword(OLT/FTTS/CHAMBER/GC)+版面过滤,摩洛哥标准8层命中从 0 提升、自动率 0→91.53%。残留:印尼 Line(2211)/Core(421)泛名层无 CODE 无 text 无语义线索,留复核(数据缺失非能力缺陷)。
2. **CODE/INSTANCE_ID 提取**:#53 白名单正则 CODE 提取率 9.9%→14.3% + #56 两阶段提取 INSTANCE_ID 7%→22%(BOITE 21%→40%,机房 0→26%)。关联策略改进2(按前缀选目标类型,让 CODE 挂箱体而非 LINE)待定。
3. **要素级真精度不可得(官方口径已厘清)**:4 份摩洛哥成品是相似 GIS 参考非配对真值,官方不会给配对数据。转 schema/分布/设计检查评估(不依赖配对)。

## 6. 关键技术决策(详见 CHANGELOG)

- **#21 坐标透传而非重投影**:赛方成品实测全 EPSG:4326(非26191/26192),沿用输入原坐标系,甲方自主重投影。GeoJSON 格式规范默认 WGS84 是格式行为非代码硬编码。
- **#22 SOURCE_CRS 双层 + reproject 后两级一致**:文件级 GDF crs + 要素级字段;reproject 后更新要素 source_crs=target。
- **CODE 双字段**:法国 FTTH 编号(实例)与中国 YSDM(分类)是不同维度,并存。前缀匹配子串匹配(非 startswith,因前缀可能在中间如 JAD-MAR-BAT-0001)。
- **DWG ODA CLI 正确参数顺序**:input/output/version/type/recurse/audit/filter,原 cmd filespec 错位致 ODA 静默退出。
- **layer_keyword 保守语义**:只收高置信(CABLE/POLE/PIPE),模糊层(BOM/Slimbox)不猜待配对验证。
- **instance_id 陈旧 TODO 修复**:output_writer 注释说 active_learning 分配,实际从未填;CODE 双字段修复填 prim.instance_code。
- **attribs() 既有 bug**:ezdxf 新版 attribs 是 list 属性非方法,被 try/except 静默吞,INSERT 块属性从没提取过;改兼容写法。
- **#25 instance_code 两阶段提取**:白名单前缀先匹配完整码(如 JAD-MAR-BAT-0001),CODE值模式 `[A-Z]{2,6}\d{2,}` 兜底短码(如 PB242/ODF01)。白名单防假码,兜底收不在白名单但结构合法的短码。
- **#26 行政字段确认为 CAD 无数据源**:全量扫描:块属性仅 7 key,XData 0 实体,golden 51 IMB 行政字段全同→项目级常量,需运营商 GIS 业务库 JOIN。文档化到报告 HTML 2e 节。

## 7. 下一步建议(优先级)

1. ✅ ~~TEXT 标注 CODE 预关联~~(已完成 #43,摩洛哥 9.1→9.9% 微提升,真实 TEXT CODE 少;#53 白名单后 14.3%)
2. ✅ ~~topology 引用字段 ORIGINE/EXTREMITE~~(已完成 #44,机制完整 13 单测;摩洛哥 5/464 线 1.1%,受限于 instance_id 14.3% #53 后+端点中位 22 米;孤立性检查 5.4/6.6 激活)
3. ✅ ~~输出按标准8层分文件~~(已完成 #45,Shapefile+GPKG 双格式;摩洛哥结构正确但层名是原始 CAD 名非标准8层,受限于图层失配)
4. ✅ ~~schema/分布对照评估~~(已完成 #47,对着4份相似成品;BOITE/CABLE 量级接近 golden 印证猜测方向对,PTECH/INFRASTRUCTURE/IMB 严重偏低定位图层失配;详见 docs/schema_distribution_compare.md)
5. ✅ ~~融合 stage2 移植~~(已完成 #48,CAD审计+HTML报告+review_queue+dtype校准;entity_inventory 与队友完全一致印证移植正确,未做 Evidence 结构化/数据模型大改)
6. ✅ ~~融合 stage2 剩余~~(已完成 #49,Evidence结构化+版面过滤+子类型taxonomy+IMB前缀;AGA BOITE 0→100,版面过滤208噪音;子类型填TYPE、Evidence仅报告不进输出列)
7. ✅ ~~产品化 services~~(已完成 #50,FastAPI 薄壳包 run();锁接口契约——响应只吐 summary 聚合不暴露 gis_features 原始对象,后续核心改数据模型不牵连 API;241 passed)
8. ✅ ~~自动转换率口径~~(已完成 #51,置信度公式数学封顶致自动率曾为 0,改口径语义命中即自动;BOM 按长度分流+PBO 无连字符+字段检查评分封顶;摩洛哥 AGA 0→91.53% auto/health 0.75,印尼 0→58.6% auto/health 0.93;324 passed)
9. ✅ ~~instance_code 两阶段提取 + 空字段文档化~~(已完成 #56+#57,INSTANCE_ID 7%→22%·BOITE 21%→40%·机房 0→26%;HTML 报告空字段三分类文档化;367 passed)
10. **产品化 qgis_plugin**(竞赛展示硬通货,QGIS 插件 GUI,留 1-2 周调环境)

> ~~向赛方索要配对 DWG+成品~~ 不再列为卡点:官方口径只给相似参考非配对真值,不会有配对数据(见 README §5 末段 ⚠️ + 本文件 §4.1)。
