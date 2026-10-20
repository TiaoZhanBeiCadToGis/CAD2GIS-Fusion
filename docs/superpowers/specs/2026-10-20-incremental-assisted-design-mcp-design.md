# 现网辅助设计 MCP 增量接入规格

日期：2026-10-20。状态：接入边界已确认，书面规格待评审。

## 1 目标与范围

保留已验证的 CAD 到 GIS 转换 MCP，在确定性转换与规则审查之后增加工程缺口分析、候选生成、方案差异和证据查询。用户在现有 DeepSeek Harness Agent 界面发起摩洛哥、印尼两份图纸的完整流程，查看真实工具进度、候选及缺失条件，自行决定后续是否进入人工采纳流程。

本期交付的是可审计的辅助设计候选，不是自动审批或施工图发布。模型可以选择分析范围、生成策略和待比较方案，但不能修改源事实、确认存疑对象有效、批准候选、解除人工保护或发布新版本图纸。

采用增量接入，而非将所有转换工具改写为命令协议 1.12。保留原九个 MCP 工具的输入与语义；不重写转换、审查、路由和优化算法，不改 QGIS 插件公共入口。既有 D 盘 Harness 兼容修复随接入迁入可移植代码，密钥、虚拟环境、缓存和真实图纸不入库。

## 2 代码基线与现有能力

开发起点为 `codex/feat-mcp-toolchain` 的合并提交 `6ceffdb`，包含主线 `744ca98` 和既有 MCP 提交；合并前回溯点为 `codex/checkpoint-mcp-before-sync-20261020`。

已有两种领域入口，必须区分：

| 入口 | 已有代码与适用范围 | 本期使用方式 |
| --- | --- | --- |
| 现网辅助设计 | `DesignWorkspace.analyze`、`generate_drop_scenario`、`generate_optimization_scenario`，读取已转换八层成果 | 摩洛哥、印尼的默认后端，在隔离 worker 中执行 |
| 注册项目命令 1.12 | `ProjectHostRegistration`、`CommandClient`、`EchoPortfolioView`；现有分阶段公开输入适配明确限定 EJA02 | 只对已注册且实际支持的项目开放 REAL 查询和预览，不借此宣称支持所有转换图纸 |

`DesignWorkspace.generate_ai_scenarios` 是另一条已有模型规划入口。本期不为了使用它再启动本地模型，也不把 Harness 的 API 密钥交给 MCP worker。实际 AI 推理由 Harness 完成：模型依据真实缺口和工具描述选择候选生成策略、比较结果并解释方案；几何和约束由既有领域算法计算。必须将这种“模型编排”与内部 AI planner 推理记录分开，不伪造 `actual_model_inference` 或旧 planner 的成功记录。

已有合并接入检查为 66 passed、1 skipped，13 个契约门通过。首次全量回归的 ECHO 隔离导入测试因子进程缺少项目模块路径而失败；为测试进程显式设置指向 `project` 的 PYTHONPATH 后，同组 3 项测试通过。已停止启动配置不完整的运行并重启全量回归，不能将局部复测当作全量通过。实施前需核对新一轮完整结果，不通过放宽断言跳过。

## 3 架构与信任边界

```text
Harness 界面与真实模型
  -> MCP 网关与严格输入合同
     -> 原转换和审查任务
     -> 现网设计宿主适配器 -> 隔离 worker -> 既有 DesignWorkspace
     -> 已注册项目适配器 -> AGENT 通道的 1.12 CommandClient
  <- 有界摘要、候选、差异、证据及工件引用

人工 QGIS 界面 -> 独立人工客户端 -> 精确预览、批准及采纳
```

MCP 入口只处理参数、授权范围、任务关联和响应，不持有可让模型执行的任意 Python、Shell 或领域服务对象。现网宿主适配器可以在可信 worker 内调用既有领域方法，这不等于允许 Agent 旁车直接导入或绕过领域边界。

