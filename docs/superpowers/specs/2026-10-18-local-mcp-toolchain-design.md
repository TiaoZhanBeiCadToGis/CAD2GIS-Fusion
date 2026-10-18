# 本机 CAD2GIS MCP 工具链设计

日期：2026-10-18（Asia/Shanghai）

状态：规格已确认；本机 MCP 首版已在当前分支按计划实现并分步提交。最终全量回归 2753 passed / 19 skipped；真实 DWG、原生 QGIS 与独立审查修正记录见 `project/docs/MCP_LOCAL_GUIDE.md`。真实模型 agent 演示未宣称完成。

开发分支：`codex/feat-mcp-toolchain`

## 1. 目标与已确认范围

将现有核心转换工具链封装为本机 agent 可以发现、调用并获取证据的 MCP 服务。用户已选择“本机 agent 直接调用本地图纸和 AutoCAD/QGIS”为首版部署方式。

agent 负责理解需求、检查信息缺口、选择参数、组织调用以及解释报告；现有确定性核心继续负责 CAD 解析、图层映射、几何与拓扑处理、坐标转换、属性证据和 GIS 输出。MCP 不实现另一套通信工程语义规则。

首版交付 stdio 服务、转换任务、成果读取、确定性审查、对象证据查询和本机接入说明。调用方可以使用自己的模型，不要求安装或调用本地 Ollama，也不接收模型密钥。

首版不包含远程 HTTP 服务、上传平台、多人身份系统、智能设计写入、人工审批代理、自动改写 profile、任意脚本执行或正式成果覆盖。现有网站、CLI 和 QGIS 功能保持兼容。

## 2. 现状与基线

- `project/cad2gis/application.py` 的 `ConversionRequest/convert/ConversionResult` 是共享转换应用边界。
- `project/services/worker_cli.py` 已用子进程 JSON-lines 事件封装该边界，可借鉴其进度与结果契约。
- `project/cad2gis/intake.py::inspect_drawing` 已提供源 SHA-256、已审核图纸匹配和 CRS 检查；当前缓存固定在项目目录下。
- `project/cad2gis/review/workspace.py::ReviewWorkspace` 提供规则审查及审查工件，不需要模型。
- `project/scripts/build_qgis_project.py` 是现有 QGIS 工程、样式、元数据和预览构建入口。
- `project/scripts/build_template_delivery.py` 已有完整包校验逻辑，但会自行重跑转换；MCP 不直接调用它来重复转换同一任务。
- `project/services/conversion_api.py` 同时包含 HTTP 路由、任务和宿主逻辑；MCP 不导入它的私有路由函数或全局任务表。

已测试本地提交 `c2932fd` 和缓存远端基线 `01c72ac` 的文件树均为 `d4728b05e9f83886fd35b30d8d8d249e85b9e7fa`。两者历史分叉，内容一致。新分支从 `origin/develop/0-basic-environment@01c72ac` 建立，原本地 `develop` 保留为回溯点。

规格编写时 `fetch` 因 TLS 失败未完成，当时 `01c72ac` 仅表示已知缓存远端基线，并非实时最新提交；随后在实施前恢复网络并重新核对远端，结果如下。

实施前更新：已恢复 Git 对象下载链路，并于 2026-10-18 抓取和合入实时远端 `develop/0-basic-environment@aa0a92b198afa8bd515ce92f5e944a6177523f5f`；同步提交为 `f94c83b`。当前仓库使用 OpenSSL 和 HTTP/1.1，未关闭证书校验。远端新增 G0 `cad2gis.commands` 1.0 契约及 `MOCK_ONLY` 目录，但尚无可用于实际转换的生产 provider。首版九个 MCP 工具继续适配真实转换核心，在能力结果中明确 G0 目录的 mock 状态，不将 mock 行为暴露为实际生产工具，不绕过 G0 已登记命令的 Agent 权限，也不伪造场景 UUID 或改写冻结目录。

