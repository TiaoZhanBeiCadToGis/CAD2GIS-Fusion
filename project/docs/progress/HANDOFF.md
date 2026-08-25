# 会话恢复速览（HANDOFF）

> **2026-08-25 摩洛哥正式成果（当前最高优先级）**：摩洛哥 AGA 已按项目短码统一为 `AGA-ALB-TR2`，正式入口为 `data/output/final/Morocco/gpkg/AGA-ALB-TR2.gpkg` 与 `data/output/final/Morocco/Shape/AGA-ALB-TR2.qgz`。本次完整 DWG 重跑得到八层业务对象 124 个：SITE 1、BOITE 46、PTECH 0、IMB 17、CABLE 25、INFRASTRUCTURE 34、ZPM 1、ZNRO 0；锁定样本为 **28 PASS / 0 REGRESSION / 0 DATA_ERROR**，严格交付校验全部通过。QGIS 3.44 已从正式目录重载 QGZ 并生成预览，八层数据源使用相对路径。正式业务 GPKG 只保留赛方字段；自动分类证据和过程字段保存在独立 audit GPKG，不混入正式属性表。

> **2026-08-22 锁定样本回归（当前最高优先级）**：当前只对摩洛哥执行属性填写和阻断回归。Morocco GT `data/ground_truth/morocco/v1` 含 28 个 GIS 确认对象；快速和完整 DWG 重跑均为 **28 PASS / 0 REGRESSION / 0 DATA_ERROR**。入口：`scripts/run_regression_suite.py`。Indonesia GT 仅诊断，拓扑关系解决前不做属性回填、不阻断摩洛哥，也不自动提升 ZPM/ZNRO 候选。

> **2026-08-20 更新（优先于下方历史 v6 口径）**：当前固定成品目录为 `data/output/final/Morocco` 与 `data/output/final/Indonesia`；本轮同步到 D 盘正式项目后完整测试为 **482 passed**（63 warnings）。五区空间分区、图例/原理图证据回填、BOITE/PBO/PTECH 后处理、FDT 多端口轮廓保真及本轮杆/吊线拓扑边界均已接入。团队开发必须阅读仓库根 `skills/cad2gis-semantic-enrichment/SKILL.md`。正式成品仍须按最新裁决重跑，不能把旧 `AGA/Gorontalo v6` 或旧“移除杆/吊线”中间结果当最终目录。

> **2026-08-21 重跑验证（覆盖「待重跑」口径）**：摩洛哥 AGA 重跑 → `10070747_m27/m29` 图例符号从八层+复核队列消失、`100712D0` 生成 2 条 `CABLE_SPLIT_CANDIDATE`；印尼重跑 → CABLE 不再连 PTECH（错位消除，`no_coded_business_devices`），但正确 CABLE→BOITE 仍为 0（BOITE CODE=0/45，A2/H3 待解）；`CODE_PTC=0`（杆全无编号，正确不编造）；印尼 DXF 声明 EPSG:3857 自动重投影 4326。

> **2026-08-20 队长最新裁决（覆盖旧 #78 口径）**：① 印尼真实电杆保留为 `PTECH/APPUI`，但不是光设备、不得作为 CABLE 端点；② sling wire 选择 A，保留为 `INFRASTRUCTURE/AERIEN` 钢缆支撑构件，标记 `NON_ROUTING_SUPPORT`，不写 ORIGINE/EXTREMITE；③ 光箱挂杆沿用正式字段 `BOITE.CODE_PTC`，只接受唯一近邻且有源杆号的关系；④ 摩洛哥 ZPM 的 #79 处理不变，ZNRO 置空。

> **最新权威结果（2026-08-09 v6）**：印尼独立 profile 已完成一轮最小修复。当前业务对象为 253 个，253/253 自动接受，复核 0；这只表示“确认后的业务对象”通过自动门禁，不表示所有 CAD entity 都被强行分类。证据/版面对象仍保留，健康评分 0.730。

> **最新产物**：印尼 GPKG `data/output/final/Gorontalo/gpkg/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.gpkg`；审计 JSON `data/output/final/Gorontalo/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO_report.json`；规则复跑使用的 DXF 位于本机归档 `data/archive/output_cleanup_20260809/validation_20260809_indonesia_profile_v4/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dxf`。

> **转换器事实**：本轮 v6 是已保存 DXF 的规则复跑；当前环境未发现可执行的 AutoCAD/ODA/LibreDWG，不能误报为新一轮 DWG→DXF。Unicode 路径修复仍保留在 `dwg_converter.py`。