宿主配置绑定调用者、项目、允许输入根、状态根、设计 profile 和策略引用。模型不能传入 actor、channel、任意工作区路径、输出路径、配置代码或工程政策对象。若使用 1.12，宿主固定 `channel="AGENT"`，只从 `client.commands()` 中筛选 REAL 且为 READ/READ、PREVIEW/PREVIEW 的能力，再通过 `prepare()` 调用；不访问 `client._provider`。

现网后端标记为 `EXISTING_NETWORK_V1`，不伪装成 1.12 REAL 注册。注册项目后端标记为 `REGISTERED_COMMAND_1_12`，保留真实命令 ID、项目上下文与版本。后端由可信注册和输入类型明确选择；运行失败时不能自动换后端、换身份、退回 Mock 或更换策略后宣称同一任务成功。

六个新增工具首先保证现网语义；发现一个 1.12 REAL 描述符不等于该项目支持六个工具。注册项目只有具备经过测试的固定语义映射时才声明相应设计能力，否则返回 CAPABILITY_UNAVAILABLE，不开放通用命令转发。摩洛哥、印尼不需要伪造 EJA02 工作区或生成模板才能使用现网后端。

## 4 冻结输入与独立快照

缺口分析必须绑定本实例已完成的转换任务与审查任务，并核对审查确属该转换。要求存在通过核心质量门的主 GeoPackage；保留审查中的 UNVERIFIABLE，不要求将它改成 PASS。

worker 开始和结束均验证源任务登记工件的路径、大小和 SHA-256。原始 DWG、转换 GPKG、转换清单、审查记录和正式成果保持不变。复用 `snapshot_conversion` 的普通复制与校验机制，在新任务内创建独立快照，不使用可写硬链接、越界链接或从任意目录搜索成果。

分析快照增加 `design_snapshot_manifest.json`，绑定：源 DWG 摘要、转换与审查任务及清单摘要、主 GPKG 摘要、规则与 profile 摘要、空间状态、代码/后端版本和可信调用者。设计 profile 只从宿主登记表解析；冻结实际内容及其来源，不修改原 profile。

候选任务再从分析任务取得经核验的快照和缺口清单，在自己的输出目录中生成候选。不能向原分析目录追加方案，避免后续候选使旧工件索引失效。分析、生成、比较都验证输入关联；源内容变化或版本不符时要求重新分析，不借用旧缺口 ID、人工判定或批准记录。

输入身份优先保留既有 `fw_uuid`；CAD HANDLE、图层和任务内 feature ID 保持原来源含义。需要映射到注册项目 UUID 时，由宿主建立并持久化映射，不用 CODE、位置或每次随机 UUID 替代对象身份。源 HANDLE 缺失或重复时保留歧义，不做最近对象猜测。

## 5 MCP 工具合同

沿用 `contract_version/ok/data/error/job_id` 外层合同，新增设计结果携带 `design_contract_version="1.0"`。它与命令协议 1.12、原生分阶段生成 1.11 是不同版本，不互相替代。

| 新工具 | 必要输入 | 输出与副作用 |
| --- | --- | --- |
| `cad2gis_analyze_design_gaps` | `conversion_job_id`、`review_job_id`；可选 `design_profile_id`、`request_key` | 创建 `DESIGN_ANALYZE` 任务，冻结设计输入并输出缺口摘要 |
| `cad2gis_get_design_gaps` | `analysis_job_id`；可选 `kind`、`offset`、`limit` | 只读分页，返回缺口、来源、缺失条件及可请求策略 |
| `cad2gis_generate_design_candidates` | `analysis_job_id`、`strategy`、`gap_ids`；可选 `request_key` | 创建 `DESIGN_GENERATE` 任务，写独立候选工件，不记录采纳 |
| `cad2gis_get_design_candidates` | `design_job_id`；可选 `scenario_id`、`offset`、`limit` | 只读分页，返回候选摘要、约束、对象与工件引用 |
| `cad2gis_get_design_candidate` | `design_job_id`、`scenario_id`、`candidate_id` | 只读精确候选，返回属性、约束和证据；过大几何通过登记工件读取 |
| `cad2gis_compare_design_candidates` | `left_design_job_id`、`left_scenario_id`、`right_design_job_id`、`right_scenario_id` | 只读比较同一分析基线的方案，返回结构与工程指标差异 |

