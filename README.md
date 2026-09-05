# CAD2GIS-Fusion

面向通信工程 DWG/DXF 的证据驱动 CAD→GIS 转换系统。系统从图层、块、文字、图例、材料表、纸空间 TOPOLOGY、几何接触和网络上下文中提取语义，输出可在 QGIS 中直接核验的八图层交付包。

> 当前口径日期：2026-09-06。历史文档和历史产物不能覆盖本页、`project/docs/progress/HANDOFF.md` 与仓库 Skill 的现行规则。

## 当前可交付基线

| 数据集 | SITE | BOITE | PTECH | IMB | CABLE | INFRASTRUCTURE（文中简称 INF） | ZPM | ZNRO | 合计 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Morocco / AGA-ALB-TR2 | 1 | 46 | 0 | 17 | 25 | 34 | 1 | 1 | 125 |
| Indonesia / Gorontalo | 2 | 43 | 167 | 682 | 43 | 41 | 2 | 1 | 981 |

权威成品：

- `project/data/output/final/Morocco/Shape/AGA_Morocco.qgz`
- `project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz`

每个数据集同时保留八层 Shapefile 文件族、QML/QMD、GeoPackage、QGIS 工程、报告、字段填充报告、CODE 分配清单和解析后的项目 profile。QGIS 图层树统一显示 `图层名 [实际数量]`；标准细分类及其符号完整保留并显示 `[0]`，但不会为了填满图例而制造业务要素。

## 不可破坏的语义契约

1. 最终业务层固定为 `SITE / BOITE / PTECH / IMB / CABLE / INFRASTRUCTURE / ZPM / ZNRO`。文档中的 “INF” 只是 `INFRASTRUCTURE` 的简称，不是未知线的兜底类。
2. 所有 FDT/Rack 一律映射为 `SITE`。业务几何采用逻辑点，源箱体 footprint、端口和 HANDLE 作为证据保留；属于该 FDT 的全部光学 CABLE 收敛到 SITE，不能输出大黑箱，也不能让 SITE 脱离光缆。
3. `BOITE` 用于 FAT/PBO/BPE/Closure 等箱体，不再承载 FDT。印尼 43 个 FAT/DMPH 与对应 PTECH 精确共点，容量为 16；每个 FAT 必须既与其 `CONNECTED_CABLE_HANDLE` 的来源路线相交，也作为正式 CABLE 的精确 `ORIGINE/EXTREMITE` 端点。同一 HANDLE 在同一旧设备节点相交的全部来源 CABLE 分段及有该来源句柄证据的派生 INF 分段必须一起随最终挂杆点移动；不同 HANDLE、源绘 Sling Wire、邻近线和无证据交点不得被拉扯。
4. `CABLE` 只接收具有光学语义和实体路线证据的线路。Gorontalo 的 Sling Wire 是架空吊线/承力线，归入 `INFRASTRUCTURE/AERIEN/PHYSICAL_SUPPORT`，不具有光纤容量或光学端点。Drop Duct、Feeder Cable Route 等非光学对象须依据目标模型和图纸证据逐图裁决，不能仅因出现在 `CABLE TYPE` 图例中就归为 CABLE。
5. 有 `TOPOLOGY` 布局时先解析纸空间拓扑，再用模型空间图层和几何微调。印尼以 DMPH 父级为首要分区键，不能只按视口或共享 HANDLE 归属；`FDT-ALL` 等纸空间布局只作辅助证据，不能覆盖模型空间中的源端点接触事实。
6. 不虚构 CODE、CRS、容量、ZPM/ZNRO 边界或业务字段。自动确认、候选推断、人工确认和未知值必须可区分、可追溯。
7. QGIS 地图钩子只负责标签刷新、去重和动态避让，不改业务图层。远程 OSM/Google 瓦片变慢时，标签计算不得等待瓦片完成。
8. QGIS 图例计数是展示信息，不是语义推断。八个父图层和标准子类均显示实际数量；数量为 0 的子类保留符号目录，但对应数据仍为空。
9. `IMB.BPE_CODE` 表达可追溯的服务关系；当 IMB 与其唯一引用的 PBO 精确共点、建筑面和末端网络证据完整时，可据项目负责人确认写入 `BOITE.MODE_POSE=IMMEUBLE` 与建筑接入角色。普通邻近、多候选或未解析关系不得反推；标注碰撞时 IMB 优先于 BOITE，符号和属性仍全部保留。
10. 新图纸的服务关系由结构证据选择策略：`Imm + 建筑边界 + PBO` 走终端建筑关系，`Home Number + FAT AREA + FAT` 走 Homepass 区域关系，两套证据同时完整才走混合策略；证据不完整时保持保守，不按国家名强行套路线。
11. 项目参与方由系统从 DWG 标题栏文字、块属性、纸空间嵌套块及可搜索的 Logo/OLE 回退文字提取，不依赖用户口头指定。`CLIENT/MASTER OF WORK/ENTREPRISE` 等角色栏关系优先于公司词典；唯一运营方可低等级填充 `PROPRIETAIRE/GESTIONNAIRE`，对象级明确运营方覆盖项目默认。设计或供应单位只写备注并保存独立证据链，不能冒充产权方或管理方。
12. 一个父 ZPM 覆盖多个可证实 FDT/SRO 服务根时，先按 CABLE 端点、`REF_PM`、`CABLE_AMONT`、`BPE_CODE`、`CODE_PTC` 和 `CODE_INFRA` 解析服务树，再在父边界内生成互不重叠且并集严格等于父区的子 ZPM。子区 `CODE/REF_SRO/REF_PM` 指向实际服务根；冲突关系不按距离强分。

更完整的方法论见 `skills/cad2gis-semantic-enrichment/SKILL.md`。

## 通用化架构

区域差异通过配置和证据 profile 表达，核心算法不以某一张图纸命名：

```text
project/
├─ cad2gis/                    通用解析、语义、拓扑、输出与校验
├─ config/
│  ├─ semantic_profiles/       图纸/地区证据覆盖层
│  ├─ qgis/                    图例和样式目录
│  └─ delivery_regression_contract.json
├─ scripts/                    构建、QGIS、审计和验收入口
├─ tests/                      单元与回归测试
├─ data/output/final/          正式交付
└─ docs/                       现行说明与历史归档
skills/
└─ cad2gis-semantic-enrichment/
```

`drawing_semantics.py`、`topology_tree.py`、`service_strategy.py`、`homepass_service_resolver.py`、`rooted_network_delivery.py` 等模块是通用能力；摩洛哥、印尼的特殊事实进入 `config/semantic_profiles/*.yaml`，不得复制成 `aga_*` 或 `gorontalo_*` 的一次性流水线。

当前调度器先从 DWG 的图层、块、文字、几何和正式拓扑检测能力，再按依赖顺序组合执行；不会先判断“摩洛哥还是印尼”。已锁定 `44e7626a34eea45385849b64691d935fa6cdc2aa` 的双国语义指纹，重建只要出现八层数量、严格字段、几何或 QGIS 图例/标签语义退化就拒绝发布。每次转换同时生成 `conversion_manifest.json`（契约版本 `1.0`），供网站和插件读取能力状态、策略、图层数量、产物和验收状态。

## 快速运行

Python 3.10+，在仓库根执行：

```powershell
$env:PYTHONPATH = "$PWD\project"
python -m pytest project/tests -q
python project/scripts/validate_current_deliveries.py
```

重新构建一份交付：

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/build_template_delivery.py `
  "<输入 DWG 或 DXF>" `
  "project/data/output/staging/<数据集>" `
  --profile auto `
  --basemap auto
```

DWG 需要 AutoCAD accoreconsole、ODA File Converter 或 LibreDWG；生成完整 QGZ 时还需要 QGIS Python。环境与验收步骤见 `project/docs/progress/RUNBOOK.md`。

## 当前验证

- 交付回归契约：Morocco 125、Indonesia 981，八层数量与 EPSG:4326 输出一致；Indonesia 两个 ZPM 不重叠且并集等于上级 ZNRO。
- FDT/SITE：Morocco 1 个 SITE 连接 7 条光缆并保留 7 个源端口；Indonesia 2 个 SITE 各直接连接 4 条正式光缆，3 个源端口仍保留为来源证据。
- 印尼 FAT/PTECH/CABLE：43/43 FAT 与 PTECH 几何完全重合、容量均为 16；43/43 FAT 既与记录光缆 HANDLE 共点，也是正式 CABLE 的精确端点。7 个来源路线尾端和 36 个来源路线内部节点按同 HANDLE 精确节点证据共点，未改动不同 HANDLE 的交叉线。
- 印尼 CABLE/INF 覆盖：43/43 正式 CABLE 的 `CODE/NOM/CAPACITE/TUBE_COUNT/LONGUEUR/TOPOLOGY_TREE_ROOT/ORIGINE/EXTREMITE/REF_PM` 均完整，两端设备为 43、单端 0、无端点 0。41/41 INF 的 `CODE/NOM/TYPE/LONGUEUR/TYPE_LOG/ORIGINE/EXTREMITE` 均完整且两端精确引用 PTECH；其中 16 条来源句柄可追溯的派生 INF 连续覆盖 43/43 正式 CABLE，最大未覆盖长度 0 m，25 条 Sling Wire 不参与该派生同步。
- 印尼束管参数：Gorontalo 单图经人工裁决采用 `MODULO=12`；25 条 24C 为 2T，18 条 48C 为 4T，源图层 2T 与图例 4T 的冲突证据完整保留在 GPKG。
- 印尼 Homepass：682 条源文字各自落入一个服务区，43 个区域与 43 个 FAT 形成唯一完整一一匹配；679 个数字门牌生成来源派生 CODE，3 个具名学校不编造 CODE，682 条均填写可追溯 `BPE_CODE`。
- QGIS：两国完整 `[0]` 图例目录计数验证通过；印尼密集 IMB 在 1:5000 概览隐藏文字，1:1500/1:500 显示源短门牌/名称，三档标注碰撞均为 0。
- 代码回归：本轮最终数量见 `CHANGELOG.md`；真实 Morocco DXF 回归测试使用相对测试文件定位，不再因运行目录不同而假跳过。
- 自动结构回归通过不等于整张图纸人工正确率；最终测试数以本轮 `CHANGELOG.md` 记录为准。

## 已知不足

- 两国尚无满足 `project/data/ground_truth/` 冻结契约的 GIS 人工 ground truth，不能宣称“转换准确率 100%”。历史人工表只能作为重新抽检的种子，不是当前版本的正确率分母。
- 摩洛哥 17 个 `Imm xx` 均按源文字保留。共享边界文字先保留全部候选面，再仅在全体 `Imm` 标签与可服务建筑面存在唯一完整一一匹配时消歧；因此 `Imm 08` 可由图结构唯一落到 `PBO-AGA-ALB-TR2-241`，二者精确共点。该规则不依赖工程名、编号、HANDLE 或坐标。17 个唯一引用且精确共点的 PBO 按项目负责人确认写入 `MODE_POSE=IMMEUBLE`。
- 印尼 43 个 DMPH/PTECH 是 FAT 共点锚点，不应为了“必须落在 INF 上”而移动。P056/P057 已由模型空间共同端点形成节点，不应仅凭纸空间布局观感再次切线或制造新边。
- Morocco 当前 1 个 ZPM/1 个 ZNRO；Indonesia 当前按两个可证实 FDT 服务树拆为 2 个 ZPM，并共同覆盖 1 个 ZNRO。它们仍是源边界内的设计服务区，不冒充运营商权威行政边界。
- 大量业务属性在 CAD 和现有参考中没有证据，NULL 是正确结果；候选值必须写入 candidate/provenance 字段。
- 远程底图仍受网络、服务端和 QGIS 缓存影响；地图钩子已隔离标签刷新，但不能消除瓦片下载本身的延迟。
- 当前工作树基于旧本地提交积累改造，远端分支同步方式见 `project/docs/progress/GIT_SYNC_GUIDE.md`，不能直接 pull 覆盖。

## 文档入口

- 文档索引：`project/docs/README.md`
- 当前交接：`project/docs/progress/HANDOFF.md`
- 当前不足：`project/docs/progress/ISSUES.md`
- 运行验收：`project/docs/progress/RUNBOOK.md`
- GitHub 更新：`project/docs/progress/GIT_SYNC_GUIDE.md`
- GIS 规则：`project/docs/gis/README.md`
