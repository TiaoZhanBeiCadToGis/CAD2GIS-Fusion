# 摩洛哥 AGA-ALB-TR2 GIS 资料与现行规则

> 当前 profile：AGA-ALB-TR2。项目专用名称用于证据选择，不进入通用算法。

## 当前交付

| SITE | BOITE | PTECH | IMB | CABLE | INF | ZPM | ZNRO | 合计 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 46 | 0 | 17 | 25 | 25 | 1 | 1 | 116 |

QGIS：`data/output/final/Morocco/Shape/AGA_Morocco.qgz`。

## 已实现规则

- FDT/Rack 一律进入 SITE，不再输出 BOITE 大箱体。
- SITE 连接 7 条所属光学 CABLE，保留 7 个独立源端口和源 footprint 证据。
- BOITE 仅保留 PBO/BPE/Closure 等箱体，共 46 个。
- IMB 共 17 个。IMM 文本作为命名证据保留；服务箱体先按源边界与 CABLE 的真实接触确定，再以 PB 编号族补充，不能退化为纯最近点。
- CABLE/INF 从真实线路分别构建，INF 不作为未知 CABLE 的兜底。
- ZPM/ZNRO 各 1 个沿用现有通用生成规则，但状态仍为待复核。
- QGIS 样式保持八层、标签动态避让和底图解耦；FDT 不使用大黑色 Geometry Generator。

## 仍需人工确认

- 17 个 IMB 中只有 1 个关联获得明确人工确认，其余为候选。
- 部分 CODE、运营商、地址、状态和设备规格没有源证据，继续保持 NULL。
- ZPM/ZNRO 边界需要 GIS 组和运营资料复核。
- 当前 116 个正式要素通过结构回归，但没有覆盖整图的人工正确率。

## 资料入口

- [来源索引](./SOURCE_INDEX.md)
- [来源清单](./source/SOURCE_MANIFEST.md)
- [光缆上下游拓扑与字段顺序](./光缆上下游拓扑与字段编写顺序分析_20260819.md)
- [AGA 标注问题清单](./AGA标注批次分析与问题清单.md)
- [字段回填说明](./AGA项目字段回填模板填写说明_20260820.md)

旧文档中的 FDT→BOITE、173/173 或旧 QGZ 路径均为历史口径。
