# FiberWeave QGIS Plugin

Install `releases/FiberWeave-QGIS.zip` through QGIS 3.44 LTR → Plugins → Manage and Install Plugins → Install from ZIP. Restart QGIS after upgrades. The package includes the shared conversion engine and portable CAD parser.

The bundle includes the shared core and portable ezdxf sources. The worker uses QGIS Python. Start with the built-in offline DXF demo; DWG additionally requires AutoCAD, ODA File Converter or LibreDWG.

Conversion and spatial review use the same core as the website. Models are optional; unavailable inference preserves rule results. Candidate design review is a separate technical preview with frozen inputs.

Complete installation and website startup: repository root README.md.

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