> **摩洛哥回归**：canonical 输出 `data/output/final/AGA/` 保持 173/173 确认业务对象自动接受、复核 0、健康 0.750，说明印尼规则没有串入摩洛哥 profile。

> 新对话开场先看这个。数字在这，问题在 ISSUES.md，历史在 CHANGELOG.md。协作规则见 `docs/协作开发指南.md`。口径细节看 memory/。
> 最近更新：2026-08-20

> 转换器口径补充：`validation_20260808/` 与 `manual_dxf/` 是历史转换器复验产物；本次印尼 v6 使用已保存 DXF 做规则复跑，当前环境未发现可执行的 AutoCAD/ODA/LibreDWG。`dwg_converter.py` 的 AutoCAD Unicode 路径 `try-except` 修复仍保留。

## 一句话

电信 CAD（DWG/DXF）→ GIS 转换，FTTH 光纤到户，挑战杯竞赛。11 阶段流水线 + 规则主链/可插拔 LLM 增强；完整数字以 canonical 审计报告为准。

## 当前数字（只在这改）

| 指标 | 值 |
|---|---|
| 测试 | **583 passed**（75 warnings；使用仓库内已忽略 basetemp，反馈日志测试前后哈希一致） |
| 摩洛哥 AGA 历史基线 | 1046 CAD entities；173 个确认业务对象；**173/173 自动接受**；健康 0.750；验证错误 3078；这些数字不等于新模板成品的人工正确率 |
| 摩洛哥 ZPM/ZNRO（#79） | 2026-08-20 起 ZPM 由 "outline" 层四条线四边形组装（面积≈8436 m²，`SOURCE_HANDLE` 含 10071200/10071201/100711FF/100711FE），ZNRO 置空；不再从图框/图例框推断 |
| 摩洛哥 AGA GPKG/QGZ | `data/output/final/Morocco/gpkg/AGA-ALB-TR2.gpkg`；`data/output/final/Morocco/Shape/AGA-ALB-TR2.qgz`；正式八层共 124 个对象，另有独立 `audit/AGA-ALB-TR2-audit.gpkg` 保存过程证据 |
| 印尼 Gorontalo 模板成品 | `data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz`；旧“移除电杆/吊线”的成品口径已作废：真实 POLE 应输出 PTECH/APPUI，SLING WIRE 应输出 INFRASTRUCTURE/AERIEN 且不参与路由拓扑；**最终成品待按正式参数重跑**；CRS 已由 DXF GEODATA 声明 EPSG:3857 并自动重投影 4326 |
| 人工抽检基线 | **校对4.0.1 已复核：46/46 = 100%**（59 条中46条有确定结论、13条不确定不计入分母、0条确定错误；95% CI 92.3%~100%）。这是摩洛哥固定抽检基线，**不是 FROZEN ground truth，也不能替代新模板成品复核** |
| FROZEN ground truth | Morocco `data/ground_truth/morocco/v1` 已建立：28 个确认对象，锁定表 SHA-256 见 manifest；Indonesia `v1` 仅诊断、延期非阻断 |
| 历史拓扑端点引用（v6） | AGA **84/358**（179 线，23.5%）；Gorontalo **0/13282**（6641 线），仅为旧基线。当前代码已隔离 CABLE/INFRASTRUCTURE 端点类型并跳过 sling wire；2026-08-21 印尼重跑 `endpoint_linking.skipped_reason=no_coded_business_devices`（BOITE CODE=0，端点引用仍为 0） |
| services | FastAPI #50（真实 DWG 全链路未测） |
| qgis_plugin | 未开发 |
| ⚠️ 健康评分口径 | 本次 Gorontalo 0.730、AGA 0.750；字段缺失/数据集差异会影响评分，健康 ≠ 分类质量 |

## 最近进展

> 下方 #64–#73 是历史开发记录，保留用于追溯。

**#73 CAD 图纸物理/原理图分区发现（08-11）**：AGA 实测 Y=3706434 分界线，上半物理 269 图元 + 下半原理图 270 图元。原理图区几何尺寸不重要，仅拓扑连接关系有价值。方案文档 `docs/archive/plans/空间分区_物理图原理图分离方案.md`（3.25 天）。当前五区检测已正式进入主流水线。

**#74 抽检4.0 + 评估框架 + 知识文档（08-12）**：
- 校对4.0：空间分区采样 59 条（物理区 40 + 原理图区 19），49 条预标正确，10 条待 GIS 组确认。产物：`data/output/inspection/v4/校对4.0.csv` + 待确认10条子集。
- 知识文档：`docs/captain/features/` 下新建三份——CAD 图纸功能区划分（§零追加到拓扑关系说明）、图例信息价值与再利用方案、转换质量评估框架（回答队友”正确率机制咋建立”）。
- 队友 main 分支声称”严格按八大类区分”的版本尚未拉取验证。

