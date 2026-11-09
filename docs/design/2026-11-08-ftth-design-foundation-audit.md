# FiberWeave 1.5.13 专用设计底座现状审计

日期：2026-11-08。审计对象是本机已安装1.5.13，不以仓库旧metadata中的1.0.0推断当前能力。

## 结论

已有通用几何编辑、原生撤销、工作层保存、网络分析和候选工作流代码。不能概括成全部空壳；当前专业绘制动作与通信关系维护之间存在明显断层。应优先补齐日常设计操作，而非增加分析按钮。

本次没有修改插件、用户QGIS窗口、业务图纸或1.5.13求解算法。动态测试仅对C盘隔离样例执行，未复制影像或模型。

## 取证范围

- 已安装目录：`C:/Users/ssss/AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave`。
- 核心已安装模块：`engine/qgis_plugin/cad2gis_design/workbench/{editing,editor,planning,network,live}.py`及`map_tools/draw.py`。
- 动态环境：QGIS 3.44.13-Solothurn；使用真实QgsVectorLayer、GPKG提供者、EditSession与原生undoStack，非模拟接口。
- 最终动态凭据：[audit.json](C:/Users/ssss/Documents/FiberWeave/FTTH设计底座审计_20261108/native_085856/audit.json)。
- 审计脚本：`C:/Users/ssss/AppData/Local/Temp/fiberweave-ftth-audit-20261108.py`。
- UI按钮和回调通过代码追踪，未把代码存在等同为全部真人点击验收完成。

## 能力清单

| 能力 | 当前情况 | 证据与限度 | 本轮补齐方向 |
|---|---|---|---|
| 转换成果创建工作层 | 已有实现 | create_working_copy复制八层到engineering.gpkg；GeometryEditor.create要求完整转换工程 | 三种来源统一入口 |
| 空白工程进入同一绘制工作区 | 编辑入口缺少闭环 | create要求wb.ready与转换manifest；通用新项目/求解面板不等于该编辑工作区 | 新建GPKG/项目、Profile与CRS |
| SITE/BOITE/PTECH/IMB点绘制 | 通用几何可用 | 真正新增点、UUID及CODE；无设备类型专用放置流程 | 设备模板、连续放置与安装关联 |
| 线与面绘制 | 通用几何可用 | DrawGeometryTool支持捕捉、撤销上一点及完成；最终只传几何到add_geometry | 分成承载、光缆、服务区动作 |
| 原生吸附提示 | 有实现 | 使用snappingUtils与QgsSnapIndicator；编辑器启用工作层12像素吸附 | 保留原生设置，增加合法端点过滤与歧义选择 |
| 移动、顶点与单层撤销 | 已动态验证基础能力 | 原生undo/redo将线长30m还原20m、再回到30m | 业务操作覆盖关系与派生值 |
| 放设备时配置业务属性 | 不完整 | 新BOITE的TYPE/CAPACITE/CODE_PTC均为空；保留未知本身正确，但表单缺少引导 | 中文业务表单与显式模板选择 |
| 沿承载段生成光缆 | 缺少地图绘制闭环 | 新画CABLE的ORIGINE/EXTREMITE/CODE_INFRA/LONGUEUR均为空 | 两端设备、连续承载路径和有序多对多关联 |
| 改线同步长度 | 动态复现缺口 | 几何20→30m后LONGUEUR仍20，提交并重开仍旧值 | 长度与几何进入同一操作 |
| 设备改编号维护引用 | 动态复现缺口 | BOITE UUID不变，CODE变为RENAMED-PBO，光缆仍引用旧CODE | UUID关系与兼容CODE字段同步 |
| 移动设备带动已连接端点 | 动态复现缺口 | 移动前设备和线端均x=500020；设备移至500025后线端仍500020 | 明确已连接关系的端点联动与影响预览 |
| 删除关联设备前检查 | 动态复现缺口 | 被光缆引用设备可删除并成功保存，CABLE保留失效引用 | 默认阻止悬空删除，提供重接或级联方案 |
| 跨图层连续操作 | 使用受限 | 当前图层有修改时切换类型要求先保存或放弃 | 统一工作区与跨图层事务 |
| 校验保存、GPKG重开 | 已验证基础能力 | commit失败检查、项目写入检查、真实重开；不是跨八层关系的原子业务提交证明 | 跨表提交与失败回滚验收 |
| 网络/容量/接入分析 | 有实际调用链 | planning调用build_network/plan_growth/plan_completion；结果生成新场景 | 复用，不将它当作专用绘制已完成 |
| 拓扑、工程量和交付 | 有实现与入口 | live_operations/live_quantities/publication等模块存在，本次未全部动态重验 | 编辑后失效标记和增量重算接入 |
| 逐纤熔接设计 | 不能按现有只读拓扑宣称完成 | 只读光纤拓扑、关系模型与完整可编辑接续流程是不同能力 | 单独列为后续详细设计，不混入本轮完成率 |

## 与此前FiberQ分析的关系

参考项目内两份已冻结调研，而非宣称FiberQ目前发布版本或功能：

- `project/docs/architecture/深入学习FiberQ对FiberWeave项目后续优化的影响_20261011.md`第4、8节。
- `project/docs/architecture/光纤智能设计三类竞品对标与FiberWeave融合路线_20260928.md`第4节。

应借鉴专用设备与线路工作流、路径和光缆分离、稳定身份、原生吸附、长度同步和失败可见。不能只复制图标数量，也不能用交换格式有字段证明已实现逐纤设计。

## 源码与发布链风险

当前仓库`project/qgis_plugin/cad2gis_design`仍有旧版入口；本机运行的workbench与live_network主要存在于安装包和`.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine`。该打包目录editing.py与已安装文件SHA256一致，但主源码目录尚无workbench和live_network.py。

实施第一步必须冻结1.5.13基线，把本轮需要维护的模块及依赖纳入明确的源码/构建路径。不能只在安装目录加功能，也不能用旧源目录重打包覆盖1.5.13算法修复。无需复制整个插件、模型或影像。

## 用户已确认的范围

同时支持空白工程、CAD转换成果、算法候选图纸，统一工作区。其余细节以配套设计稿中明确标注的实现建议为准，未宣称用户已逐项批准。
