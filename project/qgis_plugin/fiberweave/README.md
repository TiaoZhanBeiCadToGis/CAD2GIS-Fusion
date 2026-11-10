# FiberWeave QGIS Plugin

## 原生网络可视化预览 1.4.0.4

修正上一版光缆承载引用只在证据页可见的问题：综合图直接连接光缆与承载段；“光缆—承载关系”视图用真实资产卡片检查一对多、多对一敷设关系，可按承载 TYPE 筛选。地下、架空、沿墙、楼内立管分别标注；图纸缺少的类型不生成。光缆 MODE_POSE 与承载 TYPE 独立保留，不能互相代填。CODE_INFRA 显式列表与工作层 fw_route_ids 可读取多段承载，后者只按唯一实际资产 ID 解析，ROAD 不作为承载段。

本版补齐 `BOITE.CODE_PTC` 安装关系、`INFRASTRUCTURE.ORIGINE/EXTREMITE` 承载段和 `CABLE.CODE_INFRA` 敷设引用。可切换“全部关系”“光缆与服务”“承载与安装”“缺失与候选补全”；点击 PTECH 查看安装箱体、相邻承载段及字段证据。承载与安装不作为光学连通的依据。

缺失、歧义引用在待核视图显示虚拟占位，不计入真实资产。仅在引用为空、有可靠米制坐标且仅一个 PTECH 点接触（0.25 米以内）时展示待确认安装建议；不会改写原字段或进入设计求解。

打开当前转换结果 QGZ，点击功能栏带文字的 **网络可视化**，或菜单 **插件 → FiberWeave CAD2GIS → FiberWeave 网络可视化**。无需先创建工作层或加载拓扑包。面板优先读取工作层及未保存编辑；没有工作层时读取完整转换成果。

搜索 CODE、ORIGINAL_ID 或 HANDLE，例如 `PB242`，点选设备/光缆与地图双向联动。在“对象”“连接与证据”“问题”中检查属性与依据。实线为光缆，紫色虚线为逻辑服务，橙色虚线为未采用候选；设备光缆示意不代表已确认的逐纤接续。字段缺失和纤芯资料缺失保持未知。转换目录需要整体保留。

原始八图层或其他尚未通过交付核验的地图，可按当前 `ORIGINE / EXTREMITE / BPE_CODE` 展示明确声明的连接，标为未核验虚线；缺失或歧义引用保留为问题。它们不进入已核验设计流程。孤立节点改为网格排列，点击“大窗口”展开拓扑，点击“回到侧栏”还原。

“进入设计”继续使用既有工作副本、网络参数和候选审核流程。修改工程后，点击“读取当前工程”更新拓扑；过期结果不可继续定位。拖动节点只调整示意布局，不修改地图几何。预览版详细步骤见 `docs/qgis-native-topology-preview.md`。

插件目录、Python 包与 Processing provider 统一为 `fiberweave`。升级旧版时先保存并关闭全部 QGIS，再运行 `project/scripts/install_qgis_plugin.ps1`：完整包先在插件搜索目录之外解压，旧版移至配置目录的 `python/plugin-backups/`，然后安装新目录。首次加载迁移转换设置并停用旧模块。不要在 QGIS 仍运行时覆盖插件目录。

本轮新增：工作台“编辑”页创建工作副本后，打开 **Agent → 原图证据与校准**。可回放来源 DXF、按对象查看尺寸与几何长度、导入控制点/独立检查点、预览边界修订或校准场景。点击批准才生成独立场景并重新校核；原图与父工程保留。没有实测控制点时保持“待校准”。旧成果可绑定 SHA256 相同的原图，新转换自动附证据包。Agent 共 22 个白名单工具，不能代替人工工程批准。

Install `releases/FiberWeave-QGIS.zip` through QGIS 3.44 LTR → Plugins → Manage and Install Plugins → Install from ZIP. Restart QGIS after upgrades. The package includes the shared conversion engine and portable CAD parser.

The bundle includes the shared core and portable ezdxf sources. The worker uses QGIS Python. Start with the built-in offline DXF demo; DWG additionally requires AutoCAD, ODA File Converter or LibreDWG.

Conversion and spatial review use the same core as the website. Models are optional; unavailable inference preserves rule results. Candidate design review is a separate technical preview with frozen inputs.

Complete installation and website startup: repository root README.md.

## Agent 对话页