**#75 校对4.0.1 人工复核 + v4 正确率基线（08-14）**：`校对4.0.1.xlsx` 人工复核完成（黄=二次修改、灰=一次校对标1确认）。59 条：46 定论全对 + 13 不确定 + 0 错 → **46/46 = 100%**（95% CI 92.3%~100%）。分层：光缆 18/18、功能连接 9/9、箱体 19/19。13 条不确定全在原理区/图例（物理实体复用 6 + 纯逻辑示意 4 + 图例残留 2 + 文字几何误识别 1），物理区零错零不确定。同步 ISSUES 记录「空间分区一刀切」修正（原理区混物理实体复用，按物理属性分）。产物：`data/output/inspection/v4/校对4.0.1.csv` + `校对4.0.1_accuracy.json`。

**#64 图例符号过滤 + BOEDER 正则修复 + 干净抽检 CSV（08-07）**：固定 AGA 图例过滤仍保留；本轮另增加不依赖坐标的 BOM 正交网格检测，详见 `AGA_MOROCCO_RULE_KNOWLEDGE.md`。

**#66 摩洛哥版面/块名规则修复 + 标准空层输出（08-08）**：`New Duct + FDT1111` 由 PTECH 修正为 BOITE；普通 `New Duct` 改为 INFRASTRUCTURE。BOM 密集表格网格标记为 `TABLE`，208 个图元不再误进 BOITE/CABLE。AGA 重新运行得到 218 个业务要素、43 个待复核；GPKG 显式建立 IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM（另保留机房与未分类线）。

**#69 摩洛哥 Cable FO 表与 ODF 内部示意线修复（08-09）**：预处理器跨 `BOM` 与 `0` 图层识别密集表格，精确过滤 27 条 Cable FO 表竖线；新增表格引线与重复 ODF 框内部示意线角色，并在规则引擎中统一过滤 `REFERENCE_LEADER/INTERNAL_SCHEMATIC`。AGA 重跑：539/506 → 579 清洗 → 173 业务要素，自动接受 166/173=95.95%，复核 7 个 ODF 面；BOITE/CABLE/机房/未分类线=95/71/7/0，拓扑 121 节点/71 边。7 个 ODF 面保留并带 `ODF01`–`ODF07` 标注，灰色 Rack→ODF 示意线和 Cable FO 表竖线不进入 CABLE。新增报告分项 `structural_score` 与 `attribute_completeness_score`，不篡改原综合健康评分口径。

**#65 Unicode 路径兼容 + 两国 DWG 复验（08-08）**：`dwg_converter.py` 写 AutoCAD `.scr` 时，目标路径含中文会触发 `UnicodeEncodeError`；现用局部 `try-except` 将脚本目标切换到 ASCII 临时路径，转换后回写原路径，正常 ASCII 路径行为不变。新增中文文件名/输出目录回归测试。该阶段曾通过 **418 passed**；本轮增加规则、版面和空层回归后为 **421 passed, 1 skipped**。真实 DWG 通过显式 ODA 路径复验，结果已写入 `data/output/validation_20260808/`；本轮另以 AutoCAD accoreconsole 成功生成 AGA DXF 并完成规则重跑。

**#63 早期人工复核（08-02）**：人工复核暴露 BOM LineString 类型误判、模糊图层和制图元素污染。这些结论后续进入规则、空间分区和图例过滤；当前 GT 与签字材料由 GIS 组在仓库外管理。

**#62 拓扑线buffer搜索（07-31）**：`link_endpoints_to_devices` 改线 buffer 搜索替代端点搜索——buffer 全线 25m→设备点投影→按投影位置分配 ORIGINE/EXTREMITE。解决 CAD 制图误差（端点距设备中位 22m）致旧端点搜索填表率 0。AGA 实测 0→**169 端点**（271 线，62.4% 至少一个端点有引用）。+4 新测试，405 passed 零回归。

**#62 CODE 关联策略（07-31）**：`link_codes_to_primitives` 按 CODE 前缀选目标几何类型——PBO/PM/BPE/BPI/PTO→Point(箱体)、CDI→LineString(光缆)、BAT→Polygon(建筑)。+12 测试。

