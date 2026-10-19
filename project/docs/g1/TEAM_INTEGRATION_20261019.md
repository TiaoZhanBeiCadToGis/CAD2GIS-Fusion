# 负责人交付与队友接入清单（2026-10-19）

## 共同代码基线

同步目标是本仓库既有主开发分支 **`develop/0-basic-environment`**。拉取该分支最新提交后，三人从同一基线联调；已有功能分支先保存自己的修改，再合入远程主线，保留各自功能提交，不使用强制重置。

从仓库根目录更新远程引用，并在自己的功能分支合入：

```powershell
& project/scripts/invoke_project_git.ps1 fetch origin
& project/scripts/invoke_project_git.ps1 merge origin/develop/0-basic-environment
```

负责人生产/测试检查点为 `09fa035`，此前验收文档检查点为 `48a9fc7`。本次交接补充只改文档；最终同步提交以远程分支为准。

- 命令协议显式使用 **1.12**；原生分阶段生成版本仍为 **1.11**。两者均不是插件发行版本，不能据此修改 metadata 为“1.12”。
- 推荐 Python 3.12，公共依赖见 `project/requirements.txt`。已验证项目 Python 3.12.4 和 QGIS 3.44.13 自带 Python 3.12.13；不要把某一运行时的包目录直接复制给另一运行时。
- ECHO 实际求解需要注册宿主中的 SciPy/NumPy 等依赖。便携命令/消费模块不导入 Qt；Agent 边车不导入 PyQGIS，不直接打开领域服务。
- 同一事务的预览、批准与恢复应保持已注册宿主的项目、策略和 producer 一致。两套验收运行时分别验证，不互换预览产物；依赖或策略变化后不能通过重新计算文件摘要复用旧批准。
- 原始资料、真实验收工作副本、私有计划和本地密钥不随代码提交。代码自带合成夹具；真实数据仍按项目的数据交接方式提供。

## 三人修改边界

| 负责人 | QGIS 队友 | Agent 队友 |
|---|---|---|
| commands、scene、领域算法、事务、身份、插件入口与公共依赖 | workbench、map_tools、presenters、i18n、临时图层和地图交互 | agent、Harness/边车、工具网关、Agent Dock/Adapter |
| 提供真实能力与注册入口，处理领域拒绝原因 | 消费命令与候选，不复制算法或审核状态机 | 消费允许的查询/预览，不实现另一套领域逻辑 |

`plugin.py`、metadata 和公共依赖由负责人统一集成。队友提交自己的注册需求与模块，不各自重写共享入口、Schema 或默认协议版本。需要额外能力时先确认现有描述符和类型，不能读取 `client._provider` 等私有对象绕过契约。

## 统一注册与能力发现

可信宿主构造 `cad2gis.commands.host.ProjectHostRegistration`：注册原生工作副本路径、持久化的 `IdentityBindings`、真实/合成样本分类、输出根、生成模板、确认的 CRS 和项目策略。注册配置来自可信项目配置，不接受模型临时提供的路径、身份、价格或策略对象。

- QGIS：调用 `plugin.register_command_host(registration, actor_id=..., contract_version="1.12")`，使用返回的客户端或 `plugin.command_client`。
- Agent：由可信网关单独创建 `registration.open(actor_id=..., channel="AGENT", contract_version="1.12")`；不要复用 QGIS 客户端。网关从可信连接绑定身份/通道，模型不能选择或更改它们。
- 要将 Agent 建议交给同一设计者批准，两通道使用同一已注册项目操作者、不同固定通道。不同操作者不能借用原操作者预览的宿主授权。
- 从 `client.commands()` 读取实际 REAL 能力；不要把 G0 Mock 的完整按钮清单当作真实宿主已实现能力。缺失能力显示不可用，协议不匹配明确处理，不能静默退回 Mock。
- `fw_uuid` 是对象关系和选择主键；CODE、显示名称、文件路径和几何均不能替代身份。保存并复用项目的身份绑定，不能每次打开随机生成。

