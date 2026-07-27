# 会话恢复速览(HANDOFF)

> 新对话开场用。详情看 project_status.md / CHANGELOG.md(#1-#57),口径细节看 memory/。
> 最近更新:2026-07-27

## 一句话

电信 CAD(DWG/DXF)→ GIS 转换,FTTH 光纤到户,挑战杯竞赛。6 层流水线 + 规则/LLM 双引擎,端到端跑通,367 tests 全绿。

## 当前进度

| 指标 | 值 |
|---|---|
| 里程碑 | #1-#58 全完成 |
| 测试 | 367 passed(15 文件) |
| 摩洛哥 AGA | 自动率 0→91.53%(486/531),健康 0.75,#55 实跑验证 |
| 印尼 Gorontalo | 自动率 0→58.6%(4064/6938),健康 0.93 |
| services | FastAPI 薄壳 #50,锁接口契约 |
| qgis_plugin | 未开发(待做) |

## 已解决的核心难点

**1. 自动转换率 0%(#51,已做完)**
- 根因:不是规则没补全,是置信度公式 `Confidence=(N₁×0.5+N₂×0.3)×R` 数学封顶。N₂ 四来源(xdata/text/block_attrs/neighbors)对真实 CAD 线要素恒空 → N₂≈0 → 最高 exact_layer(R0.95)才 0.475 < 0.6 → 全 review。补规则在旧公式下白干。
- 方案:改口径,语义命中(exact_layer/code_prefix/layer_keyword/xdata/text)且无冲突 = 自动接受;几何兜底/未命中/冲突 = review。confidence 降级排序用。
- 关键陷阱:`active_learning.select_active_samples` 筛选条件必须只信 `review_required`,不能 `or conf<threshold`,否则自动率仍 0。
- BOM 288 条按长度分流:85 短线(1.13m 箱体符号)→BOITE、144 长线(124m 带 PBO CODE 入户缆)→CABLE、118 Polygon→机房。
- 字段检查评分封顶 0.2(否则 BOM 分类正确后 6875 字段空 ERROR 刷穿健康评分到 0)。

**2. 图层名失配**:BOM/Slimbox/FDT 等不在映射表 → 几何兜底乱名。已补 keyword + PBO 无连字符前缀 + 版面过滤,大幅改善。

**3. 真精度评估**:官方只给相似 GIS 参考非配对真值,要素级 precision/recall 永久做不了。转 schema 一致性 + 分布对照 + 设计检查间接佐证(均不依赖配对)。这是赛题约束非能力缺陷。

## 仍存在的难点

| 难点 | 性质 | 能否解 |
|---|---|---|
| 印尼 Line(2211)/Core(421)泛名层 | 无 CODE 无 text 无语义,纯几何 | 规则无解,需 LLM 推断或人工标注;留 review(数据缺失非能力缺陷) |
| CODE 提取率/INSTANCE_ID 填表率 | 大部分 CODE 在 TEXT 标注不在 INSERT 块属性 | #53 白名单正则(CODE 提取率 9.9%→14.3%,杀18个 Distribution 假码);#56 两阶段提取(INSTANCE_ID 7%→22%,BOITE 21%→40%);关联策略改进2(按前缀选目标类型)待定 |
| 摩洛哥 AGA 43 个"0"层 | CAD 默认层无图层名 | 留 review(CAD "0" 层不 ignored,保留数据) |
| 要素级真精度 | 官方无配对数据 | 不可得,转间接佐证 |

## 最近进展(2026-07-27)

- **#58 配置校准(基于4套成品字段对照)**:读取 `data/reference/field_specs/有问题字段校对.xlsx`(图表 Sheet 4套对比 + EJA02 Sheet 逐层问题清单),做三件事——**(1)24字段 required/rule_required 按4套成品共识重算**(4套全有数据→O,部分有→C,全占位值→N):TYPE_BATIMENT N→O、REF_NRO N→O、HAUTEUR_APPUI C→N、EFFORT_APPUI O→N、TYPE_FIBRE N→O 等;**(2)字段名对齐xlsx标准**:COLONNE_MONTANTE→COL_MONTANTE, SOUS_SOL_COUNT→SOUS_SOL_COMMUN, NUM_GESTION→NUM_GESTIONNAIRE, NB_CASSETTES→NB_CASSETTES_MAX, 补漏 CODE_VOIE;**(3)别名+值域**:`field_truncation_aliases.json` 22→37条(补 ADRESSE/CODE_POSE/COMPL_VOIE 等),新建 `l_boite_type_structure.csv`(TRANSPORT/DISTRIBUTION)挂到 design_checker 值域校验。`scripts/sync_field_config_from_xlsx.py` 一键重复执行。
- **第一轮抽检复盘**:`docs/progress/inspection_round1_retrospective.md`——129条全部 IS_CORRECT=1,CORRECT_TYPE 全空 → 0 规则生成;根因标注标准太松(几何大类对就算对)且未填 CORRECT_TYPE;下一轮改进:重点看 review 批次+必填 CORRECT_TYPE(只判错不给正确答案=对规则完善零贡献)。
- 367 passed 零回归。

## 最近进展(2026-07-25)

- **#56 instance_code 两阶段提取(方案3)**:`utils.py` 新增 `extract_instance_code(text, prefixes)`——阶段1 白名单前缀(处理 JAD-MAR-BAT-0001 完整码),阶段2 `_CODE_VALUE_RE`(`[A-Z]{2,6}\d{2,}`)兜底(处理 PB242/PB241/ODF01/BJ01 短码)。`input_parser`/`annotation_processor`/`semantic_mapper` 三处统一调,删各自维护的正则副本。INSTANCE_ID 填表率:BOITE 21%→**40%**(+95%),机房 0%→**26%**(新),总 7%→**22%**(+200%)。新增 13 条单测(PB242/ODF01/BJ01/Distribution 假码拒收等)。
- **#57 空字段说明文档化(方案5)**:全量数据扫描确认行政字段(REGION/PROVINCE/COMMUNE 等~40字段)CAD 完全无数据源(golden 成品 51 条 IMB 行政字段全同→项目级常量,来自运营商 GIS 业务库 JOIN)。报告 HTML 新增 section 2e"空字段说明"三分类(✅CAD可填/🟡部分可填/⚫需业务库JOIN),每类带实时填表率+中文说明。JSON 报告同步输出 `empty_fields_explanation`。
- 367 passed(原 354+13 新),零回归。

## 最近进展(2026-07-24)

- **#53 CODE 白名单正则**:`utils.py` 加 `DEFAULT_CODE_PREFIXES`+`build_code_regex`(共享),`input_parser`/`annotation_processor` 两处统一调,`default_config.yaml` 加 `code_prefixes` 可配。CODE 提取率 9.9%→14.3%(+4.4pp),18 个 Distribution 假码全清除,真 PBO/PB0 76 个全保留。323 passed。
- **#54 output_writer/report_writer 分组 standard_code 同源 + 报告口径双轨**:废弃 `pipeline._layer_to_gis`(setdefault 把 BOM 1:n 三路塌缩成 BOITE 单路),改 `_code_to_gis_layer`(从 `feat.standard_code` 反查);output_writer/report_writer 三处查找 key 改 `standard_code`;report_writer `STANDARD_LAYERS` 加"机房" + 新增 `feature_type_counts`(中文,与 gpkg FEATURE_TYPE 同源)。gpkg 分表 BOITE 288→186/CABLE 0→145/机房 0→152,三方对账一致。补 8 条 layer_keyword(FLAT TYPE/AIGUILLAGE/BLOCKAGE/FACADE/FSC/CH IAM/CH INWI/NEW DUCT)。`layer_mapping.csv` 行11 补 gis_layer_type=机房。324 passed。
- **#55 实跑验证(2026-07-24,无代码变更)**:重跑 AGA 真实 DWG `AGA-Al Baraka TR2-含坐标系.dwg`,自动率 89.8%→**91.53%**(auto 486/531,复核 54→45:43 个"0"层 + 2 零碎制图层),健康 0.75。gpkg 9 表 531 要素完整,BOITE/CABLE/机房=**186/145/152** 三方对齐(counters.layer_* / feature_type_counts / gpkg 实测表)。残留确认:① shp BOITE 写入失败(A5 几何混合待修,gpkg 不受影响);② 7633 错误全 `missing_attribute`(golden 字段 CAD 无数据源,数据约束非能力缺陷,accuracy/consistency 错误=0);③ 拓扑端点引用 0/271(改进2 按前缀选目标类型待定);④ 36 条"0"层未分类线(A3 赛题约束留 review)。
- 本项目独立 venv `project/.venv`(Python 3.12.4)不再借 cadTogis;PowerShell `$PROFILE` 设 `$PY`/`$env:ODA_CONVERTER`(见 CLAUDE.md)。

## 最近进展(2026-07-23)

- **抽检闭环工具链全通(#52)**:`cad2gis/inspection.py`(正确率计算+规则回写+重跑复算)+`scripts/close_inspection_loop.py`(accuracy/apply/curve/heuristic-label 四子命令)+`tests/test_inspection.py`(44 测试)。补上 sample_for_inspection(生成CSV)与 active_learning(回写引擎)中间的胶水。AGA 端到端验证:sample 739要素抽58条→heuristic-label 代理标签(35对/23错)→baseline 60.3%→curve 重跑出 before→after。
- **关键诚实发现**:启发式标签器能判对错(evidence 驱动)但**不给正确类型**(CORRECT_TYPE 留空),所以启发式下 curve delta=0——规则回写必须靠人工填 CORRECT_TYPE。模拟规则组人工修正(CH IAM/CH INWI 人井→技术点)后:curve **before 72.4%→after 75.9%(+2,+3.5pp)**。
- 抽检闭环工具已就位:`scripts/sample_for_inspection.py` 跑一次 pipeline→分两批(自动接受 review_required=False / 复核 =True)按 feature_type 分层抽样→导待标注 CSV。摩洛哥 AGA 实跑验证:739 要素,auto 694/review 45(#54 补规则后,原 auto 685/review 54)。
- 三组分工落地:数据组(填 CSV 算抽检正确率)→ 规则组(IS_CORRECT=0 行调 `active_learning` 闭环回写)→ 校验组(xlsx 校验规则补 `design_checker` 出规则符合率)。详见 `docs/_draft/项目全景导览.md` §9。**规则组闭环现已可一条命令跑**:`close_inspection_loop.py curve --input <cad> --csv <filled.csv>`(临时 config 副本重跑,不污染真 config)。
- 关键口径:`feature_type` 是中文细类型名(光缆/机房/箱体...)+ IGNORED_LAYER/未分类点线,非 8 标准层名;抽检排除 IGNORED_LAYER。
- ODA 环境变量已设注册表(用户级 `D:\Tools\ODAFileConverter\ODAFileConverter.exe`),但当前会话继承不到——**重启 Claude Code 会话**后 `--input *.dwg` 直接可用;临时可 `ODA_CONVERTER=... python ...` 注入,或 $PROFILE 已设 `$env:ODA_CONVERTER` 直接用 `$PY`。
- output_writer 遗留:按"层"写 shp 时线/面几何混入同一文件报错(non-point to point shapefile,A5),不影响抽检(读 ctx),批量入库/演示产物前要查。待修(B2)。
- 新增导览文档:`docs/_draft/项目全景导览.md`(12 节,含阅读顺序/概念词典/三别踩口径/组会问答)。

## 下一步(按优先级)

1. **抽检闭环数据组填真标签(当前正事)**:工具链已通(#52),现在缺**人工填的真实 CORRECT_TYPE**。数据组用 `sample_for_inspection.py` 抽 150 条人工标注(尤其 review 批的几何兜底行)→ `close_inspection_loop.py accuracy` 出真基线 → `curve` 跑提升曲线。启发式标签只能验证链路闭合,真正确率数字必须人工填。
2. **qgis_plugin**(竞赛展示硬通货):QGIS 插件 GUI。本机未装 QGIS/PyQt5。拆"现在可测的 adapter+骨架+测试"+"等环境的 PyQt 胶水"。UI 只调 `cad2gis/*` 核心逻辑,不实现算法。
3. **印尼泛名层**(可选,冲数字):非规则可解。报告诚实区分摩洛哥(91.53% 有 CODE)vs 印尼(58.6% 泛名层无解)。
4. **output_writer shp 几何混合 bug(A5/B2)**:批量/演示前修——写 shp 前按 `geom_type` 二次拆 `<layer>_line/_polygon/_point.shp`。

## 关键约束(别踩)

- `.env` 含真实 PPIO API key,`.gitignore` 已忽略,push 前确认没提交。
- `data/cad_input/` + `data/reference/` 含真实摩洛哥运营商(UNIFIBER)数据,公开仓库前确认脱敏(用户已选择先入库,公开前补脱敏)。
- `alt_impl/` 已删除;融合方式 = 直接改我们 `cad2gis/*` 代码,不 import 队友。
- 用户排版偏好:紧凑输出,短表格少加粗,反感折行错位。

## 去哪看详情

- **卡点/难点/待办/解法集中清单:`docs/progress/ISSUES.md`(2026-07-24,答辩排期看这个)**
- 全量进度 + 卡点:`docs/progress/project_status.md`
- 逐项变更:`docs/progress/CHANGELOG.md`(#1-#57)
- 自动率口径细节:本文件 §"已解决的核心难点 1"
- 印尼泛名层:本文件 §"仍存在的难点"
- 无配对数据口径:`docs/progress/project_status.md` §4.1
- 跑通命令:README §3
