# 卡点 / 难点 / 待办 / 解法（ISSUES）

> 所有卡壳和待办只在这一个文件。数字看 HANDOFF.md，历史看 CHANGELOG.md。
> 截至 2026-08-09。历史问题条目保留原始日期；当前数字以 `HANDOFF.md`、`INDONESIA_MIGRATION_REPORT.md` 和 `实验操作手册.md` 为准。分类：🔴 技术可解 | 🟡 需外部输入 | ⚫ 不可解 | 🆕 新识别

## 2026-08-09 印尼 v6 已处理项

- `SPLICING FDT` / `FDT LAYOUT` 已按详图证据处理；`FDT-ALL`、`FDT-01/02` 及其 TOPOLOGY 视图作为业务确认上下文。
- 从 `TEXT/MTEXT`、INSERT 块名/属性、图层名和空间布局确认设备；默认层 `0` 的表格/无语义线不再直接落入八大业务层。
- 未确认对象保留在 `CAD_LAYOUT`，文本保留在 `CAD_TEXT`；v6 业务对象 253/253 自动接受，复核队列 0。
- 仍需处理的技术覆盖缺口：222 个 `DIMENSION/LEADER/MULTILEADER/OLE2FRAME` 等未支持 entity，以及 3834 个源图缺失业务字段造成的设计检查错误。

> **当前开发入口（2026-08-09）**：本文件下方的技术问题、历史识别项和优先级表保留用于追溯，不覆盖最新指标。当前执行顺序、权威输出路径和验收标准以 `OUTPUT_CLEANUP_20260809.md` 与 `DEVELOPER_NEXT_STEPS_20260809.md` 为准；当前全量测试为 435 passed、31 warnings。

## 🔴 历史技术问题台账（部分已完成，后续用于泛化）

### A5. shp 几何混合 bug（0.5 天）✅
- **现象**：`output_writer.py` 写 shapefile 时同层 LineString+Polygon 混入 → `to_file(driver="ESRI Shapefile")` 抛异常 → `except: continue` 静默跳过该层，**缺层不报错**。
- **解法**：写 shp 前按 `geom_type` 拆分 `<layer>_point/_line/_polygon.shp`；用 `warnings.warn` 替代静默吞异常。
- **验证**：AGA 实测 BOITE 层拆为 3 文件 + 389 tests 全绿（#60, 2026-07-30）。

### A7. qgis_plugin 未开发（1-2 + 2-3 天）
- **现象**：`qgis_plugin/` 目录不存在。竞赛缺 GUI 交互界面。本机未装 QGIS/PyQt5。
- **解法**：拆两段——① 先做 adapter（包装 `run()` 成可测函数，纯 Python + pytest）；② 等 QGIS 环境接 PyQt 胶水。
- **验收**：adapter pytest 覆盖。

### A2. CODE 关联策略（1 天）
- **现象**：PBO/PM/BPE 等箱体 CODE 按空间最近邻关联到 LINE（入户缆）而非 INSERT/Point（箱体）→ 拓扑端点引用 0/271。
- **当前**：#53 白名单 + #56 两阶段提取后 INSTANCE_ID 22%、CODE 14.3%。关联策略（改进 3）是最后一步。
- **解法**：改 `link_codes_to_primitives`，按 CODE 前缀选目标几何类型——PBO/PM/BPE→INSERT/Point，CDI→LINE，BAT→Polygon。
- **验收**：端点引用从 0→正数 + 5 单测。

## 🟡 历史外部输入记录（仍需人工数据时参考）

### A6. 抽检缺人工标签（新批次 85 条，42 条已预标，43 条待 GIS 组）
- **已完成**：2026-08-02 新批次——`sample_for_inspection.py` 跑 AGA 生成 85 条（auto 40 + review 45）。人工预标 42 条：32 条 IS_CORRECT=1（场景 A）、3 条 IS_CORRECT=0（BOM LineString 缺 subtype_inference→箱体，应为光缆）、7 条 IS_CORRECT=2（5 条模糊图层 + 2 条制图元素）。
- **待做**：GIS 组 QGIS 看图标注 43 条 0 层要素（36 线 + 7 面）→ 填 CSV → 跑 `accuracy`/`apply`/`curve`。
- **降级方案**：GIS 组卡壳时——LLM 预标 + 人确认（方案 B）/ heuristic-label 机械基线（方案 C）/ 0 层全标 2 先出明确层正确率（方案 D）。
- **后续**：印尼单独抽 50 条（见 H2）；摩洛哥再扩到 150-200 收窄 CI。