新输入严格拒绝额外字段、重复 ID、越界页码和跨任务引用。分页默认 20 条、最多 100 条；`gap_ids` 为 1 至 200 个唯一 ID。

首版 `strategy` 只有 `DROP_CONNECTION` 与 `CABLE_OPTIMIZATION`。前者只接受 `UNCONNECTED_PREMISE`，后者只接受 `SUSPECT_CABLE`。`UNRESOLVED_SERVICE_RELATION`、`INPUT_EVIDENCE_GAP` 可以查询，但不能被模型强行确认为可设计对象；混合或错误类型输入明确拒绝，不悄悄过滤。零个适用缺口时不提交生成任务，展示完整分析结果；领域生成后零候选则保留原因。

跨方案比较要求相同分析快照、源 GPKG、规则/profile 和兼容坐标依据。比较新增/移除对象、服务归属、线路几何及有证据的长度；无价格、容量或性能证据时相应指标为 null，并给缺口码。相同物理路径而归属不同应明确区分，不能宣传为不同路由；既有 ECHO 项目复用其结构比较逻辑。

不新增通用“任意命令执行”工具。不暴露批准、采纳、发布、解除保护、事务执行、事务恢复或人工判定接口。

## 6 能力发现与结果状态

`cad2gis_get_capabilities` 增加设计能力段，分别说明后端、可分析输入、策略、注册命令版本和阻断原因。保留原 G0 Mock 段的真实含义，不因增加设计功能把整个 G0 目录标成 REAL。缺少可信注册时注册项目功能不可用，不影响独立转换和可用的现网设计能力。

任务状态继续使用 `QUEUED/RUNNING/CANCEL_REQUESTED/SUCCEEDED/FAILED/CANCELLED/INTERRUPTED`，只增加任务类型。任务成功表示分析或计算过程完成；业务结果另以 `generation_outcome` 表达 `CANDIDATES_GENERATED`、`NO_ELIGIBLE_GAPS` 或 `NEEDS_INFORMATION`，不得混淆为工程批准。

候选保留领域 `design_status`，新增对象必须为 CANDIDATE；约束使用原 `PASS/FAIL/UNVERIFIABLE/NOT_APPLICABLE/ERROR`。MCP 摘要显式给出 `construction_grade=false`、`publication_status="NOT_PUBLISHED"` 和原生缺失条件。不可生成的对象保留逐项原因，不伪造空白成功、完整覆盖率或人工采纳进度。

文本解释只负责排序和说明候选，不构成证据。路线依据仅来自源图、冻结 profile、适用工程规则及既有约束结果；不能将模型回忆的标准或合成测试政策写成正式行业规范。

## 7 进度 取消与上下文控制

两类设计任务复用现有串行 worker、状态锁、队列上限 16 和 request_key 绑定机制。`DESIGN_ANALYZE` 默认超时 600 秒，`DESIGN_GENERATE` 默认超时 600 秒；宿主可显式配置。幂等键绑定可信调用者、源版本、策略、规范化缺口集合和规则/profile 摘要；同键不同请求拒绝。

取消只作用于本任务拥有的 worker/子进程，不按 AutoCAD、QGIS 或 Python 程序名结束其他程序。确认自有进程退出后才标记 CANCELLED；重启将未完成任务标记 INTERRUPTED，不自动重跑或恢复人工事务。

Harness 复用已验证的长轮询适配层：最多等待 20 秒，同任务状态读取间隔至少 2 秒。其 `cad2gis_wait_for_job` 是 Agent 适配层扩展，不重复注册为两个同名工具。其他客户端可继续使用原 `cad2gis_get_job` 和退避查询。

新增工具的模型可见 JSON 必须完整且有界；默认目标为包括 text、structuredContent 和转义开销的序列化响应不超过 28000 字符。通过分页或省略整项大字段并返回登记工件引用控制大小，不剪断 JSON、ID、证据或几何坐标。单条候选仍过大时仅返回摘要和工件引用。工件文本在 Agent 层最多每页 8192 字节，保留真实 offset/next_offset。