## QGIS 队友接入顺序

1. 接入工作台注册与 `client.refresh()`，验证当前项目、场景、revision、CRS、选择上下文及能力。
2. 用 `client.prepare(...)` 接入只读对象、关系、证据、问题和预览，保留结果状态、validation 与 missing_items。
3. 对 `design.propose_echo` 成功 PREVIEW 的句柄调用 `EchoPortfolioView.from_prepared(prepared)`。`overview()` 用于缺口与范围，`options()` 用于候选列表，按 `structure_digest` 选择，`layer(digest)` 生成临时层。
4. 地图采用 `view.project_crs` 所指的原始坐标；公开验收数据为 EPSG:4326。策略的米制度量 CRS 只用于距离运算，不能用它给原坐标重新贴标签。按 `selection(digest, uuids)` 对接精确 UUID 双向定位。
5. 用 `differences(a, b)` 显示站点、走廊、建筑归属和规格变化。站点/走廊相同而建筑归属不同，应如实显示，不能宣传成不同物理路由。
6. 人工选择后用 `transfer_parameters(digest, reason=...)` 准备 `design.transfer_echo`。展示这次精确预览的 diff、校验和缺口；只有用户确认动作调用 `approve()`。
7. **发送前持久化原 execution**，再 `execute()`；成功后核对回执、刷新上下文、读取实际工作层并清理对应临时层。不要仅凭本地预览宣布已写入。
8. 验证方案切换、取消、地图工具退出、项目切换、保存/重开、卸载与取消关闭。清理仅针对自己创建的临时资源，不能删无关图层。取消卸载时保留客户端注册。

地图对象必须保留 CANDIDATE、来源和工程缺口。界面翻译修改表现文本，不能改命令 ID、UUID、规范枚举或持久化业务值。耗时任务与地图对象操作分开调度，PyQGIS 对象仅在 QGIS 允许的线程使用。

## Agent 队友接入顺序

1. 网关绑定项目操作者和 `AGENT` 通道，严格按 1.12 Schema 解析输入输出。
2. 只暴露当前 REAL 描述符中 `READ/READ`、`PREVIEW/PREVIEW` 能力；`approve`、`execute`、事务结果查询与恢复均不暴露给 Agent。
3. 工具输入限命令允许的参数；策略使用已注册引用，不能开放宿主注册、任意 Python、Shell、任意文件或内部 provider/service 访问。
4. 展示真实预览、证据、缺口及拒绝原因；写入建议交由独立人工界面重新准备并批准。Agent 的建议或文字确认不等于人工批准。
5. 测试超时、取消、崩溃、提示注入、身份/项目/通道隔离、密钥脱敏和本地降级。失败不自动执行写入或换一个执行 ID重试。

HiGHS 内部求解是有界阻塞调用，取消在调用前后检查，不能承诺中途杀掉原生求解线程。求解有时间限制和有限候选范围，不能把它描述为全项目全局最优。

## 过期、失败与恢复

| 情况 | 消费端处理 |
|---|---|
| `REVISION_CONFLICT` / `CONTEXT_MISMATCH` / `PREVIEW_EXPIRED` | 刷新当前项目，重新准备并展示新预览，需要时重新人工批准；不能修改旧 execution 借用旧批准 |
| `VERSION_CONFLICT` / `CAPABILITY_UNAVAILABLE` | 明确提示版本或能力不支持，不自动降级为成功 |
| `CRS_REQUIRED` / 缺策略 / 未适配人工保护 | 显示具体缺口，通过可信项目配置或后续负责人适配解决，不造默认值绕过 |
| `PROJECT_RECOVERY_REQUIRED` / 中断后 PENDING | 人工侧打开 `registration.open(..., channel="QGIS", recovery_only=True)`，查询并显式恢复已保存的原执行 ID；完成后重新打开普通客户端 |
| `result(未知执行ID)` | 返回 `None`；表示没有该结果，不能当作已完成或自动重发新操作 |
| `recover(未知执行ID)` | 现有服务抛 `SceneError`，错误码 `NOT_FOUND`；消费端处理该类型化失败 |

