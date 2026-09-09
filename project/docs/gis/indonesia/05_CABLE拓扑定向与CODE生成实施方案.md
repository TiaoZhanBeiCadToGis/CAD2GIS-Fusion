# 印尼 CABLE 拓扑定向与 CODE 生成实施方案

> 状态：已实施；2026-09-09 按模型连续走线纠正道路分叉误作光学分叉，参见 06 号审图记录
>
> 日期：2026-09-01
>
> 适用样本：`APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg`
>
> 目标：排除图例伪要素，修正 Sling Wire 八层归属，以双 FDT 根拓扑生成可追溯的 CABLE 角色、端点和正式 CODE。

## 1. 已确认事实

1. 源图 `CABLE TYPE` 区域中的 288C/24T、144C/12T、36C/3T 短线是图例样线，不是物理网络资产。当前输出中的源 HANDLE `4B64`、`4B65`、`4B67` 只作为本样本回归锚点，正式算法必须依据区域分区排除，不能把 HANDLE 写成通用删除规则。
2. `SLING WIRE` 是承力吊线，工程语义属于架空物理承载设施，不是光纤光缆。Gorontalo 正式八层交付中应进入 `INFRASTRUCTURE`，不得继续占用 CABLE 数量。
3. 源图存在两个独立通信根：
   - `FDT-01` 对应 `DMPH-1.010`；
   - `FDT-02` 对应 `DMPH-2.011`。
4. 两棵树下的 FAT/BOITE 已有稳定源 CODE，例如 `DMPH-1.010.A01`、`DMPH-2.011.B05`。这些源身份强于重新发明的全局流水号。
5. 物理光缆层可显式提取容量、束管数和长度；当前正式 `TYPE_CABLE`、完整 `ORIGINE/EXTREMITE`、`CODE/NOM` 已由证据门禁生成。
6. 摩洛哥 Golden 存在两类 CODE 习惯：
   - EJA02 155/155、Plan de récolement 119/120 条光缆复用下游设备编号；
   - HCA02/HCA03 使用分支或托盘内流水号。
   因此“从根向下生成”是依赖顺序，不代表所有项目必须使用同一全局流水格式。
7. 当前 AGA 实现按角色分组后以 CAD HANDLE 排序生成流水号。该方式稳定，但不表达下游对象身份，本方案不直接改动 AGA 已冻结 CODE。

## 2. 设计原则

- 先分区、后成图：图例、原理图、材料表只提供证据，不产生正式业务几何。
- 先设备、后线路：SITE、BOITE、IMB 的正式身份先于 CABLE 端点和 CODE。
- 先拓扑、后命名：不得先生成 CABLE.CODE，再倒推 ORIGINE/EXTREMITE。
- 一棵树一个根：两个 DMPH 根分开定向，禁止通过布局距离或相近线条串树。
- 下游身份优先：下游设备有稳定 CODE 时，CABLE.CODE 从下游 CODE 派生，不使用易漂移的全局流水号。
- 自动接受不等于人工准确：断线、环路、多根、多入边、平行线路歧义进入复核，不强填正式值。
- 配置驱动：Gorontalo 的根映射和项目代号进入图纸画像，不写国家名称分支或 HANDLE 特判。

## 3. 业务层归属

### 3.1 图例样线

物理交付前先运行区域分区：

1. 识别 `LEGEND`/`CABLE TYPE` 标题、表格行、样线与配对文字；
2. 样线只进入图例码本，用于解析物理线的容量和束管数；
3. 样线几何不得进入 CABLE 或派生 INFRASTRUCTURE；
4. 本样本对 HANDLE `4B64/4B65/4B67` 设置回归断言，证明历史遗留已消除。

### 3.2 Sling Wire

Gorontalo 图纸画像将 `SLING_WIRE` 从 CABLE 重映射到 INFRASTRUCTURE：

| 字段 | 值或规则 |
|---|---|
| 八层图层 | `INFRASTRUCTURE` |
| `TYPE` | `AERIEN` |
| 源子类 | 保留 `SLING_WIRE`、源图层、HANDLE 和图例证据 |
| 光纤容量 | 空 |
| CABLE 角色 | 不适用 |
| 光学端点 | 禁止 |
| 基础设施端点 | 仅在唯一命中正式 PTECH 时填写 |
| `CODE/NOM` | 以源 HANDLE/稳定键冻结为 `INF-IDN-GOR-{SEQ:06d}`；NOM 无源名称时跟随 CODE |