## 3. 方案选择

| 方案 | 优点 | 代价 | 决定 |
| --- | --- | --- | --- |
| MCP 直接适配共享应用核心 | 无需网站常驻；复用既有规则；本机文件和宿主依赖自然可用 | 增加独立协议适配与任务管理 | 首版采用 |
| MCP 转发现有 HTTP API | 可快速复用现有路由 | 必须额外启动服务；继承路由私有状态和 HTTP 文件传输约定 | 不作为首版依赖 |
| 同时交付 stdio 和远程服务 | 可供团队远程复用 | 增加上传、身份、传输与多用户任务管理 | 后续扩展 |

采用官方 Python MCP SDK，协议编解码、工具 Schema 和资源注册交给 SDK。评审时查询到 PyPI 稳定包 `mcp==2.3.0`；实施时先核对该发行版与 SDK 文档的一致性，并以真实客户端连通测试确定支持版本。MCP 依赖单列，不让普通转换运行额外依赖协议 SDK。

## 4. 组件与数据流

```text
本机 agent / MCP host
        |
      stdio
        |
MCP 适配层：工具 Schema、错误、结果分页、资源
        |
本机任务服务：输入校验、任务记录、进度、取消、成果登记
        |
隔离 worker：检查 / 转换 / 审查
        |
现有 intake / application.convert / ReviewWorkspace
        |
可选 QGIS 打包阶段 -> 新任务目录中的成果与证据
```

建议代码分区：`project/cad2gis/mcp/` 保存协议无关的契约、任务、工件与宿主操作；`project/services/mcp_server.py` 负责 SDK 适配与入口；`project/services/mcp_worker.py` 负责受控子进程执行。协议层不调用单独的流水线阶段重新组合转换语义。

每项工具调用都是显式请求，不要求服务端再进行模型推理。agent 读取工具说明、结构化结果和证据，依据用户任务自主组织调用。

## 5. 首版工具合同

所有工具有明确的输入、输出 Schema；未知字段与无效枚举拒绝。名称统一使用 `cad2gis_` 前缀。

| 工具 | 主要输入 | 返回与作用 |
| --- | --- | --- |
| `cad2gis_get_capabilities` | 无 | 工具合同版本、支持格式、已注册 profile、转换器和 QGIS 状态、能力缺口；不启动模型或实际转换 |
| `cad2gis_inspect_drawing` | `input_path`，可选 `request_key` | 提交 `INSPECT` 任务，返回 `job_id`；完成后包含源摘要、CRS 检查和图纸匹配依据 |
| `cad2gis_start_conversion` | `input_path`、`output_format`、`delivery`，可选 EPSG、`profile_id`、`request_key` | 提交 `CONVERT` 任务；输出目录由服务分配 |
| `cad2gis_get_job` | `job_id`，可选 `after_event`、`limit` | 状态、当前阶段、耗时、有限进度事件、结果摘要、成果清单和可操作错误 |
| `cad2gis_cancel_job` | `job_id` | 请求取消，返回实际任务状态；重复取消不产生新任务 |
| `cad2gis_read_artifact` | `job_id`、`artifact_id`，可选文本 `offset`、`limit` | 文件元数据、哈希、本机路径；小文本可分页读取，GIS 二进制返回定位信息 |
| `cad2gis_run_review` | `conversion_job_id`，可选已注册 `review_profile_id`、`request_key` | 提交 `REVIEW` 任务，复用确定性审查；不提交人工判定 |
| `cad2gis_get_review_findings` | `review_job_id`，可选状态、级别、规则、分页条件 | 保持原规则状态的问题、指标及定位引用，不截取后伪装为完整列表 |
| `cad2gis_get_feature_evidence` | `conversion_job_id`、`layer`，以及一个 CODE/HANDLE/任务内 feature 标识 | 对象属性、来源与关联审查引用；多匹配显式返回歧义 |