异常日志和进度不进入 MCP stdout。模型对失败和证据缺失可以给下一步建议，但不能通过无限重试、改状态、放宽源规则或换 Mock 消除阻断。

## 8 设计工件与预览

分析任务至少登记冻结快照、缺口清单和摘要。生成任务登记原生候选方案、候选索引、约束与来源报告、相对于基线的差异，以及可供地图预览的 GeoJSON。所有工件有相对路径、MIME、大小和 SHA-256。

GeoJSON 是候选叠加层而非替换八层正式成果；保留来源 ID、方案/候选 ID、design_status 和坐标依据。有可定位几何时，验证其能在本地 QGIS 与原八层成果叠加且坐标一致；无可靠地理参考时不伪装为 WGS84 地图线。空间门不通过的结果仍可展示非空间解释与缺失信息。

本期不重做 Agent 地图编辑器，也不新增框选采纳界面。Agent 可切换查看方案摘要和工件引用；既有 QGIS 可视化与人工采纳流程继续独立。候选预览可重开不等于已经生成或发布新的正式图纸版本。

## 9 Harness 修复入库与本机环境

将外置实验中已验证的 Win32 原生加载修复、MCP 返回瘦身与长轮询、新旧协议连接元数据隔离、受限 Web 预设、安全启动和验证辅助代码迁为可配置模块。保留固定版本校验及原始失败回归，不编辑已安装 wheel、关闭 TLS 验证或停用持久化来假装修复。

原生文件只从同一固定运行时释放，并校验已验证的 SHA-256；发行版本不匹配时明确拒绝，不静默加载其他版本。Web 工作区兼容层复用同一内置目录选择器及原控制器/客户端，不复制另一套工作区服务。Office 预览仍可关闭。

仓库提交可移植源代码、无密钥配置模板、测试和说明。本机绝对工具路径、加密凭据、运行环境、缓存、浏览器配置及生成成果留在 D 盘并排除 Git 跟踪；本轮不升级现有 Python、QGIS、AutoCAD 或 Harness 运行时。

服务只绑定本机回环地址。API key 仍由 Windows 用户绑定的 DPAPI 文件解密到 Harness 进程环境，不写配置明文、命令行、候选文件或日志；MCP 子进程不继承模型凭据。浏览器专用配置与缓存继续位于 D 盘。保持一键打开、重复打开复用、进度可见和历史恢复。

## 10 失败合同

复用既有 `JOB_NOT_FOUND/JOB_NOT_READY/ARTIFACT_CHANGED/SOURCE_CHANGED/CONFIGURATION_CHANGED/REQUEST_KEY_CONFLICT` 等错误。新增明确错误：

- `DESIGN_SOURCE_MISMATCH`：转换、审查、分析或候选关联不符；
- `DESIGN_PROFILE_UNAVAILABLE`：缺少已注册设计规则；
- `DESIGN_INPUT_STALE`：输入、缺口或规则摘要已变化；
- `DESIGN_GAP_NOT_FOUND`、`DESIGN_GAP_KIND_UNSUPPORTED`：未知或不适用的缺口；
- `DESIGN_CANDIDATE_NOT_FOUND`：方案内不存在精确候选；
- `DESIGN_COMPARISON_INCOMPATIBLE`：比较跨越不兼容输入/规则基线；
- `DESIGN_PREVIEW_BLOCKED`：领域硬约束或空间证据阻断；
- `AGENT_FORBIDDEN`、`VERSION_CONFLICT`、`CAPABILITY_UNAVAILABLE`：保留注册客户端的类型化拒绝。

错误返回 code、message、retryable 和 required_information；领域缺失条件保留原始明细。需要人工确认的缺口不能标成可自动重试。局部输出和失败日志可登记为诊断工件，但不得标成有效候选交付。

## 11 自动化验收

单元和真实 stdio 集成至少覆盖：严格 Schema、能力发现、跨任务/身份/项目隔离、源摘要变化、规则变化、混合缺口类型、分页、有界 JSON、证据定位、幂等与取消、状态根竞争、重启恢复和失败工件。禁止能力要同时检查工具目录与实际调用拒绝，不能只靠提示词约束。