## ⚫ 当前边界与不应强行修复项

| 项 | 根因 | 处置 |
|---|---|---|
| A1. 印尼 Line/Core 泛名层（2211/421） | 无 CODE/text/xdata，纯几何 | v6 不强行分类，保留 `CAD_LAYOUT`/证据；需要补充源图或人工样本时再晋级 |
| A3. 摩洛哥 43 个"0"层 | CAD 默认层无语义 | 留 review（不 ignored，保留数据） |
| A4. 要素级真精度 | 官方只给相似参考，无配对真值 | 转 schema+分布+设计检查三间接佐证 |
| H9. CODE 提取率天花板 ~15% | INSERT(108)+TEXT(506)+XData(0) 三源穷尽 | 文档化诚实说明 |
| 行政字段 ~40 个 | CAD 无数据源（块属性仅 7 key，XData 0，golden 证实项目级常量） | HTML 报告已三分类文档化（#57），需业务库 JOIN |

## 🆕 2026-07-29 历史识别记录（10 项）

| # | 问题 | 严重 | 解法 |
|---|---|---|---|
| H1 | BOM 修正 curve 验证——#59 改规则影响 7 要素（BOM Polygon→箱体），before→after 86.8%→100% | ✅ | curve 验证完成（2026-07-30），+13.2pp |
| H2 | 印尼零抽检——86.8% 只代表摩洛哥，答辩穿帮 | 🔴 | 印尼单独抽 50 条（1 天） |
| H3 | 关联策略阻塞 topology——端点 0/271，同 A2 | 🟡 | 见 A2（1 天） |
| H4 | 文档数字大面积过时——历史条目中的测试/自动率与当前复跑不一致 | ✅ | 当前值已同步到印尼 v6 100%（253/253 确认业务对象）、AGA 173/173（2026-08-09） |
| H5 | 健康评分叙事——印尼 0.93 > 摩洛哥 0.75 评委必误解 | 🟡 | README 已加粗警告，PPT 单页未做 |
| H6 | services 真实 DWG 全链路未测 | 🟡 | curl 上传 AGA.dwg 验证（0.5 天） |
| H7 | IS_CORRECT=2 硬骨头——43 条(85 条新批次中 51%),0 层要素必须 QGIS 看图 | 🟡 | 新批次已生成,42 条已预标,43 条等 GIS 组 |
| H8 | shp 缺层静默失败——except-continue 吞异常 | ✅ | 含在 A5 修复（2026-07-30） |
| H10 | 跨数据集能力陈述缺失——两国自动率差 33pp | 🟡 | README 已加"能力诊断"段 |

## 历史优先级排期（当前顺序见开发者交接文档）

| 优先级 | 任务 | 工作量 | 理由 |
|---|---|---|---|
| P0 | H5: 健康叙事 PPT 单页 | 0.25 天 | 评委必误解；README 已做 |
| P1 | 人工复核 46 条 IS_CORRECT=2 + 跑 accuracy | 0.5 天(人等数据组) | 出 v3 正确率基线 |
| P1 | H2: 印尼抽检 50 条 | 1 天 | 正确率只代表摩洛哥 |
| P1 | A2/H3: CODE 关联策略 | 1 天 | 拓扑引用 0→正数 |
| P2 | A7: qgis_plugin adapter | 1-2 天 | 加分项 |
| P2 | H6: services 真 DWG 验证 | 0.5 天 | 演示稳定性 |
| P3 | H7+扩样本到 200 | 1-2 天 | CI 收窄，加分 |

## 🆕 2026-08-11 重大发现：CAD 图纸分物理平面图与原理图两个区域

