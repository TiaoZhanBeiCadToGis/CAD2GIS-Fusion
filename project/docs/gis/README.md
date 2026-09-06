# GIS 与数据组现行口径

> 适用范围：八图层语义、图纸区域划分、属性证据、拓扑修复和 QGIS 交付。
> 更新时间：2026-09-06。

本轮 GIS 复核统一使用 [2026-09-06 前置资料与双基线清单](./20260906_GIS复核基线与前置资料清单.md)：当前正式转换成果锁定 `1768c5e`，智能设计输入继续锁定 AGA v31；`e162c44` 与 final99 仅作历史证据。

## 八个业务图层

| 图层 | 当前职责 |
|---|---|
| SITE | FDT/Rack 等网络根节点；所有所属光学 CABLE 必须连接到逻辑 SITE 点 |
| BOITE | FAT、PBO、BPE、Closure 等箱体，不包含 FDT |
| PTECH | 电杆、支撑点及 DMPH/FAT 的共点锚点 |
| IMB | 建筑服务单元；保留 IMM 名称和来源证据 |
| CABLE | 有实体几何和设备拓扑证据的光缆；非光学线只有在目标模型明确要求时才可作为子类 |
| INFRASTRUCTURE | 线路承载设施，文中简称 INF；可包含经工程语义确认的 Sling Wire，但不得作为未知 CABLE 的兜底 |
| ZPM | PM 服务区，仅在源边界或充分证据存在时生成 |
| ZNRO | NRO 服务区，仅在源边界或充分证据存在时生成 |

FDT 的源矩形、端口或块边界是拓扑证据，不是最终的大箱体业务几何。最终 FDT 一律进入 SITE。

## QGIS 图层树与图例

- 八个父图层使用 QGIS 原生计数显示为 `图层名 [实际数量]`，不把数字写死到数据源名称中。
- 每层的通用标准细分类和符号均保留；当前图纸没有该类要素时显示 `[0]`，不再从图例中删除。
- 子类计数由规则渲染器根据实际字段计算。0 数量仅表示当前数据未匹配，不会创建占位图元，也不会回填无证据属性。
- CABLE 图例先按 `Transport / Distribution / Raccordement / Unknown` 主类组织，再在主类内显示实际存在的容量子项；不得把容量本身当作角色证据。
- CAD 图例中的 family 分组不等于八层归属。Gorontalo 已确认 Sling Wire 是 `INFRASTRUCTURE/AERIEN`；其他图纸必须重新依据对象工程语义或 profile 证据判断。
- 点标注使用统一目录中的碰撞优先级：`IMB > SITE > BOITE > PTECH`。只有在同一位置无法同时放置时才隐藏较低优先级文字；图元、属性、符号及全局地图钩子均不改变。

`IMB.BPE_CODE` 是跨层服务关系，不是 BOITE 安装方式证据。即使服务关系已确认，也不得据此填写 `BOITE.MODE_POSE=IMMEUBLE`；该字段只接受 BOITE 自身块属性、明确复合类型或同等强度的源证据。

当 `Imm` 文字位于两栋建筑的共墙附近时，不能只按文字插入点所在面或最近 PBO 决定。系统先建立“源标签—候选服务面”二部图；仅当全部参与标签与服务面存在唯一完整一一匹配时才自动消歧，并把 IMB 精确落到该面的末端 PBO。存在第二套完整匹配时继续留空关系并进入复核。

## 证据优先级

1. 可复现的 DWG/DXF HANDLE、块属性、模型/纸空间对象和真实几何接触；
2. `TOPOLOGY` 布局、DMPH 父树、端口表、材料表和图例的跨布局一致性；
3. GIS 组对具体对象的人工确认；
4. 已通过真实图纸回归的 profile 规则；
5. 名称、颜色、线型和邻近关系；
6. 无法证实的候选，保持 NULL 或进入 review，不自动编造。

同一模型空间 HANDLE 可被多个纸空间视口显示。此时视口归属只能作为证据之一，不能覆盖 DMPH 父级或拓扑树。

## 地区入口与当前数量

| 地区 | 当前交付 | 现行说明 |
|---|---:|---|
| Morocco / AGA-ALB-TR2 | 125 | [morocco/README.md](./morocco/README.md) |
| Indonesia / Gorontalo | 981 | [indonesia/README.md](./indonesia/README.md) |

新图纸必须经过 `profile=auto` 探测；区域特殊事实只能进入配置覆盖层。不得把 AGA、Gorontalo 的项目名、坐标或 HANDLE 写进通用算法。

## GIS → 开发闭环

1. 登记源文件版本、哈希、布局和适用范围。
2. 将结论标为 `CONFIRMED / CONDITIONAL / PENDING / REJECTED`。
3. 在语义 profile 中表达地区差异，在通用模块中实现可复用算法。
4. 增加单元测试和交付回归契约。
5. 生成完整 QGIS 包，在不同缩放级别核验图层、拓扑、标签和底图交互。
6. 人工复核后才能把 candidate 晋级为 confirmed。

当前不足和验收缺口统一见 [progress/ISSUES.md](../progress/ISSUES.md)。