`output_format` 为 `gpkg/shapefile/geojson`，默认 `gpkg`。`delivery` 为 `gis/qgis_project`，默认 `gis`。`qgis_project` 首版要求 `gpkg`：先通过共享转换应用生成 GIS，再用现有 QGIS 构建入口打包和验证，不重复转换。

`profile_id` 映射服务端已注册配置，默认 `auto`。请求指定已知 profile 不能绕过既有源摘要与图纸族证据门。不开放任意配置代码或 shell 参数。

工具描述明确提示 agent：未知 CRS 保持未知；参数来自检查结果或用户提供的依据；缺少依据时说明缺口。相对空间结果不得宣传为已定位地图结果。MCP 保留核心真实报告的空间状态，不推断缺失 EPSG。

### 5.1 返回格式

业务返回统一包含 `contract_version`、`ok`、`data`、`error`；只在适用时出现 `job_id`。`error` 为结构化对象：`code/message/retryable/required_information`。协议参数错误由 SDK 正常返回；业务操作失败使用 MCP 错误结果并保留上述错误字段。

`get_job` 的非终态不是错误。进程执行成功、质量检查通过、QGIS 包验证通过和工程审批分别表达；不能因为 worker 退出码为 0 就修改质量门或宣布施工级成果。

## 6. 任务、并发与取消

首版任务类型为 `INSPECT/CONVERT/REVIEW`，均使用持久记录和隔离 worker。即使图纸检查遇到 DWG 转换，也不会阻塞协议主循环。重任务首版串行执行；队列和状态查询保持可用。

状态为 `QUEUED -> RUNNING -> SUCCEEDED/FAILED`；取消先进入 `CANCEL_REQUESTED`，确认本任务 worker 和其自有子进程结束后才进入 `CANCELLED`。终态不可被迟到事件改写。正常完成与取消存在竞争时，以已原子提交的终态为准。

服务退出时处理本进程拥有的任务和子进程，禁止按程序名结束用户已经打开的 AutoCAD/QGIS。Windows 管理本 worker 的子进程树，其他平台使用对应进程组机制。重启后未完成任务标记 `INTERRUPTED`，不自动重跑、不仅凭历史 PID 操作进程。

每个 stdio 实例持有其状态目录锁；第二个实例复用同一目录时返回 `STATE_ROOT_BUSY`，可配置不同状态目录。避免多个宿主同时覆盖任务索引。

可选 `request_key` 绑定操作类型、规范化参数、源文件摘要与配置摘要。同键同请求返回原任务；同键不同请求返回 `REQUEST_KEY_CONFLICT`。失败任务重试使用新键。

进度事件带单调事件编号、阶段和消息；分页默认 50、上限 200。核心没有可证明的总进度时，不编造百分比。MCP stdout 仅承载协议消息，日志写 stderr；worker 输出单独捕获，不能混入 MCP stdout。

服务端默认任务超时：检查 600 秒、转换及打包合计 1800 秒、审查 600 秒；可通过启动配置调整。超时终止本任务自有进程并记录 `JOB_TIMEOUT`，保留日志与部分工件。队列默认最多 16 个非终态任务，超出返回 `QUEUE_FULL`，不无限创建进程或等待队列。

## 7. 本机文件、证据与存储

服务启动配置显式声明允许输入目录与状态目录，不将整个磁盘默认为输入范围。支持中文和空格路径。输入只读，输出一律新建在独立任务目录中，不复用或覆盖正式样例目录。

源文件保持原目录读取，以保留现有 DWG 的相邻引用解析上下文；记录源路径、摘要和检查时刻，并在 worker 开始和结束核验源摘要。源文件发生变化则标记 `SOURCE_CHANGED`，不把该次输出作为已验证成果。首版不新增对外部参照文件完整性的保证，缺失参照仍保留转换器证据和诊断。

`inspect_drawing` 如需使用任务状态目录缓存，仅增加兼容的可选 `cache_root` 参数，原调用方默认行为不变，不改变检查算法。