不得因 Sling Wire 连接 FAT 与 Homepass，就额外制造一条 RACCORDEMENT 光缆。只有源图存在实际光缆或明确入户光缆证据时，才能产生该 CABLE。

INF 的 `TYPE_LOG` 只在其来源 HANDLE 或唯一几何关系可绑定一条已确认
CABLE 时继承 Transport/Distribution/Raccordement；多候选保持空值并进入
复核。INF CODE 是正式设施身份，不代表它具有光纤容量。

### 3.3 光学 CABLE

只有物理区中明确的 FO/C/T 光缆几何进入 CABLE。容量由对象图层或同图纸唯一图例映射提供，不能根据拓扑层级猜测。

## 4. 双根拓扑定向

### 4.1 图纸画像

在 `gorontalo_dmph.yaml` 中显式配置：

```yaml
telecom_delivery:
  cable_delivery:
    strategy: multi_root_downstream_code
    project_code: IDN-GOR
    root_bindings:
      DMPH-1.010: FDT-01
      DMPH-2.011: FDT-02
    role_prefixes:
      TRANSPORT: CTR
      DISTRIBUTION: CDI
      RACCORDEMENT: CDR
    fibre_module_size: 12
    fibre_module_decision_source: HUMAN_REVIEW_20260902
```

配置值来自已确认 SITE 与源设备命名，不从文件名临时截取。其他新图纸必须单独确认项目代号和根绑定。

### 4.2 物理线组装

当前 CAD polyline 是绘图几何，不一定一条就等于一个业务 CABLE。组装流程为：

1. 排除非物理区域和非光学线；
2. 按源 HANDLE、原始路线、拓扑框架和 DMPH 根分组；
3. 在唯一接触的 SITE/BOITE 位置对路线进行节点化；
4. 合并同一对业务设备之间的连续碎线，形成逻辑 CABLE；
5. 无光设备证据的普通几何节点只作内部路由节点，不能直接写入 ORIGINE/EXTREMITE；
6. 无 BOITE/接头证据的物理分叉不能推断光学分叉；明确连续源走线可以折返共用走廊，否则保持待复核；
7. 保存所有贡献 HANDLE、原始 WKT 和修复信息。

逻辑 CABLE 数量由组装结果决定，不以当前 16 条物理光缆碎片为固定验收数量。

严格门控仍要求同一来源 HANDLE、唯一父树和 SITE 根、完整连续设备序号，以及连通无环的物理走廊。但物理树不能直接充当光学树。对于已折叠的连续光缆，保存的 `ORIGINAL_ROUTE_WKT` 必须独立证明每个设备具有唯一精确源顶点，设备顺序与源顶点顺序一致（允许整线反向），且源走线从 SITE 开始；通过后用 `SOURCE_WALK_DEVICE_PATH_V3` 截取相邻设备之间的原始模型顶点段；同 HANDLE 物理路径只作连通门禁，不能覆盖源平行间距，允许折返经过杆位或先前设备，不向 FDT 添加额外支路。源顺序冲突转入 review。编号、粗线重叠和纸空间布局单独不足以建立上述关系；核心算法不读取国家名、工程名、坐标或固定 HANDLE。

FAT 从原光缆接触点移动到最终 PTECH 挂杆点时，必须先修正来源路线：只查找 `CONNECTED_CABLE_HANDLE` 完全相同且在 FAT 旧点精确相交的路线节点；同一 HANDLE 在该节点相交的全部分段一起移动到最终点，不同 HANDLE 和仅邻近的线路不动。此步骤发生在逻辑 CABLE 组装前，避免 finalizer 从旧路线重新制造断口。

### 4.3 分树与定向

每个 `TOPOLOGY_TREE_ROOT` 独立构图：

1. 校验根绑定的 SITE 唯一存在；
2. 从 SITE 执行 BFS/最短无歧义路径遍历；
3. 靠近根的一端写 `ORIGINE`，远离根的一端写 `EXTREMITE`；
4. 一条 CABLE 只能属于一个根；
5. 跨根、多入边、环路、端点多候选或不可达对象进入 review；
6. 端点正式值只能引用 SITE、BOITE 或 IMB 的正式 CODE。

### 4.4 角色规则

