# Q1：正式插件地图闭环

2026-10-16：按用户反馈将 Q1 从独立 Mock 演示补齐为已安装插件内的真实结果检查。
工作区为 FiberWeave-develop，基线 aa0a92b。用户明确要求接入正式入口，
本轮修改 tracenet_cad2gis/plugin.py 的注册与 dialog.py 的转换状态通知。

## 已实现

- 主插件图标展开下一排功能栏：转换 CAD、打开工程、地图选择、对象检查、问题定位、清除选择、查看全景。
- 无结果工程和转换中按能力灰显；转换完成加载或重新打开 QGZ 后自动启用。
- 对当前工程的真实对象点选/框选，读取完整属性和来源 HANDLE。
- 读取同一转换批次审核报告 findings，按业务层和 HANDLE 定位实际地图要素。
- 清除/Esc 恢复地图工具；切换工程、编辑、卸载和上下文变化使旧定位请求失效。
- 关闭面板和卸载只清理选择、工具和监听，不移除用户业务图层或修改几何。

## 数据边界

workbench/live.py 是真实插件工作台，delivery.py 是转换结果的只读显示适配器。
现有 QGZ 通常显示 Shape，完整审计属性在同批 GeoPackage。适配器要求清单、
八层和报告完整；按业务层、唯一 CODE、相同几何及共享属性建立明确映射，
再取 canonical HANDLE。CODE 是校验过的关联键，不是对象身份。
字段名使用仓库已有 DBF 别名契约；只允许空值/极小浮点序列化差异。
对象 ID 基于源指纹、业务层、HANDLE，不写入交付文件，也不宣称完成 G0 身份迁移。

问题来自真实转换报告；无对应工程对象的条目明确标注不可地图定位，不猜测坐标。
未知 CRS 仅允许属性检查。报告或源数据不一致时灰显，不显示旧审核结果为新数据。
当前兼容具名 artifacts 和 pipeline 的 file_NNN 清单，两者均为契约 1.0。

此前 workbench/session.py、dock.py 和 start_q1_qgis.ps1 保留为 G0 Mock
隔离测试。它们通过的合成测试不能作为正式安装、真实转换或 Agent 运行验收。

## 使用与交付

构建：project/scripts/build_qgis_plugin.ps1。
产品包：project/dist/qgis-plugin/FiberWeave-QGIS.zip。
在 QGIS 插件管理器“从 ZIP 安装”并重启，然后点击 FiberWeave 主图标。
点“转换 CAD”沿用现有转换对话框；打开已有结果时选择 Shape 下的 QGZ。

操作闭环：地图选择 → 点击实际设备 → 对象属性 → 问题页点击报告条目 → 地图高亮 → 清除/Esc。

## 验收

- project/tests/qgis_workbench/live_checks.py：真实交付工程下的原生 Qt/QGIS 点击、框选、问题、清除、转换状态、关闭重开、卸载和属性变化回归。
- project/scripts/acceptance_installed_qgis.py：在隔离 profile 的实际已安装插件上，使用真实 DWG 执行 dialog → QgsTask → worker → presenter，再验证地图闭环和截图。
- 相关 Python 回归覆盖 Q1、G0、插件适配器和已有工程/光纤/审核集成；不是全仓库测试声明。
- 本地 report.json、截图和重新转换成果保存在忽略的 project/data/temp/installed-q1-*，不打进插件包。

本轮记录：135 项相关 Python 测试通过；真实已安装插件执行 DWG 转换及 10 项
宿主检查通过（125 个对象）。属性修改拒绝回归也已通过。最终默认配置复验通过，
工具栏可见，安装目录内 1005 个包文件与最终 ZIP 逐项哈希一致。
证据目录：project/data/temp/installed-q1-20261016-135046。
旧默认插件保存在该目录的 default-plugin-backup 中；代码尚未提交或推送。

## 与 Agent 队友对接

你负责地图、工具状态和交叉验收；Agent 队友负责 Harness/边车、工具白名单、
异步通信及 Agent Dock/Adapter；项目负责人维护 commands、scene、领域算法和依赖。
团队从同一确认提交使用独立功能分支和工作目录，交接提交或补丁，不共同改同一工作区。

真实工作台由 qgis.utils.plugins['tracenet_cad2gis'].workbench 获取，桥接点是
agent_snapshot()、selectionContextChanged、locate_from_snapshot(snapshot, object_ids)。
仅在 QGIS 主线程调用，边车只收 JSON；返回时由 Adapter 使用 queued signal 回主线程。
保留发起请求时的原始快照，模型不重写视图令牌。清除、重选、工程变化后拒绝旧结果。

真实转换快照明确标为 conversion_snapshot_v1，包含视图令牌、选择代数、源指纹、
工程路径、CRS 和对象 ID。它尚不是 G0 SelectionContext，不可直接传给 G0 命令。
G0 队友可继续用相同 Mock fixture 联调 selection.inspect；真实 Provider 的统一身份/
revision 映射仍由共享契约负责人完成。本轮没有运行模型或宣称真实 Agent 权限验收。