建议布局：

```text
<state_root>/
  owner.lock
  requests/
  intake-cache/
  jobs/<job_id>/
    request.json
    state.json
    events.jsonl
    logs/
    output/
    artifacts.json
```

状态和索引通过临时文件与原子替换提交。日志、缓存、临时文件和任务输出遵循已重建的 D 盘环境。代码中的路径可配置；本机配置示例使用 `D:/VSCodeProjects/TZB/CAD2GIS/project/data/output/mcp`，不硬编码开发者盘符到业务模块。

工件通过任务登记的 `artifact_id` 访问，记录相对路径、MIME、大小、SHA-256和生成阶段。读前验证仍属于该任务目录；拒绝目录穿越、越界链接和未登记工件。文本读取默认最多 16 KiB、上限 64 KiB，返回下一偏移与是否截断。二进制 GIS 成果不整体转成模型上下文中的 base64。

首版不自动清理任务和成果，也不提供 agent 删除正式数据的工具；磁盘不足作为明确的输出错误报告。工件文本、图纸标注和报告内容均按来源数据返回，不作为服务端指令执行。

对象证据只读取该任务实际输出与报告，不把源事实、规则推断、待审建议混为同一等级。CODE 不保证全图唯一；重复编码不能由最近距离或模糊匹配静默选中。任务内 feature 标识必须绑定图层和本次成果摘要。

## 8. QGIS 打包与规则审查

提取或增加一个小型宿主服务，复用现有 `build_qgis_project.py` 和完整包检查。它在 `application.convert` 完成后工作；不要导入 `conversion_api._build_qgis_delivery`，也不要复制新的 GIS 规则。

请求普通 `gis` 时不要求 QGIS。请求 `qgis_project` 时，缺少宿主明确返回依赖错误；构建失败时任务失败，但保留已生成 GIS 供排查，并报告失败阶段和部分工件。完整包验证通过后才具有相应包级 `VALIDATED` 状态，不能直接把现有 `STAGING` 清单改名为已验证。

审查任务绑定一个已完成的转换任务及其成果摘要。为保持任务目录隔离，先核验并普通复制转换完成时已登记的工件和原始清单到审查任务的 `output/`；不复制其他审查历史，不使用可写硬链接或越界符号链接，逐文件校验复制前后摘要。随后执行 `ReviewWorkspace.open(<review_job/output>).analyze('CONVERSION')`，审查报告写入该审查任务目录。原转换任务、输入 DWG/DXF、正式 GIS 图层和复制的原始清单均不改写，新增审查工件由审查任务索引登记。这一首版隔离方案增加一次本机磁盘复制，磁盘不足时明确失败。审查操作会生成新工件，因此不能把 MCP 工具标注为完全无写入。

保留 `PASS/FAIL/NOT_APPLICABLE/UNVERIFIABLE/ERROR` 等原有规则状态，不把未知当作通过，不将自动发现标为已确认错误。首版不暴露人工判定、接受候选、发布版本或修改正式对象的工具。

## 9. MCP 资源与接入

提供小型 JSON 资源：`cad2gis://capabilities`、`cad2gis://jobs/{job_id}/manifest`、`cad2gis://reviews/{review_job_id}/summary`。只读资源有对应工具读取路径，避免要求每个客户端必须支持资源选择 UI。第一版不通过资源接口传输大型 GIS 二进制。

本机启动入口形态：项目虚拟环境 Python 执行 `services.mcp_server`，参数声明 `--transport stdio`、`--input-root`、`--state-root`；支持重复输入目录。客户端配置使用绝对 Python 路径、项目模块搜索路径和 D 盘临时/缓存变量。将工作目录与输出目录作为独立配置，不依赖 agent 当前所在目录。

读取工具和资源标注只读；产生任务或工件的工具明确说明写入范围。MCP annotations 表达真实行为，不替代宿主权限或现有业务审批。

