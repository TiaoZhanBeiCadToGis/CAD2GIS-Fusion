# 项目卡点 / 难点 / 待办 / 解法清单(ISSUES)

> 截至 2026-07-24。本文件是"当前所有卡壳、难点、该做什么、怎么解"的集中清单,供组会/答辩/排期参考。
> 数字口径以本文件为准(已实跑核实)。详情关联:`project_status.md`(全量进度)、`HANDOFF.md`(速览)、`CHANGELOG.md`(#1-#54)。
> 2026-07-24 #54:修 output_writer/report_writer 分组与统计的 standard_code 同源(BOM 1:n 不再塌缩)+ 报告口径双轨(新增 feature_type_counts 中文对账)。gpkg 分表 BOITE/CABLE/机房 从"全挤 BOITE 288"修正为 186/145/152。**#55 实跑验证(2026-07-24 重跑 AGA 真实 DWG):自动率 89.8%→91.53%(复核 54→45),BOITE/CABLE/机房=186/145/152 三方对账一致(counters/feature_type_counts/gpkg 实测)。**
> 分类色:🔴 技术可解该修 | 🟡 需外部输入卡人 | ⚫ 赛题约束不可解(别投入,报告诚实说明)。

---

## A. 卡点 / 难点(7 项,按"能否解"分三类)

### 🔴 A5. output_writer shp 几何混合 bug(non-polygon to POLYGON)[gpkg 分组 bug 已 #54 修,shp 几何混合仍待修]

- **位置**:`cad2gis/output_writer.py:308-343`(`write_shapefile_by_layer`)
- **现象**:按图层分组写 shp,ESRI Shapefile 要求单文件单几何类型。同层混了 LineString+Polygon(如 layer_map=None 的原始 BOM 层)时 `gdf.to_file(driver="ESRI Shapefile")` 抛异常,代码 `except Exception... continue`(L341-343)静默跳过该层 → **shp 缺层不报错**。
- **影响**:不影响抽检(读 ctx 不读 shp),但批量入库/演示产物会缺层,评委查会发现。layer_map 正确配置时(BOM 已 #51 分流到 BOITE/CABLE/机房三路)不触发,但未配置层名场景会触发。
- **已尝试**:**#54 修复了相邻的 gpkg/shp 共用分组 bug**(详见下条),但 A5 本身(shp 几何混合 except-continue 静默跳过)未修,仍待修。HANDOFF 标"待修"。
- **解法**:写 shp 前按 `feat.geometry.geom_type` 二次拆分,同层拆成 `<layer>_line.shp` / `<layer>_polygon.shp` / `<layer>_point.shp`。改 L335-343 循环体。
- **工作量**:0.5 天 + 1-2 个测试用例。
- **验收**:构造混合几何层写入不报错不跳过,每个几何类型独立 .shp。
- **本次 #54 相邻修复(已落地,gpkg 路径)**:`pipeline.py` 的 `_layer_to_gis` 用 `setdefault` 把 BOM 1:n 三路分流(行22-24)塌缩成 BOM→BOITE 单路,CABLE/机房被丢 → 连累 `counters.layer_BOITE=288`(含本该 CABLE/机房的)、gpkg 分表全写 BOITE 表、design_checker 全按 BOITE 校验。规则引擎本身分流是对的(gpkg FEATURE_TYPE 正确),只有侧链错。**解法**:废弃 `_layer_to_gis`,改 `_code_to_gis_layer`(从 `feat.standard_code` 反查标准层),统计/分表/校验三处同源;`report_writer` 新增 `feature_type_counts`(中文,与 gpkg FEATURE_TYPE 同源)解决英文层名 vs 中文要素名口径分裂。**实测**:gpkg 分表 BOITE 288→186 / CABLE 0→145 / 机房 0→152,三方对账一致,324 passed 无回归。

### 🔴 A7. qgis_plugin 未开发(目录都不存在)

- **位置**:`qgis_plugin/`(README §11 列了但实际没建,已核实)
- **性质**:竞赛展示硬通货。本机未装 QGIS/PyQt5。
- **影响**:竞赛演示少一个 GUI 交互界面(services API 有浏览器上传表单 #50,但 QGIS 插件是更专业的展示)。
- **解法**:拆两段——
  1. 现在能测的 `qgis_plugin/adapter.py`(包装 `pipeline.run()` 成可测函数,纯 Python 可 pytest,不依赖 QGIS)+ `__init__.py` + `tests/test_qgis_adapter.py`;
  2. 等 QGIS 环境再接 PyQt 胶水(`plugin.py` / `ui_converter.py`)。
  UI 只调 `cad2gis/*` 核心逻辑不实现算法(README §12 职责边界)。
- **工作量**:adapter 1-2 天,PyQt 胶水 2-3 天(装环境另算)。
- **验收**:adapter 包装 run() 成可测函数,pytest 覆盖。

### 🟡 A6. 抽检闭环缺人工真标签(启发式不给正确类型)

- **位置**:`cad2gis/inspection.py`(`heuristic_label_row` L364-388、`errors_to_corrections` L242)
- **现象**:#52 工具链全通(inspection.py + `scripts/close_inspection_loop.py` + 44 测试),AGA 端到端验证:sample 739 要素抽 58 条 → heuristic-label 35 对/23 错 → baseline 60.3%。**但启发式标签器只判对错、`CORRECT_TYPE` 恒留空** → `errors_to_corrections` 从 IS_CORRECT=0 行生成规则时因 CORRECT_TYPE/CORRECT_CODE 空 → 生成 0 条规则 → **curve delta=0**。
- **性质**:工具就绪,缺人填真标签。当前所有"正确率"都是代理/模拟(模拟人工修正后 72.4%→75.9% +3.5pp 只验证了链路物理闭合,非真实)。
- **影响**:真正确率数字(竞赛硬通货)出不来。
- **解法**:数据组用 `scripts/sample_for_inspection.py` 抽 150 条(重点 review 批 45 条几何兜底行 + auto 批抽查),人工填 IS_CORRECT+CORRECT_TYPE+CORRECT_CODE → `close_inspection_loop.py accuracy` 出带 Wilson 95%CI 真基线 → `curve --write` 持久化到真 config。
- **工作量**:标注 1-2 天(数据组),跑闭环 0.5 天(规则组)。
- **验收**:CSV 三列非空 150 条 → accuracy 出 Wilson CI → curve --write 输出 before→after 并持久化。

### ⚫ A1. 印尼泛名层 Line(2211)/Core(421)无语义线索

- **现象**:印尼 Gorontalo DWG 的 Line 层 2211 条 + Core 层 421 条,无 CODE、无 text、无 xdata、无块属性,纯几何线条。自动率 58.6% 的剩余 2874 条复核里这是大头。Base Map 3237 条已 ignored 过滤(#51),但这俩层是真实通信要素不能 ignored。
- **性质**:赛题约束/数据缺失,规则无解。不是能力缺陷,是输入数据本身不带语义。
- **影响**:印尼自动率封顶 ~58.6%,无法再升。
- **已尝试**:#43 TEXT 预关联(印尼 TEXT CODE 极少无效)、#42 layer_keyword(泛名层无词可命中)、几何兜底(只分点线面分不出 BOITE/CABLE/PTECH)。
- **解法**:报告诚实区分摩洛哥(91.53% 有 CODE 可救)vs 印尼(泛名层无解留 review)。可选冲数字:改 LLM 触发策略为"未命中也触发"(当前仅 conf<0.6 触发,印尼这些是 conf=0 完全未命中)——改 `cad2gis/semantic_mapper.py` + `config/llm_prompts.yaml`,但属 LLM 猜测风险高。

### 🔴 A2. CODE 提取率(摩洛哥,9.9%→14.3%)—— 实测根因是正则噪声 + 关联错对象,改进1已落地

- **现象**:摩洛哥 AGA 实测图元构成:TEXT 505 / LWPOLYLINE 254 / LINE 140 / INSERT 108 / POLYLINE 37。CODE 提取只发生在 `input_parser._extract_insert_entity`(只扫 INSERT 块属性),加上 `annotation_processor.link_codes_to_primitives`(#43 TEXT 预关联),最终 9.9%(改进1 前基线;改进1 后 14.3%,见"当前状态")。
- **性质**:技术**部分可解**,之前的"天花板/CAD 标注密度上限"判断被实测推翻。
- **实测根因(2026-07-24 诊断)**:
  1. **INSERT 路径**:108 个 INSERT 里 77 个有 attribs、39 个命中 CODE(5.3%),这是该有的都有,榨干了。
  2. **TEXT 路径**:55 个 TEXT 命中 CODE,但其中 **18 个是 `Distribution-1/2` 假码**(英文单词被正则 `[A-Za-z]{2,4}\d{2,}` + 带连字符分支误收),真 PBO 系列 CODE 仅 37 个。**正则太宽吃噪声**。
  3. **关联命中率 100%(55/55,5 米容差够,距离 0.76-1.41m)**——不是关联保守。**但 55 个 CODE 全关联到 LINE 图元**(LINE 数量多且离标注最近),而 PBO CODE 语义上该挂给箱体 INSERT。**关联对了空间、错了对象**,导致 topology 引用字段基本废了。
- **影响**:topology 引用字段 ORIGINE/EXTREMITE 仅 5/464 线(1.1%)填上;孤立性检查仅 5.4/6.6 设备生效;golden 业务字段(CAPACITE/NB_FIBRE/LONGUEUR 等)运行时未填满(layer_fields.json 已定义但无数据源)。假码 Distribution 还会污染分类和拓扑。
- **解法(按性价比)**:
  1. **正则白名单(高性价比,0.5 天,风险低)**:`_CODE_RE` 改成已知前缀白名单 `PBO|PM|BPE|BPI|PTO|CDI|BAT` 开头才收,直接杀掉 18 个 Distribution 假码。改 `cad2gis/input_parser.py:162` + `cad2gis/annotation_processor.py:53` 两处正则统一。质量提升(假码不再误导),数字可能略降但更诚实。
  2. **关联策略优化(中性价比,1 天,风险中)**:当前按"空间最近"全挂 LINE。优化为按 CODE 前缀选目标类型——PBO/PM/BPE 前缀优先找 INSERT/Point,CDI/CABLE 前缀找 LINE/POLYLINE;或挂 5 米内同前缀语义匹配图元。让 topology 引用能真正用上。改 `link_codes_to_primitives`。
  3. MTEXT 仅 1 个,不投。INSERT 块属性已榨干。
- **当前状态**:改进 1 **已落地**(2026-07-24)——`utils.py` 加 `DEFAULT_CODE_PREFIXES` + `build_code_regex` 白名单正则,`input_parser`/`annotation_processor` 共享,`default_config.yaml` 加 `code_prefixes` 可配(换数据改配置不改代码)。**实测效果:CODE 提取率 9.9%→14.3%(+4.4pp),18 个 Distribution 假码全清除,真 PBO/PB0 共 76 个全保留。323 passed 无回归。** 改进 2(关联策略:按前缀选目标类型,让 PBO CODE 挂箱体而非 LINE)待定。

### ⚫ A3. 摩洛哥 AGA 43 个"0"层

- **现象**:摩洛哥 AGA 有 43 个要素在 CAD 默认"0"层,无图层名语义。占 review 45 条里的主力,拖低自动率约 8pp。
- **性质**:赛题约束/CAD 默认层,规则无解。"0"层可能含真实要素也可能含制图辅助,无法凭图层名判断。
- **已尝试**:#49 版面过滤不收"0"层(因可能含真实数据保留不 ignored);几何兜底能分点线面分不出标准 8 层。
- **解法**:留 review 是正确决策(保留数据不误分类);抽检时重点标这 43 条人工定类型后回写规则(#52 已支持)。不建议改代码走猜测,风险高于收益。

### ⚫ A4. 要素级真精度不可得(无配对数据)

- **现象**:官方口径明确——4 份摩洛哥成品是"相似 GIS 参考"非配对真值(工程代号不一致、坐标差 80km),印尼无任何参考。precision/recall/F1/kappa 需要素级配对,永久做不了。`metrics.py` 的 `align_by_instance_code`/`align_by_geometry` 框架就绪但无配对数据可喂。
- **性质**:赛题约束不可解。已厘清(#46),不再列为待解锁卡点。
- **影响**:竞赛"90% 准确率"无法严格验证,不能宣称要素级精度数字。
- **解法**:已是最优路径。转三个间接佐证(规则符合率 + 抽检正确率 + 分布吻合度,均不依赖配对),报告主动讲出"无配对数据是赛题约束非能力缺陷"。不改代码改叙事。

---

## B. 立即要做的(优先级排序)

| # | 任务 | 优先级理由 | 依赖 | 验收标准 | 工作量 | 动哪 |
|---|---|---|---|---|---|---|
| **B1** | 数据组填人工真标签 → 出真正确率 | 竞赛硬通货,当前所有正确率都是代理 | 无(工具就绪) | CSV 三列非空 150 条 → accuracy 出 Wilson CI → curve --write 持久化 | 标注 1-2 天 + 跑 0.5 天 | 不改代码,产 `data/inspection/AGA_labeled.csv` |
| **B2** | 修 shp 几何混合 bug(A5) | 技术债 + 演示前置 | 无 | 混合层拆 `_line`/`_polygon` 各写,不跳过 + 测试 | 0.5 天 | `output_writer.py:335-343` + `tests/test_layer5_output_writer.py`。注:相邻的 gpkg 分组 bug 已 #54 修,B2 仅剩 shp 几何混合 |
| **B3** | qgis_plugin adapter + 骨架(A7) | 竞赛硬通货,先做不依赖环境的部分 | 无 | adapter 包装 run() 成可测函数,pytest 覆盖 | 1-2 天 | 新建 `qgis_plugin/adapter.py` + `__init__.py` + `tests/test_qgis_adapter.py` |
| **B4** | 文档数字同步(见 §D) | 口径一致,答辩前必做 | 无 | 全统一实测 passed / #1-#55 | 0.5 天 | README / project_status / HANDOFF / 全景导览 |
| **B5** | `scripts/batch_convert.py` | 演示加分,报告全量数据用 | B2(shp 修完批量才不缺层) | 跑通两份 DWG 产双格式 + 报告 | 0.5 天 | 新建 `scripts/batch_convert.py` |

---

## C. 竞赛关键数字与口径(诚实区分,答辩用)

### C1. 摩洛哥 AGA(主战场,有 xlsx 规则 + 有坐标系)

| 指标 | 最新值 | 来源 |
|---|---|---|
| 总要素 | 531(原 739,过滤 208 版面后) | #51 |
| 自动率 | **91.53%(486/531)** | #54(#51 时 89.8%,补 8 条 layer_keyword 后升) |
| 复核数 | 45(43 个"0"层 + 2 零碎制图层) | #54 |
| 健康评分 | **0.75**(字段检查评分封顶 0.2 后) | #51 |
| 抽检 baseline | 60.3%(启发式代理,非真值) | #52 |
| 模拟人工修正后 | 72.4%→75.9%(+3.5pp,模拟非真实) | #52 |
| instance_id 提取率 | 14.3%(改进1 白名单正则后,原9.9%) | #53 |
| topology ORIGINE/EXTREMITE | 5/464 线(1.1%) | #44 |
| gpkg 分表(BOITE/CABLE/机房) | 186/145/152(BOM 1:n 正确分流,#54 修;修前全挤 BOITE 288) | #54 |
| 未分类线/点 | 36/2(#54 补 8 条 layer_keyword 后;36 为"0"层数据缺失留 review) | #54 |

### C2. 印尼 Gorontalo(无规则文件)

| 指标 | 最新值 | 来源 |
|---|---|---|
| 总要素 | 6938(原 10175,Base Map ignored 3237 后) | #51 |
| 自动率 | **58.6%(4064/6938)** | #51 |
| 复核数 | 2874(Line 2211 + Core 421 泛名层为主) | #51 |
| 健康评分 | **0.93** | #51 |

### C3. 三个"漂亮但需诚实说明"的坑

1. **91.53% 是"自动接受率"不是"正确率"**——自动率高≠分对了,可能分错没人拦。正因如此才需要 B1 抽检填真标签。
2. **印尼 0.93 健康 > 摩洛哥 0.75**——看似印尼更健康,实因印尼要素要么自动接受要么 ignored,复核泛名层不产生字段 ERROR;摩洛哥 45 条 review + BOM 分类后字段空(ERROR 被封顶 0.2 才没刷穿)。**健康评分=结构性完整度,不等于分类质量**。
3. **印尼 58.6% 的泛名层无解**——Line/Core 无 CODE 无 text,留 review 是数据缺失非能力缺陷。报告必须诚实区分两国。

### C4. 为什么启发式下 curve delta=0

启发式标签器 `heuristic_label_row` 只判对错(evidence 驱动:语义命中→IS_CORRECT=1,几何兜底→IS_CORRECT=0)、**CORRECT_TYPE 恒留空**(不敢替人猜类型)→ `errors_to_corrections` 生成规则时需 CORRECT_CODE 或 CORRECT_TYPE 决定回写什么规则,空则生成 0 条 → 重跑无变化 → delta=0。**启发式只能验证链路闭合(工具能跑通),不能产生提升,必须人工给正确类型**。这是 #52 的关键诚实发现。

---

## D. 三组分工现状

| 组 | 当前正事 | 卡在哪 | 需谁配合 |
|---|---|---|---|
| **数据组** | sample 150 条人工标注,填 IS_CORRECT+CORRECT_TYPE+CORRECT_CODE | 工具就绪没人填——整个抽检闭环瓶颈 | 规则组给 CSV 模板说明(CORRECT_TYPE 取 `config/standard_categories` 的 name,如"机房/箱体/技术点") |
| **规则组** | 等数据组 CSV → accuracy 出真基线 → 补 `layer_mapping.csv`/`default_rules.json` → curve --write | 等数据组标签,当前只能用启发式验链路(已验证 delta=0 符合预期) | 数据组的标注 CSV |
| **校验组** | 摩洛哥 xlsx 校验规则全量转 `design_checker`(7 类+13 值域已有,xlsx 4.x 必填/跨字段逻辑可能还有未覆盖),输出"规则符合率" | xlsx↔design_checker 逐条核对(量大无技术难点) | 无,可独立做 |

---

## E. 文档不一致 / 过时(待修清单)

| # | 位置 | 问题 | 应改为 |
|---|---|---|---|
| E1 | `README.md` §2(L53)/§7(L223)、`project_status.md` §3(L33)、`项目全景导览.md` §0/§7、`HANDOFF.md` §一句话(L8) | 测试数写 261 passed(14 文件) | 实测 ~324 passed(15 文件);#52 记 305,#54 后 324 |
| E2 | `README.md` §13 标题(L333) "#1-#44"、§8 末尾 "#1-#51"、`项目全景导览.md` §7 "#1-#51"、`project_status.md` 多处 | 里程碑编号过时 | 统一 #1-#55 |
| E3 | `README.md` §11 | 列了 `qgis_plugin/` 含 `.gitkeep`,实际目录不存在 | 改"待创建",或建目录 + .gitkeep |
| E4 | `docs/fusion_stage1_compare.md`、`docs/fusion_analysis.md` §0 | 记的是 #48/#49/#51 前状态("我们无 HTML 报告/review_queue/CAD 审计/HTTP API"——已移植) | 加注"数据截至 #47,后续能力已提升" |
| E5 | `docs/progress/NEXT-STEPS.md` | 描述任务 1-10 初始分解(全已完成 #20-#35),没追 #36-#52 | 加头部重定向到 HANDOFF,或归档 |
| E6 | `CHANGELOG.md` #47 验证列 | "IMC" 笔误 | "IMB" |
| E7 | `project_status.md` §3 vs §4.3 | 261 vs 241 矛盾,且都过时 | 统一实测值 |

---

## F. 已厘清的非卡点(别再当问题)

- **要素级精度不可得**:赛题约束(无配对真值),非能力缺陷。已转 schema 一致性 + 分布对照 + 设计检查三间接佐证。不要再列"向赛方索要配对数据"。
- **印尼泛名层无解**:数据缺失,留 review 正确。报告诚实区分两国即可。
- **CODE 提取率(旧"天花板"判断已推翻)**:实测非 CAD 标注密度上限。改进1(白名单正则)9.9%→14.3% + 杀 18 个 Distribution 假码,改进2(关联策略:按前缀选目标类型)待定,见 §A2。