领域回归对照直接调用现有算法与 MCP 调用的语义结果：源对象、缺口分类、候选数量、几何、约束和缺失原因应一致，忽略运行时间和隔离路径差异。已注册项目额外覆盖 1.12 版本拒绝、AGENT 通道只读/预览及人工客户端隔离；不改协作者 Schema 或放宽批准合同。

测试提示注入图纸文字和恶意工件内容，确认不会改变宿主身份、输入根、策略或审批状态。默认流程不依赖本地模型、不引入模型嵌套调用；模型不可用时确定性 MCP 客户端仍能完成领域测试，但不能称为真实 Agent 演示。

实施验收需定位并处理合并全量回归的失败，再运行新功能聚焦测试、原 MCP 测试、13 个契约门及项目全量回归，保留失败原因与环境信息。检查原图、正式成果、无关用户修改及依赖不被测试或候选生成改变。

## 12 两份图纸的真实界面验收

冻结输入沿用已核验的两份源文件，目录为 `project/data/cad_input`：

| 样例 | 原始文件 | 源 EPSG | 当前业务要素与审查发现基线 |
| --- | --- | --- | --- |
| Morocco | `AGA-Al Baraka TR2-含坐标系.dwg` | 26192 | 125 个业务要素，33 条审查发现 |
| Indonesia | `APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg` | 3857 | 971 个业务要素，12 条审查发现 |

两者目标 EPSG 为 4326。输入路径及 SHA-256 同时绑定原始冻结快照与无模型预检记录；新请求与当前文件互相一致不足以替代冻结校验。以上 CRS 只适用于两份已确认样例，不是国家默认值。新规则若有经审核的合法基线变化，单独记录原因及前后差异，不直接改预期数字掩盖回归。

每份图纸各从 Agent 界面新建会话，实际执行：能力查询 -> 检查 -> QGIS 转换 -> 规则审查及来源抽查 -> 现网缺口分析 -> 分页查看适用缺口 -> 模型选择策略生成候选 -> 查看候选/证据与可比较的方案差异 -> 总结输出和未解决条件。

只有一个合法方案时不复制方案伪造比较；显示比较不可用，并用合成测试覆盖两个方案的比较合同。零适用缺口、缺少路线或规则时，展示实际结果；不能为演示制造断线、注入假住户、补写源证据或把阻断结果称为成功生成。两份图纸的验收分别报告，受阻样例不能被总体通过掩盖；确需非零空间候选而证据不足时，列出所需人工输入，等待可信配置补齐后再验收。

保留浏览器运行截图、模型工具调用与结果关联、真实任务和工件摘要。独立核验源/正式成果未变、候选未采纳、无禁止工具、无截断 JSON；原八层 QGZ 与候选叠加层通过本机 QGIS 原生重开。测试刷新和服务重启后的历史恢复。SDK 预检可辅助定位，但不能替代本轮界面完整流程证据。

## 13 评审与后续交接

本规格完成书面评审后，再编写按合同、隔离任务、领域适配、查询比较、Harness 迁入和界面验收划分的实施计划。代码使用当前 MCP 功能分支并分步提交，不直接推送共享主开发分支；不触碰现有未跟踪比赛资料。

本期不实现新的通用优化器、EJA02 对其他图纸的隐式适配、自动采纳/发布、远程多人服务或完整 Agent 地图编辑器。新增行业规则、未支持的项目适配和正式版本交付分别评审。

## 14 关联资料

- [既有本机转换 MCP 规格](2026-10-18-local-mcp-toolchain-design.md)
- [负责人及 QGIS Agent 接入交接](../../../project/docs/g1/TEAM_INTEGRATION_20261019.md)
- [1.12 真实客户端边界](../../../project/docs/g1/ECHO_CLIENT_INTEGRATION.md)
- [既有现网 DesignWorkspace](../../../project/cad2gis/design/workspace.py)
- [现网缺口模型](../../../project/cad2gis/design/gaps.py)
- [现有转换快照与证据服务](../../../project/cad2gis/mcp/evidence.py)
