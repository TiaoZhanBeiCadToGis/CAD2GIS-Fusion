# 印尼图纸规则知识库（Gorontalo）

更新时间：2026-08-09

GIS 原始资料、语义确认状态、待复核问题和开发交接统一见 [`docs/gis/indonesia/`](../gis/indonesia/README.md)。本文记录当前代码已实现并经过 v6 回归的行为；两者冲突时不得直接改规则，应先在 GIS 交接清单完成证据闭环。

## 结论

印尼 DWG 的异常上方图块不是 AutoCAD 凭空生成的对象。它们在 DWG 的 modelspace 中本来就存在，AutoCAD accoreconsole 只是把它们完整写入 DXF；ODA 作为降级转换器也可能保留同一批对象。根因是图纸把 FDT/FAT 拼接详图、说明框和业务设备放在同一 modelspace，若只按关键词匹配，`FDT STRUCTURE`、`FAT SP`、`Line` 等会被误判成 BOITE/CABLE/机房。

## 图层处理原则

### 保留为业务要素

- `FDT DWG`：3 个真实 FDT 块，进入 BOITE。
- `FAT DWG`：44 个真实 FAT 块，进入 BOITE。
- `NEW POLE ...`、`EXISTING POLE`：进入 PTECH。
- 带有明确光缆语义的线路：进入 CABLE。

### 只保留为证据，不进入八大业务层

印尼 profile 对下列图层设置 `DETAIL_LAYOUT`：

`FDT STRUCTURE`、`FAT SP`、`FDT SP`、`FAT AREA FDT 1`、`FAT INFO`、`BOUNDARY FAT`、`FAT AREA`、`FAT CODE`、`FAT ARAR`、`FDT INFO`、`Service Core`、`Expansion Core`、`Expansion Cores`、`moniter core`、`Line`、`COVER`、`lcp1_f1`。

其中 `Line` 是整层详图证据，而不是只过滤 Polygon：该层同时含 LINE/LWPOLYLINE/ELLIPSE，不能用单一几何类型安全区分业务线和表格线。

这些对象进入 `CAD_LAYOUT`，通过 `LAYOUT_ROLE=DETAIL_LAYOUT` 可追溯；CAD 文本进入 `CAD_TEXT`，通过 `TEXT_CONTENT` 保留原文。这样既不污染 BOITE，也不删除原始图纸信息。

## 布局与语义边界

输入图的布局不是同一类信息：

- `FDT-ALL`、`FDT-01`、`FDT-01 TOPOLOGY`、`FDT-02`、`FDT-02 TOPOLOGY`：业务总览/拓扑/布线视图，可用于确认真实 FDT、FAT 和网络关系。
- `SPLICING FDT`、`FDT LAYOUT`：FDT 内部拼接、托盘、端口和结构详图。它们是重要证据，但不是可直接落入八大业务层的现场资产。
- `Model`：混合来源空间，必须结合块名、图层、属性和版面上下文判断，不能把 `Model` 中所有线面当作业务对象。

本 profile 在预处理阶段将详图布局标记为 `DETAIL_LAYOUT`，将默认层 `0` 的正交密集网格标记为 `TABLE`；对象仍保留在 `CAD_LAYOUT`，只有确认过的设备/线路进入八大业务层。这样处理“两个大坨”不会依赖其外观猜测，而是利用布局语义把 `SPLICING FDT/FDT LAYOUT` 与现场网络分开。

## v6 真实验证

本轮使用项目中已保存的 DXF 复跑规则和输出链路；当前环境未发现可执行的 AutoCAD/ODA/LibreDWG 转换器，因此没有把“重新从 DWG 转换”冒充成已完成事实。输入 DXF 与输出路径见 `INDONESIA_MIGRATION_REPORT.md`。

- CAD 实体：6940；解析图元：5354；文字：1364/1364 保留。
- 清洗后对象：10143；版面/详图标记：6537；表格标记：114；版面/证据过滤：9890。
- 确认业务要素：253；其中自动接受：253；复核队列：0；业务对象自动接受率：253/253 = 100%。
- 证据要素：8015，另有 `CAD_TEXT=1364`；总 GPKG 输出：8268。
- 业务层分布：`BOITE=47`（`FAT DWG=44`、`FDT DWG=3`）、`PTECH=172`、`CABLE=9`、`INFRASTRUCTURE=25`。
- `FO 24 CORE`、`FO 48 CORE` 仅在业务视图中作为明确光缆图层进入 `CABLE`；`SLING WIRE` 进入 `INFRASTRUCTURE`；`napf1-f15` 和拼接详图中的 `FO * CORE` 保留为详图证据。
- `IMB`、`SITE`、`ZNRO`、`ZPM`、`机房` 本轮为空，表示本源图中没有被规则确认的对应资产，不应通过“填满八层”制造对象。
- 仍有 222 个 CAD entity 类型未被当前解析器支持；它们不进入业务层，需后续补充 `DIMENSION/LEADER/MULTILEADER/OLE2FRAME` 解析或作为审计缺口处理。
- 健康评分：0.730；设计检查错误 3835，其中 3834 为业务字段缺失，不能等同于 3835 个分类错误。

这里的“100%”只对“确认后的 253 个业务候选”计数，不对全部 CAD entity、图例、表格、详图和证据对象计数。这是为了避免用低质量的强制分类换取虚高数字。

## 与摩洛哥规则的隔离

profile 通过 `context_inference.detect_profile()` 识别。`DETAIL_LAYOUT` 规则只在 `profile=indonesia` 时生效；全局 `FDT/FAT` 语义规则和摩洛哥 BOM/ODF 处理未改写。

摩洛哥回归输出：173 个业务要素，173/173 自动接受，ODF01–ODF07 共 7 个，健康评分 0.750；与现有回归基线一致。

## QGIS 查看建议

1. 业务分析只加载八大业务层；不要把 `CAD_LAYOUT` 当作 BOITE。
2. 需要核对原图时加载 `CAD_LAYOUT`，按 `LAYOUT_ROLE=DETAIL_LAYOUT` 查看版面证据。
3. 加载 `CAD_TEXT` 并以 `TEXT_CONTENT` 配置标签，POINT 几何只是文字锚点，不是文字消失。
4. 优先使用 GPKG；Shapefile 会截断长字段名和长 JSON/文本值。
