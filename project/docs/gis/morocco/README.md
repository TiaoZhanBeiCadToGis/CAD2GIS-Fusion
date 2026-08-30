# 摩洛哥 AGA-ALB-TR2 GIS 资料与现行规则

> 当前 profile：AGA-ALB-TR2。项目专用名称用于证据选择，不进入通用算法。

## 当前交付

| SITE | BOITE | PTECH | IMB | CABLE | INF | ZPM | ZNRO | 合计 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 46 | 0 | 17 | 25 | 34 | 1 | 1 | 125 |

QGIS：`data/output/final/Morocco/Shape/AGA_Morocco.qgz`。

## 已实现规则

- FDT/Rack 一律进入 SITE，不再输出 BOITE 大箱体。
- SITE 连接 7 条所属光学 CABLE，保留 7 个独立源端口和源 footprint 证据。
- BOITE 仅保留 PBO/BPE/Closure 等箱体，共 46 个。
- IMB 共 17 个。`Imm xx` 文本作为对象身份和建筑类型证据保留；服务箱体先按源边界与 CABLE 的真实接触确定，再以 PB 编号族补充，不能退化为纯最近点。
- 17 个 IMB 均已由源标签、建筑面和末端 PBO 关系唯一解析。`Imm 08` 的文字锚点邻接面 2/11，但全局标签—服务面二部图只有一套完整匹配：`Imm 09→面 2` 后，`Imm 08→面 11→PBO-AGA-ALB-TR2-241`；IMB 与该 PBO 精确共点。
- IMB 服务关系不再反推 BOITE 安装方式；当前 46 个 BOITE 中 `MODE_POSE=IMMEUBLE` 为 0，图例中的 `PBO IMMEUBLE [0]` 只是完整标准目录。
- CABLE/INF 从真实线路分别构建，INF 不作为未知 CABLE 的兜底。当前 34 条 INF 不是 34 条独立源管道，而是已确认承载关系在交汇节点处 noding 后得到的 34 条 node-to-node 网络边；每段保留源 CABLE HANDLE，安装类型无证据时仍为 NULL。
- ZPM/ZNRO 各 1 个沿用现有通用生成规则，但状态仍为待复核。
- QGIS 样式保持八层、标签动态避让和底图解耦；IMB 标注冲突优先级高于 BOITE，FDT 不使用大黑色 Geometry Generator。

## 仍需人工确认

- 17 个 IMB 的服务关系均由通用图约束派生，未伪装成人工确认；其中 `Imm 08` 使用 `GLOBAL_UNIQUE_LABEL_FACE_MATCHING` 证据，其余为源标签唯一面。
- 部分 CODE、运营商、地址、状态和设备规格没有源证据，继续保持 NULL。
- ZPM/ZNRO 边界需要 GIS 组和运营资料复核。
- 当前 125 个正式要素通过结构回归，但没有覆盖整图的人工正确率。

## 资料入口

- [来源索引](./SOURCE_INDEX.md)
- [来源清单](./source/SOURCE_MANIFEST.md)
- [光缆上下游拓扑与字段顺序](./光缆上下游拓扑与字段编写顺序分析_20260819.md)
- [AGA 标注问题清单](./AGA标注批次分析与问题清单.md)
- [字段回填说明](./AGA项目字段回填模板填写说明_20260820.md)

旧文档中的 FDT→BOITE、173/173 或旧 QGZ 路径均为历史口径。