| 上游 | 下游 | `TYPE_CABLE` | 条件 |
|---|---|---|---|
| NRO/OLT SITE | FDT SITE | `TRANSPORT` | 必须存在真实物理光缆和明确设备证据 |
| FDT SITE | FAT/BOITE | `DISTRIBUTION` | 根树与端点均唯一 |
| FAT/BOITE | FAT/BOITE | `DISTRIBUTION` | 位于同一根树且方向唯一 |
| FAT/BOITE | IMB | `RACCORDEMENT` | 必须存在实际入户光缆几何 |

移除三条图例样线后，当前 Gorontalo 样本没有已证明的 NRO/OLT→FDT 物理光缆，因此不能为了填满图例制造 TRANSPORT。Sling Wire 也不能作为 RACCORDEMENT 的替代证据。

## 5. CODE 与 NOM

### 5.1 优先级

1. 源 CAD 已有合法且唯一的 CABLE CODE：原值优先；
2. 无源 CODE、但上下游和角色均已确认：采用下游设备派生规则；
3. 下游缺 CODE、存在多入边或角色未确认：只保留候选，不生成正式 CODE。

### 5.2 正式格式

```text
<角色前缀>-<项目代号>-<下游设备CODE>
```

示例：

```text
CDI-IDN-GOR-DMPH-1.010.A01
CDI-IDN-GOR-DMPH-2.011.B05
CTR-IDN-GOR-FDT-01
CDR-IDN-GOR-BAT-000000417
```

为避免项目段重复，实际格式化器应先检查下游 CODE 是否已带
`IDN-GOR-`：已带时只拼接角色前缀，未带时再拼接项目段。
角色前缀采用 Morocco Golden 已验证的 `CTR/CDI/CDR`，正式业务角色仍写入
`TYPE_CABLE=TRANSPORT/DISTRIBUTION/RACCORDEMENT`，不把前缀当作角色证据。

CODE 保留源设备中的 `.`，当前合法字符规则已支持 `- _ / .`。不把容量、长度、日期或 CAD HANDLE 写入业务 CODE。

### 5.3 唯一性与稳定性

- 每个正式下游对象正常只能有一条入边；下游 CODE 派生后天然唯一。
- 同一对象出现多条无明确标识的入边时，不自动追加猜测流水号，而是报告拓扑冲突。
- 若源证据明确证明平行双缆，应优先采用源线路标识；只有人工批准后才增加稳定后缀。
- manifest 绑定逻辑资产稳定键、贡献 HANDLE、正式 CODE、规则版本和状态；重复运行不得改变已冻结 CODE。
- 当无现场人工名称时，`NOM=CODE`；若源图以后出现独立现场名称，则保留现场名，不覆盖。

### 5.4 处理和显示顺序

CODE 身份不依赖流水顺序，但报告、属性表和人工复核表按以下顺序输出：

```text
TRANSPORT → DISTRIBUTION → RACCORDEMENT
根节点 → 拓扑深度 → 分支 A/B/C → 下游 CODE 自然顺序 → 稳定键
```

这保留“先上游、后下游”的人工阅读习惯，同时避免增删一条线路导致后续所有 CODE 变更。

## 6. 可回填字段与边界

当逻辑 CABLE 通过正式拓扑门禁后，可以回填：

- `ORIGINE`、`EXTREMITE`；
- `TYPE_CABLE`；
- `REF_PM`（按根绑定到 `FDT-01` 或 `FDT-02`）；
- `CODE`、`NOM`；
- 已有证据支持的 `CAPACITE`、束管审计字段和 `LONGUEUR`；
- 唯一承载关系存在时的 `CODE_INFRA`、`MODE_POSE`。

除图纸画像已明确授权的规划默认外，不得自动填写：

- `NB_FIBRE_UTIL`、`NB_FIBRE_DISP`：Gorontalo 规划图经画像批准可写 `0/容量`，但必须标记 `PROFILE_DEFAULT`；其他图纸缺少纤芯分配、端口占用或熔接表时保持空值；
- `FABRIQUANT`、`REF_PRODUIT`、`TYPE_FIBRE`、`DIAMETRE`：缺少对象级产品证据；
- `STATUT`、产权方和管理方：缺少明确图层、图例或外部台账证据；
- ZPM/ZNRO 边界或 CRS：不属于本轮命名推导范围。

本图纸已作单图人工裁决：`MODULO=12` 表示每束管 12 芯，束管数按
`TUBE_COUNT=CAPACITE/MODULO` 计算。因此 48C 正式写为 4T。该规则只由
Gorontalo 图纸画像启用，不扩展为全球默认值。