- **发现**：AGA 一张 CAD 图纸内同时包含**上半截物理平面图**（实物光缆/电杆/箱体，有真实坐标）和**下半截原理图**（ODF 端子接线图 + 图例 + 说明文字）。Y 坐标中位数自动分界检测实测：**Y=3706434**，上半截 269 图元、下半截 270 图元。
- **影响**：下半截原理图区的 0 层 LINE/POLYGON 无图层语义，走 `geometry_pattern` 兜底 → 被误判为 CABLE/机房。这是 AGA 输出中 CABLE 含原理线、ODF 逻辑框被标为"机房"的根因。
- **当前覆盖**：队友的 `preprocessor.py` 只处理了"连着 ODF 框的 BOM 层线"→ 标记 `INTERNAL_SCHEMATIC` → `SCHEMATIC_LINK`（仅 9 条），未做通用空间分区。
- **已做**：`sample_for_inspection.py` 已加入 Y 坐标自动分界 + `--physical-ratio` 参数，确保抽检样本集中在物理区。
- **待做**：pipeline 层面接入空间分区——preprocessor 阶段自动检测 Y 分界线，下半区 0 层图元统一标 `layout_role` 或直接路由到 SCHEMATIC_LINK/CAD_LAYOUT。
- **详细方案**：`docs/archive/plans/空间分区_物理图原理图分离方案.md`

## 已厘清（别再当问题）

- **要素级真精度**：无配对数据，赛题约束非能力缺陷。转间接佐证。
- **印尼泛名层**：数据缺失，留 review 正确。
- **CODE 天花板**：三数据源穷尽，14.3% 接近 CAD 标注密度上限。
- **行政字段**：CAD 无数据源，HTML 报告已三分类文档化（#57）。
- **启发式 delta=0**：启发式标签不给 CORRECT_TYPE → 0 规则可生成。这是设计行为非 bug，规则回写必须靠人工。
- **91.53% 是"自动接受率"非"正确率"**：自动率高≠分对了，可能分错没人拦——所以需要抽检。
- **印尼 0.93 > 摩洛哥 0.75**：评分偏倚——印尼泛名层沉默不报错，摩洛哥严格检查。健康 ≠ 分类质量。

## 文档不一致（待修）

## 2026-08-09 输出整理后的权威口径

- `data/output/final/AGA/` 和 `data/output/final/Gorontalo/` 是当前交付候选；`data/output/inspection/` 是固定抽检材料；历史 `validation_*` 位于 `data/archive/output_cleanup_20260809/`。
- AGA `173/173`、印尼 `253/253` 的 100% 只表示“已确认业务候选的自动接受率”，不是全量 CAD 正确率。当前报告仍分别记录 3078 和 3835 个验证错误。
- 下一步最高优先级是关闭占用印尼旧 GPKG 的程序、验证 canonical GPKG，然后建立人工 ground truth；在此之前不要把 100% 写成“转换正确率”。
- 具体清单和迁移步骤见 `docs/progress/OUTPUT_CLEANUP_20260809.md`。

| # | 位置 | 问题 | 应改 | 状态 |
|---|---|---|---|---|
| E1 | README + 全景导览 | 测试数过时（261） | **387** | ✅ |
| E2 | README + 全景导览 | 里程碑过时（#1-#51） | **#1-#59** | ✅ |
| E3 | README §11 | qgis_plugin/ 列了但不存在 | "待创建" | ✅ |
| E4 | fusion_* 两个文件 | 记的是 #47 前状态 | 加注"截至 #47" | ✅ |
| E7 | project_status.md §3 | 数字矛盾且过时 | 已归档 | ✅ |
| E5 | README | 历史运行 91.53% 与当前过滤后复跑值不一致 | **89.91%（383/426）** | ✅ |
| E6 | CHANGELOG #47 | "IMC"笔误 | "IMB" | 🟡 |
| E8 | 旧 ISSUES §C1 | instance_id 两行（14.3%/22%）并存 | 保留 22%，删除线 14.3% | 🟡 |