**#61 抽检扩样 + AI 预标（07-31）**：v2(99条)→v3(130条)，review 批过采样 29→45(全量覆盖)，auto 85。AI 预标 84 条(61 对/23 错)，46 条 IS_CORRECT=2 待人工复核(0层 27 条、BOM无编号 12 条、其他 7 条)。抽检标注指南同步更新至 v3 口径。

**#60 H1 curve 验证 + A5 shp 几何拆分（07-30）**：BOM 修正效果量化——before 86.8% → after 100%（+13.2pp）。7 个 BOM Polygon 箱体全修正。H4 文档数字全量同步（261→387, 89.8%→91.53%, #1-#51→#1-#59）。A5 shp 混合几何类型自动拆分为 `_point/_line/_polygon.shp`，静默吞异常改为 `raise OutputError`。389 tests 零回归。

**#59 抽检闭环第二轮（07-27）**：修复 _m 派生图元字段丢失。99 条标注，正确率 86.8%。7 条 BOM Polygon 误判机房 → 确认为箱体，规则回写 `layer_mapping.csv`（BOM,Polygon→4103011）。387 tests 零回归。

**#58 配置校准（07-25）**：24 字段 required 按 4 套成品共识重算，字段名对齐 xlsx 标准，别名 22→37 条，新建 BOITE TYPE_STRUCTURE 值域码表。

## 仍存在的难点

| 难点 | 性质 | 能否解 |
|---|---|---|
| 印尼 Line/Core 泛名层（2211/421） | 无 CODE/text/xdata，纯几何 | 规则无解，留 review |
| CODE 关联策略阻塞 topology | 0/271 端点引用：PBO CODE 关联到 LINE 而非 INSERT/Point | 技术可解，1 天 |
| 摩洛哥 7 个 ODF 面 | 默认层 + 仅靠重复矩形几何 | 保留在额外 `机房` 层并进入 review，不能仅凭形状强行晋级八大层 |
| 要素级真精度 | 官方无配对数据 | 不可得，转间接佐证 |
| 印尼零抽检样本 | 印尼无抽检 | 印尼抽 50 条（P1） |
| 图例区自动识别 | 当前硬编码 AGA bbox | 后续升级为 DBSCAN 聚类自动识别 |

## 下一步（P1 → P2）

**✅ P0（已完成）**
1. ✅ BOM 修正 curve 验证 → 86.8%→100%，+13.2pp
2. ✅ 文档数字全量同步
3. ✅ 健康评分 README 加粗警告
4. ✅ 图例符号过滤 + BOEDER 正则修复 → 干净抽检 CSV 63 条

**P1（显著改善答辩数字）**
5. 印尼抽检 50 条 → AI 预标 + 人工复核（1 天）
6. ✅ AGA 正确率基线（校对4.0.1）→ 46/46 = 100%（13 条不确定排除）

**P2（加分项）**
7. qgis_plugin adapter + 骨架 → 不依赖 QGIS 的 adapter + pytest（1-2 天）
8. services 真实 DWG 全链路 → curl 上传 .dwg → 转换 → 下载（0.5 天）

## 团队配置（2026-08-15）

- 团队共 **9 人**：队长 1、技术负责人 1、算法与开发 2、GIS 与数据 3、移动人员 2。
- 业务语义与人工真值由 GIS 与数据组确认；算法与开发组负责工程实现；技术负责人负责审核集成；队长负责优先级和最终验收。
- 移动人员根据阶段瓶颈支援开发、数据、测试、文档或演示，每次调度必须明确任务负责人和结束条件。
- 权威职责说明：`docs/团队配置与协作分工.md`。归档的早期“6人3组”分工不再生效。

## 关键约束

- `.env` 含 PPIO API key，`.gitignore` 已忽略，push 前确认
- `data/cad_input/` + `data/reference/` 含摩洛哥运营商数据，公开仓库前脱敏
- `alt_impl/` 已删除；融合 = 直接改 `cad2gis/*`，不 import 队友
- 坐标透传：source/target_epsg 默认 null，赛方成品实测 EPSG:4326
- feature_type 口径：中文细类型名（光缆/机房/箱体…），非 8 标准层名

## 去哪看

- **可复现实验、DXF 查看与正确率基线手册**：`docs/progress/实验操作手册.md`
- **所有卡壳 + 待办 + 方案**：`docs/progress/ISSUES.md`
- **逐项变更历史**：`docs/progress/CHANGELOG.md`（#1-#61）
- **开发速查**：`CLAUDE.md`（命令/架构/测试/约束）
- **抽检标注流程**：`docs/gis/annotation/README.md`（现行）；历史 AGA 指南位于 `docs/archive/inspection/`
- **团队结构与协作责任链**：`docs/团队配置与协作分工.md`
# CURRENT INDONESIA + MOROCCO RUN (2026-08-09)