源对象图层 `FO Cable 48C_2T` 与图例 `FIBER 48C/4T` 存在冲突时，正式值采用
图例及人工裁决支持的 4T；原始 2T、图例 4T、最终 4T、`MODULO=12` 和裁决来源
同时写入 GPKG 审计证据。Shapefile 仍以赛方正式字段为主，不承担完整审计。
容量不能被 12 整除或缺少容量时，不套用该计算，继续进入人工复核。

## 7. 实现边界

为隔离风险，新增图纸画像驱动的多根 CABLE finalizer，不直接把 Morocco 单根假设改成全局行为：

1. 通用区域分区继续负责剔除图例业务几何；
2. Gorontalo 画像负责 Sling Wire 目标层覆盖和两棵根绑定；
3. 新的多根 finalizer 负责物理线组装、定向、角色和下游派生 CODE；
4. Morocco 现有 single-root finalizer 保持兼容；
5. 通用端点关联补充非光学 CABLE 排除门禁，防止其他图纸的 Drop Duct/Feeder Route 被再次写入光学端点；
6. 仓库方法论、Indonesia 文档和用户技能副本同步更新，不能只在单个开发者目录修改规则。

预计涉及：

- `project/cad2gis/spatial_zone.py`
- `project/cad2gis/drawing_semantics.py`
- `project/cad2gis/network_postprocessor.py`
- `project/cad2gis/topology_builder.py`
- 新增或独立封装 multi-root CABLE finalizer
- `project/config/semantic_profiles/gorontalo_dmph.yaml`
- `project/cad2gis/qgis_style_catalog.py`
- Indonesia 文档、仓库技能方法论及对应测试

## 8. 验收标准

### 8.1 自动测试

- 图例区光缆样线不进入业务 CABLE/INFRASTRUCTURE；
- 本样本 HANDLE `4B64/4B65/4B67` 不出现在正式八层业务记录；
- 25 条 Sling Wire 不在 CABLE，进入 INFRASTRUCTURE 且 `TYPE=AERIEN`；
- Sling Wire 不含光纤容量和光学 ORIGINE/EXTREMITE；
- 两个根组件不串联，跨根候选被拒绝；
- 43/43 FAT 都是正式 CABLE 的精确端点，不能仅靠复核层或相交记录替代；
- 7 个来源路线尾端、36 个来源路线内部节点完成同 HANDLE 证据化共点，不同 HANDLE 交叉线保持不动；
- 完整有序父树得到 43 条正式设备间 CABLE，组装与定向复核层均为 0；
- 已确认 FDT→FAT、FAT→FAT 线路为 DISTRIBUTION；
- 没有实际光缆时不生成 TRANSPORT/RACCORDEMENT；
- 正式 CABLE.CODE 可由下游 CODE 追溯，唯一且重复运行稳定；
- 无独立现场名称时 `NOM=CODE`；
- Gorontalo 正式光缆写入 `MODULO=12`，48C 写入 `TUBE_COUNT=4`；源 `2T` 与图例 `4T` 冲突仍可从 GPKG 审计字段追溯；
- Morocco 既有回归不变化。

### 8.2 成品验证

1. 先在临时输出目录完整重跑 Indonesia；
2. 对比八层数量、字段填充率、跨层外键和 review 项；
3. 运行全量测试和 `validate_current_deliveries.py`；
4. 用 PyQGIS 重载 QGZ，确认 CABLE 图例只按 `Transport/Distribution/Raccordement/Unknown` 主类展示，子项只显示实际存在内容；
5. 视觉检查 FDT、FAT、Sling Wire、CABLE 和 Homepass 关系；
6. 正式覆盖前归档当前 `final/Indonesia`；
7. 仅在 QGIS 未占用目标文件时覆盖正式成品；
8. 更新 CHANGELOG、HANDOFF、ISSUES，并记录自动接受与人工确认的区别。

## 9. 非目标

- 不从容量大小猜测 Transport/Distribution/Raccordement；
- 不从 Sling Wire 自动制造入户光缆；
- 不重命名原有 SITE、BOITE、PTECH、IMB 的已确认源 CODE；
- 不把 Gorontalo 根绑定推广为 Indonesia 全国规则；
- 不为了让所有字段非空而填入厂家、状态、已用/可用纤芯等无证据值；
- 不在本轮重编号已经冻结的 Morocco AGA CABLE.CODE。AGA 的下游派生命名可作为后续独立迁移议题。