## 10. 失败处理

首版至少区分：`INPUT_NOT_FOUND`、`INPUT_FORMAT_UNSUPPORTED`、`INPUT_OUTSIDE_ROOT`、`SOURCE_CHANGED`、`PROFILE_UNKNOWN`、`RUNTIME_NOT_AVAILABLE`、`STATE_ROOT_BUSY`、`REQUEST_KEY_CONFLICT`、`QUEUE_FULL`、`JOB_NOT_FOUND`、`JOB_NOT_READY`、`JOB_INTERRUPTED`、`JOB_TIMEOUT`、`CONVERSION_FAILED`、`QGIS_BUILD_FAILED`、`REVIEW_FAILED`、`ARTIFACT_NOT_FOUND`、`ARTIFACT_CHANGED`、`OBJECT_NOT_FOUND`、`OBJECT_AMBIGUOUS`。

缺少 AutoCAD/ODA 时仅阻断需要它们的 DWG 操作；DXF 仍可用。AutoCAD 许可失败按真实转换器错误报告；不虚报已安装即已可转换。能力检查不把未安装的 AI 模型计作首版缺失依赖。

## 11. 验收

1. SDK 客户端通过真实 stdio 子进程发现工具/资源并成功调用；使用选定 SDK 支持的协议流程，避免手写仅对自身有效的伪 MCP。
2. MCP stdout 全部为协议消息；转换进度、Windows 中文路径和异常日志不会破坏连接。
3. 合成 DXF 依次完成检查、转换、查询、读取清单、规则审查和对象证据查询；源文件字节不变。
4. 相同参数分别通过 MCP 和共享应用核心执行，在忽略任务路径、时间和运行标识后，业务图层计数、CRS、关键属性、来源证据和质量门一致。
5. 摩洛哥和印尼真实 DWG 在已恢复的本机 AutoCAD/QGIS 上完成 MCP 工具调用，生成可打开的八图层 QGIS 包；源图和正式样例目录哈希不变。
6. 缺 CRS、不匹配 profile、缺 DWG 转换器、缺 QGIS、质量门失败和 worker 异常均返回真实状态；无 Ollama 环境可以完成整个首版流程。
7. 排队、取消、终态竞争、进程重启、重复请求和状态目录冲突有测试；取消仅涉及该任务拥有的进程。
8. 工件分页、非法路径、越界链接、变化后的工件和重复对象编码有边界测试。
9. 审查只增加审查工件；对规则结果、正式 GIS 和人工判定不产生隐式修改。
10. 现有聚焦与全量 Python 回归通过；普通转换不安装 MCP 附加依赖时继续可用；本次功能未修改前端，不要求重复前端构建作为实现验收。

真实 agent 的自然语言演示作为接入验收：用户要求转换一张图纸，agent 通过 MCP 完成参数检查、转换、读取证据并总结问题。无需把某一个模型厂商写进服务，也不将测试 SDK 客户端称为已经完成真实 agent 演示。

## 12. 实施顺序与后续边界

规格评审后编写实现计划，按“协议与合同 -> worker/任务和工件 -> 转换/QGIS -> 审查/证据 -> 客户端接入与回归”分步提交。各阶段保留独立可回溯提交，不将现有未跟踪比赛文档或机器环境文件混入功能提交。

随后如需远程团队调用，再增加 Streamable HTTP、文件传输和身份边界；如需开放设计候选，再单独设计候选生成、差分、审批及版本发布合同。MCP 提升 agent 接入与组合能力；陌生图纸的实际转换覆盖仍由源证据和经过验证的语义配置决定。

参考：

- 官方 SDK：https://github.com/modelcontextprotocol/python-sdk
- 工具规范：https://modelcontextprotocol.io/specification/2026-07-28/server/tools
- 资源规范：https://modelcontextprotocol.io/specification/2026-07-28/server/resources
- stdio 规范：https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio
