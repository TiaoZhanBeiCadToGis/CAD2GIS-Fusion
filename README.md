# CAD2GIS-Fusion

面向通信工程 DWG/DXF 的证据驱动 CAD→GIS 转换系统。系统从图层、块、文字、图例、材料表、纸空间 TOPOLOGY、几何接触和网络上下文中提取语义，输出可在 QGIS 中直接核验的八图层交付包。

> 当前口径日期：2026-08-28。历史文档和历史产物不能覆盖本页、`project/docs/progress/HANDOFF.md` 与仓库 Skill 的现行规则。

## 当前可交付基线

| 数据集 | SITE | BOITE | PTECH | IMB | CABLE | INFRASTRUCTURE（文中简称 INF） | ZPM | ZNRO | 合计 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Morocco / AGA-ALB-TR2 | 1 | 46 | 0 | 17 | 25 | 25 | 1 | 1 | 116 |
| Indonesia / Gorontalo | 2 | 43 | 167 | 0 | 44 | 19 | 1 | 1 | 277 |

权威成品：

- `project/data/output/final/Morocco/Shape/AGA_Morocco.qgz`
- `project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz`

每个数据集同时保留八层 Shapefile 文件族、QML/QMD、GeoPackage、QGIS 工程、报告、字段填充报告、CODE 分配清单和解析后的项目 profile。空业务层仍创建文件，但 QGIS 图例不显示数量为 0 的分类项。

## 不可破坏的语义契约

1. 最终业务层固定为 `SITE / BOITE / PTECH / IMB / CABLE / INFRASTRUCTURE / ZPM / ZNRO`。文档中的 “INF” 只是 `INFRASTRUCTURE` 的简称，不是未知线的兜底类。
2. 所有 FDT/Rack 一律映射为 `SITE`。业务几何采用逻辑点，源箱体 footprint、端口和 HANDLE 作为证据保留；属于该 FDT 的全部光学 CABLE 收敛到 SITE，不能输出大黑箱，也不能让 SITE 脱离光缆。
3. `BOITE` 用于 FAT/PBO/BPE/Closure 等箱体，不再承载 FDT。印尼 43 个 FAT/DMPH 与对应 PTECH 精确共点，容量为 16。
4. `CABLE` 同时包含光缆及非光学路由子类。Sling Wire、Drop Duct、Feeder Cable Route 仍属于 CABLE；Sling Wire 图例不加括号。非光学子类不参与光纤芯数和 FDT 光学端口约束。
5. 有 `TOPOLOGY` 布局时先解析纸空间拓扑，再用模型空间图层和几何微调。印尼以 DMPH 父级为首要分区键，不能只按视口或共享 HANDLE 归属。
6. 不虚构 CODE、CRS、容量、ZPM/ZNRO 边界或业务字段。自动确认、候选推断、人工确认和未知值必须可区分、可追溯。
7. QGIS 地图钩子只负责标签刷新、去重和动态避让，不改业务图层。远程 OSM/Google 瓦片变慢时，标签计算不得等待瓦片完成。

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

`drawing_semantics.py`、`topology_tree.py`、`rooted_network_delivery.py` 等模块是通用能力；摩洛哥、印尼的特殊事实进入 `config/semantic_profiles/*.yaml`，不得复制成 `aga_*` 或 `gorontalo_*` 的一次性流水线。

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
  "project/data/output/final/<数据集>" `
  --profile auto `
  --basemap auto
```

DWG 需要 AutoCAD accoreconsole、ODA File Converter 或 LibreDWG；生成完整 QGZ 时还需要 QGIS Python。环境与验收步骤见 `project/docs/progress/RUNBOOK.md`。

## 当前验证

- 交付回归契约：Morocco 116、Indonesia 277，八层数量与 EPSG:4326 输出一致。
- FDT/SITE：Morocco 1 个 SITE 连接 7 条光缆并保留 7 个源端口；Indonesia 2 个 SITE 各连接 3 条光缆。
- 印尼 FAT/PTECH：43/43 几何完全重合，43/43 容量为 16。
- 测试基线：537 passed、1 skipped；这证明代码回归通过，不等于整张图纸人工正确率。

## 已知不足

- 两国尚无覆盖整图的 GIS 人工 ground truth，不能宣称 “转换准确率 100%”。
- 摩洛哥 17 个 IMB 中仅 1 个有明确人工确认，其余仍是证据候选；IMM 文本必须保留。
- 印尼 43 个 DMPH/PTECH 是 FAT 共点锚点，不应为了“必须落在 INF 上”而移动。
- 两国 ZPM/ZNRO 当前各 1 个，属于现有规则生成的待复核服务区，不得冒充运营商权威边界。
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