恢复专用客户端没有普通命令/上下文权限；Agent 不能打开。重试已完成操作使用原 execution，返回原回执；新意图使用新预览和新批准。不得通过删事务数据库、重导原始事实或重跑优化器“恢复”。

## 后端能力阅读索引

| 接入范围 | 资料 |
|---|---|
| 最新统一客户端、人工批准与恢复 | [ECHO_CLIENT_INTEGRATION.md](ECHO_CLIENT_INTEGRATION.md) |
| ECHO 有限联合模型及使用边界 | [ECHO_RESEARCH.md](ECHO_RESEARCH.md) |
| 基础读取、场景与 CAD | [README.md](README.md)、[LOCAL_SCENE.md](LOCAL_SCENE.md)、[CONVERSION_PREVIEW.md](CONVERSION_PREVIEW.md) |
| 拓扑、影响与 G2 | [NETWORK_ASSEMBLY.md](NETWORK_ASSEMBLY.md)、[NETWORK_PREVIEW.md](NETWORK_PREVIEW.md)、[NETWORK_IMPACT.md](NETWORK_IMPACT.md) |
| 审核、工作层和导出 | [REVIEW_TRANSACTIONS.md](REVIEW_TRANSACTIONS.md)、[WORKING_COPY_TRANSACTIONS.md](WORKING_COPY_TRANSACTIONS.md) |
| 原生分阶段生成、跨轮局部生成与人工保护 | [STAGED_REGENERATION.md](STAGED_REGENERATION.md)、[INCREMENTAL_REGENERATION.md](INCREMENTAL_REGENERATION.md)、[PLANNING_CONTROLS.md](PLANNING_CONTROLS.md) |

可移植 1.12 Schema 在 `project/cad2gis/commands/schemas/v1_12`，合成协议示例在 `fixtures/v1_12`（同 commands 目录）。真实客户端联调例见 `project/tests/commands/test_echo_client_integration.py`，使用合成工作副本，不依赖私有验收目录。

## 三人联合验收清单

- [ ] 三人使用同一代码基线、项目身份绑定、策略及协议，QGIS 与 Agent 读取同一对象得到相同 UUID/结果。
- [ ] 真工作台显示候选、结构差异、缺口，临时层坐标与双向选择正确；切换/取消/退出后正确清理。
- [ ] Agent 真 Harness 能查询和预览，不能批准、写入或恢复；超时/取消/崩溃/注入测试通过。
- [ ] 人工界面显示精确 diff，发送前保存 execution，批准后刷新上下文并核对回执和实际工作层。
- [ ] 提交中断后新进程用原执行 ID精确恢复，重试不重复写入，旧预览不覆盖新状态。
- [ ] 目标 QGIS 安装、保存、重开、项目切换、关闭/取消关闭和卸载通过；原始资料及无关图层不变。
- [ ] 提交各自测试结果、失败原因和演示截图/录屏，再判定 1.2 联合验收。

负责人已有证据：完整单进程 **3632 passed、5 existing skipped、73 warnings、0 failures/errors**，本轮客户端新增 34 项均通过；13 契约门通过。公开 47栋/804服务需求、57条原事实保持、18个选中候选、2完成/0待恢复事务，项目 Python 与真实 QGIS Python 独立重开通过；QGIS 基础图层/选择/渲染/清理通过。此证据不代替上表队友工作台与 Harness 的实机联合验收。

当前 ECHO 转入工作层不等于原生 ECHO 安装或局部再生成；已有人工保护需显式适配，不支持时明确拒绝。候选仍为 CANDIDATE/NOT_PUBLISHED/construction_grade=false。物理逐纤/端口、真实工程单价/BOM、合法走廊与施工认证不在这次有限研究模型中，不能在界面中标成已完成工程设计。