从 ZIP 安装并启用 FiberWeave，重启 QGIS，点击功能栏 **Agent** 或右侧 **Agent** 标签页。即使不是 FiberWeave 转换工程，也能查询普通图层/选择及进行临时分析。

1. **设置** → 选择供应商，填写 API URL、模型 ID 和本次会话密钥（或环境变量名）。本机已有 DeepSeek Harness 时，可明确点击“从本机 DeepSeek Harness 载入本次会话密钥”；仅支持官方 DeepSeek 端点。密钥不写工程或设置文件，关闭插件后需要重新载入。
2. DeepSeek 使用 `deepseek-flash`；`deepseek-v4-flash` 旧别名可填写。Qwen、GLM、火山方舟可用兼容端点配置，实际能力以端点响应为准。附图要开启视觉；OCR 专用模型可关闭工具调用。其他厂商未经本机实测不能当作已验证。
3. 在地图选中对象，直接询问“现在选了什么、经纬度是多少、两点相距多少米”。也可说“向东平移12米，向南3米”；Agent 先给预览，点击 **应用提案** 后产生独立副本，可在对话中撤销。外部后续编辑会阻止不安全的撤销。
4. 选中两个点，说“沿 highway 求最短路线、显示并依次闪烁”，然后可说“移除刚才路径层”。道路须是有已知 CRS 的线层；有向属性需可辨识，跨线默认同层相交。分析采用局部米制，范围超过100 km要求缩小区域。真实道路来源和立交关系须另核实。
5. 说“将 highway 重投影”，未指定目标时 Agent 会询问；指定如 `EPSG:4326` 后生成独立结果。八层数量/字段、INF/PTECH、用户覆盖、利旧和候选分配关系线均可直接询问。
6. 在编辑页创建工程工作层后，点击对话页 **审查优先级** 或 **定位待核问题**，再点击发送。Agent 调用当前快照的规则校核，区分阻断、资料缺口和未验证范围；可以定位整组问题。编辑后必须重新校核，旧计划不能继续定位或作为批准依据。

**副本与分析结果是内存图层。** 保留成果请右键图层 → 导出 → 另存为 GeoPackage，再保存 QGIS 工程。关闭 Agent 不删除这些图层；显式清理只接受本会话拥有且没有后续人工修改的结果。原图层不被平移/重投影覆盖。

服务关系线只表示候选分配；统计容量不是可用端口或已开通证明。窗口显示工具输入/回执和失败原因，未知字段保持未知。图层或选择在等待模型时改变会拒绝旧响应；停止后迟到请求不执行。真实在线验收入口为 `project/scripts/test_release_agent.ps1`，参数见发布说明。

## 地图功能栏与转换结果检查

点击主工具栏的 **FiberWeave** 图标，在下一排展开功能按钮：
仅显示图标，悬停显示中文提示，包括转换、打开、选择、对象检查、图元编辑、问题定位、清除、全景和底图切换。
再次点击主图标可收起功能栏。

- 未打开结果工程：转换、打开工程和 Agent 可用；悬停灰色按钮可看原因。
- 转换过程中：地图和检查功能禁用。完成并自动加载结果后启用。
- 已有结果：打开结果目录 `Shape/` 中的 QGZ，工作台自动识别同批转换清单、八层和审核报告。
- 点选/拖框后，右侧显示对象的完整属性、来源 HANDLE 和证据字段；问题页直接读取转换报告，点击有对象引用的问题会高亮并定位。清除按钮或 Esc 清除选择并恢复之前的地图工具。
- CRS 未确认时仅允许属性检查；图层不完整、属性或几何与标准结果不一致时禁用检查并显示原因。

请整体保留结果目录：Shape 用于地图显示，GeoPackage 保留完整属性和来源，
conversion_manifest.json 和审核报告用于确认批次及问题。插件不会把检查操作写回源数据。
这是正式插件内的转换结果检查；`start_q1_qgis.ps1` 是开发用 Mock 测试入口。

安装后重启 QGIS，使正在运行的旧 Python 模块退出。安装验收脚本
`project/scripts/acceptance_installed_qgis.py` 只驱动已安装插件，不从源码目录加载产品实现。

## 图元编辑与底图