## Indonesia v6

Current verified output: `data/output/final/Gorontalo/`.

- Business features: 253; confirmed-business auto rate: **100% (253/253)**; review queue: 0.
- Evidence preserved: 8015 evidence features + 1364 `CAD_TEXT`; total GPKG output 8268.
- Business BOITE: 47, all from `FAT DWG` (44) and `FDT DWG` (3); no `FAT INFO`, `FDT STRUCTURE`, `FAT SP`, `Line`, `COVER`, or `BOUNDARY FAT` false BOITE remains.
- Business layers: `BOITE=47`, `CABLE=9`, `PTECH=172`, `INFRASTRUCTURE=25`; `IMB/SITE/ZNRO/ZPM/机房` are empty because the source did not provide confirmed assets.
- Health: 0.730; unchanged. The remaining errors mainly represent absent business attributes in the source CAD.
- Latest DXF used by the v6 rule rerun: local archive `data/archive/output_cleanup_20260809/validation_20260809_indonesia_profile_v4/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dxf`.

See the detailed rule boundary and interpretation in `docs/progress/INDONESIA_RULE_KNOWLEDGE.md`.

Current verified output: `data/output/final/AGA/`.

- Regression tests: **431 passed, 31 warnings**.
- Business auto-conversion: **100% (173/173)**; review queue: 0.
- ODF: **7/7**, ODF01-ODF07, CAPACITE=144.
- Cable direction: 14 upstream 144FO/TRANSPORT/FEEDER; 57 downstream 48FO/DISTRIBUTION.
- FDT-to-ODF functional relations: **9** in `SCHEMATIC_LINK`; gray lines are not physical CABLE.
- Semantic evidence: `CAD_TEXT` 506; `CAD_LAYOUT` 244; total GPKG output 932.
- Health 0.750 and structural score 0.950 did not decrease; remaining field errors reflect absent GIS attributes in the CAD source.
# HISTORICAL 2026-08-09: legacy-branch review and Indonesia migration

## Output cleanup override (2026-08-09)

The paths and metrics in this subsection are retained as the 2026-08-09 historical baseline. Current Morocco authority is the 2026-08-25 `data/output/final/Morocco/AGA-ALB-TR2` delivery recorded at the top of this file.

The current report rate is confirmed-business auto acceptance, not whole-CAD accuracy: AGA is 173/173 and Indonesia is 253/253. The authoritative audit JSON files are the copies under the two `final/` dataset folders. See `docs/progress/OUTPUT_CLEANUP_20260809.md` for the cleanup manifest, metric definitions, and next priorities.

- 老分支最值得吸收的是“TEXT/MTEXT、INSERT 块属性和块变换作为独立证据，再做空间关联”的组织方式；当前分支已经保留并扩展为 `CAD_TEXT`/`CAD_LAYOUT` 证据层，没有整套合并老分支较弱的业务分类规则。
- 当前 `CAD_TEXT` 的 POINT 是文字插入锚点，真实内容在 `TEXT_CONTENT`；本轮审计 JSON 会记录 `TEXT/MTEXT` 数量、非空数量和保留数量。QGIS 需对 `CAD_TEXT.TEXT_CONTENT` 开启标签才会按文字显示。
- AGA 当时的历史 GPKG：`data/output/final/AGA/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg`；173 业务要素，173/173 严格自动接受，932 总输出要素，506/506 文字保留在 `CAD_TEXT`。
- 印尼 v6 GPKG：`data/output/final/Gorontalo/gpkg/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.gpkg`；5354 初始图元，1364 文字标注，8268 总输出要素；确认业务对象自动接受率 100%（253/253），复核 0，健康 0.730；1364/1364 文字保留在 `CAD_TEXT`。
- 本次印尼 v6 没有重新执行 DWG→DXF；转换器可用性需按实验手册单独检查。
# Current metric override (2026-08-09; supersedes older rows above)

| Dataset | Mapping rate | Strict auto rate | Health | Text evidence |
|---|---:|---:|---:|---:|
| Morocco AGA semantic v3 | 100% (173/173) | 100% (173/173) | 0.750 | 506/506 in `CAD_TEXT` |
| Indonesia Gorontalo profile v6 | 100% (253/253 confirmed business objects) | 100% (253/253) | 0.730 | 1364/1364 in `CAD_TEXT` |

Current artifacts and counts are authoritative in the two audit JSON files named in the section above. The older 95.95%/166 and 427-test values remain historical records only; the current full test run is 435 passed with 31 warnings.