1. 打开转换结果 QGZ，点击功能栏的铅笔图标 → **创建工程工作层**。八层复制到结果目录 `engineering/时间戳/engineering.gpkg`，源 HANDLE 和稳定 UUID 保留；原结果保留作对照。
2. 选择设施类型后，用 **＋** 在地图落点。点单击新增；线/面逐点绘制，右键或 Enter 完成，退格退回一个点，Esc 取消。默认对工作层顶点/线段开启 12 像素吸附，退出工具后恢复原吸附配置。
3. 用选择图标点选/框选；单选后修改下方属性并点 **应用属性修改**。移动与顶点按钮调用 QGIS 原生编辑工具，删除、撤销、重做共用当前图层的编辑历史。
4. 用面板磁盘图标 **校验并保存**。空/重复编号、身份字段篡改、新增或修改的无效几何会阻止该保存；失败时保留缓冲。切换类型前先保存或放弃修改。保存后撤销历史结束，重开 `工程编辑.qgz` 可继续编辑。
5. 功能栏的定位图、卫星图图标会自动补齐缺失的 OpenStreetMap / Google Satellite Hybrid 图层并切换显示；关闭底图不会删除图层。图层可保存到 QGZ，在线瓦片显示仍取决于网络。

工作层是设计草案。几何吸附不等于业务拓扑连接；旧转换审核报告不会被当作编辑后的校审结果。GeoPackage 约束同时保护原生保存路径的编号、全局 UUID 和来源字段；新增/修改几何的完整校验请使用本面板保存。

## 网络设计：建模、容量与接入

功能栏仅显示图标，悬停查看中文说明；右侧 `Planning` 页切换 `Network model / Capacity planning / Access design`。图层树使用 `Working` 中的八个英文标准层名，原转换图层收在折叠的 `Source` 中，派生结果在 `Analysis` 中。

- **Network model / 网络建模**：读取当前八层（包括未保存编辑的预览），在局部 UTM 米制坐标中检查端点引用、唯一接触和设备关联，生成持久化 `NETWORK_LINKS / NETWORK_ISSUES`。紫色虚线 `SERVICE` 是楼宇服务关系，不能当作实际入户光缆；交叉线和 PTECH 不自动形成光接续。
- **Capacity planning / 容量规划**：选择全部或地图选中的 IMB，设置增长比例、余量、户/芯规划比；空 `NB_LOC_TOT` 默认保持未知，也可显式提供场景户数。分析列出户数变化、箱体/光缆容量升级和未解决问题。参数是可审查的规划模型，不是行业标准或逐纤分配结论。
- **Access design / 接入设计**：检查未连接 IMB，沿当前 `INFRASTRUCTURE` 或指定道路规划最短接入路径。设置接入段与总长度上限；勾选全部或部分候选，点击 **生成新场景**。现有服务关系上游断开、没有可用路径、区域缺口等会保留为问题，不凭距离伪造既有关系。
- 场景生成前先保存图元编辑。每轮另存 `scenarios/v*/Engineering.qgz` 和 `engineering.gpkg`，保留稳定 UUID、源字段、父项目、输入快照、参数及接受记录。打开父项目可回退；再次分析只处理剩余未连接楼宇。计算期间输入或参数变化会拒绝旧结果。

容量、服务区与工程审查仍需独立复核；拓扑连通不等于具备施工条件或通过高可靠审查。此入口与下方基于工作簿的只读逐纤入口分开。

安装后的真实桌面链路验收：`project/scripts/acceptance_network_qgis.py`。原生适配器检查：`project/tests/qgis_workbench/network_checks.py`。

## 工程分析：业务路径、资源与韧性

功能栏的追踪、表格、证书图标打开 **Assessment**：

- **Service paths / 业务路径**：地图选中工作对象后点“使用地图所选对象”，或按 CODE 选择。支持上游、下游、双向追踪、逐项定位、高亮和 CSV；依据到 SITE 的确定性最短路径树，备用路径由故障模拟验证。SERVICE 虚线仍是逻辑服务关系。
- **Resource schedule / 资源核算**：Inventory 统计当前数据清单（不等于已建资产），Planned 统计明确计划对象，Delta 比较父版本。按完整线形计量；光缆安装、采购余量、换缆采购与旧缆回收分列；承载设施按 UUID 计一次，共路光缆仍分别计量。可切换逐项清单、光缆承载用户、承载路径使用和规格汇总。选择地图对象可局部核算。
- 单价模板导出后填写 `unit_price / currency` 再导入，空价格保留未知；不同货币分别小计。未知规格、户数、容量和几何均显示缺项。已声明使用纤芯不等于已确认可分配纤芯。
- **Resilience assessment / 韧性评估**：选择光缆、设备、站点、承载段或明确 SRLG，计算故障新增失联用户并排列关键光缆。勾选生成保护候选后，沿可用承载路径寻找绕行，逐候选重放同一故障；接受候选另存新场景，再运行同一故障及 Delta 核算。结果仅证明指定故障下图连通恢复，纤芯/端口、熔接、切换和实际共同风险仍待工程验证。

每次分析自动保存输入、规则参数、逐项 CSV、JSON、带输入指纹的 GeoPackage；Delta 同时保存基线快照。安装后桌面验收：`project/scripts/acceptance_operations_qgis.py`。

## 成果编制：校核、图幅与审阅包

完整路线：`Assets → Edit → Planning → Assessment → Deliverables`；`Import log` 仅表示转换时的历史记录。

1. 在 **Deliverables** 填写图纸名称、版本，执行 **交付校核**。当前规则检查身份、几何、连接、需求、容量、来源和清单完整性；点击问题可定位原工作对象。规则包含编号、检查依据、修改建议及对象 UUID。
2. `BLOCKED` 必须修复后重算；缺少户数、规格等信息会保留为 `REVIEW_REQUIRED`。工作层有修改时旧结果失效；未保存编辑可预览，但不能编制审阅包。
3. **编制审阅包** 输出 `releases/review-*/`：完整八层 `engineering.gpkg`、相对路径 `Review.qgz`、可编辑两页 A3 布局、PDF/PNG/QPT、逐项与规格汇总 CSV、输入快照、校核及 SHA-256 文件清单。整个目录可搬移；QPT 建议在随包 QGZ 内使用。源工程不会被切换或改写。
4. 图幅包含图名/版本、米制比例尺、网格北、英文图例、网络概况、计量依据、问题汇总及输入指纹。清单为全量数据清单；方案采购和造价仍在 Assessment 中按明确参数计算。

所有包均标记 `DRAFT REVIEW ONLY / NOT FOR CONSTRUCTION`。电力交越净距、光预算/逐纤接续、共同风险独立性和原 CAD 保真度另列 `UNASSESSED`；软件规则条数不能充当行业规范覆盖率。真实桌面验收：`project/scripts/acceptance_publication_qgis.py`。

## 光纤拓扑工作台（只读）

加载包含 `topology/` 的任务成果后，从 FiberWeave 正常插件菜单直接打开“光纤拓扑工作台”。该入口读取共享拓扑包，不修改原八图层，也不会把查询结果回写到 GeoPackage；无需先打开候选审核窗口。

建议操作顺序：

1. 选择“全部 PM”、`JAD-MAR-0001` 或 `JAD-MAR-0002`。
2. 搜索光缆或设备编号，例如 `1006`、`0013`、`BPE-JAD-MAR-1006`。
3. 在地图选择 CABLE，确认工作台定位到同一对象；再从工作台选择对象，确认地图缩放并闪烁对应要素。
4. 选择光缆，查看 Tube/Fibre 矩阵和业务容量/连接状态两本账。
5. 选择单根纤芯，查看 SITE—CABLE—BPE/PBO 的逐跳光路及来源证据。
6. 对重合光缆按 segment 使用“临时展开”，在地图上生成插件自有的内存预览层；同一走廊的每条光缆仍是独立业务边。

临时展开只给复制的显示几何施加符号偏移；源 CABLE 要素、几何、编辑状态和要素数量保持不变。关闭工作台或清理预览时只删除插件创建的预览层。

颜色语义与网站一致：在用、明确可用、预留、连接占用、未知、冲突分开显示。只有 `AVAILABLE_CONFIRMED` 且证据无冲突的纤芯可以作为智能设计候选；`UNKNOWN` 不是“空闲”。

`NB_SPLICES` 页签并排展示 GIS 原字段与《Plans de Boite》逐行关系计算值。差异是待解释的质量信号，不会被插件自动修正。若要改变正式数据，应先回到来源资料完成复核和受控版本更新。

自动化同时覆盖纯 Python 会话、共享查询和真实 QGIS 3.44 LTR。发行验收可把正式 ZIP 安装到隔离 profile，再通过 `project/scripts/smoke_fibre_topology_qgis.py` 执行：主菜单入口、两个 PM、地图双向选择、逐纤光路、segment 展开、源图层哈希/编辑状态不变，以及关闭和卸载清理。脚本只接受外部环境变量提供的拓扑包、CABLE 图层和输出目录，不把竞赛原始资料写入仓库。
