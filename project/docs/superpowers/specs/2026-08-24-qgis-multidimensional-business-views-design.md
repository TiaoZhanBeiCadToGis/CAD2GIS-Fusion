# 八图层业务主视图与多维审计视图设计规格

> 日期：2026-08-24
> 状态：项目负责人已批准，v26 已实施并通过自动验证
> 范围：仅摩洛哥 QGIS 分类表达、样式生成架构与回归门禁
> 不在范围：印尼、对象识别与几何修复、字段事实改写、`final/Morocco` 覆盖

## 1. 背景与问题

v25 已将八图层的业务事实、扩展维度和证据状态写入统一分类合同，但便携 QGZ 将多个维度平铺为同一级图例：

- CABLE 使用“网络角色 × 容量区间”，形成 13 个并列规则，并把准确芯数降级为 high/medium/access。
- INFRASTRUCTURE 将正式 `TYPE`、内部 `INSTALL_ENV` 和证据兜底并列，类别重复且 AGA 的通用承载线过淡。
- ZPM 使用 `BOUNDARY_STATUS` 作为主图例，业务身份不突出，填充和边界不明显。
- PTECH、ZNRO 虽有配置值域，但空图层 QML 没有完整分类目录。

本设计把资产事实、业务查看方式和审计证据分离。图例完整不代表制造对象；空图层仍为 0。

## 2. 设计原则

1. 业务主图例首先回答“对象是什么、位于网络哪一层”。
2. 具体容量、安装方式等源事实不得降级成模糊区间，也不得被其他字段推导覆盖。
3. 证据状态通过次级边框、线型或独立审计视图表达，不冒充业务类型。
4. 样式目录可以包含零数量类别，资产层不得为了图例完整而生成要素。
5. QGIS 样式不得改变正式字段、几何、CODE、拓扑和对象数量。
6. 同一份声明式样式目录驱动普通 QGIS 工程和便携 QGZ，避免两套硬编码规则漂移。

## 3. 架构

### 3.1 语义合同

`config/multidimensional_classification.yaml` 继续定义八图层合法字段、值域、证据门槛和禁止推断项。它不保存颜色、线宽或图例展开状态。

### 3.2 QGIS 样式目录

新增 `config/qgis/telecom_legend_catalog.yaml`，为八图层声明：

- 主分类字段和固定类别顺序；
- 中英文图例名；
- 颜色、符号、线型、线宽和透明度；
- 次级视觉字段；
- 空类别是否保留；
- 业务视图与审计视图的显示规则；
- CABLE 容量线宽表和容量颜色表。

### 3.3 通用生成器

新增 `cad2gis/qgis_style_catalog.py`：

- 校验八图层样式目录完整性；
- 构造分类、分级和嵌套规则；
- 为零要素图层输出固定图例；
- 为未知或目录外值生成显式兜底规则；
- 同时供 `scripts/build_qgis_project.py` 和 `scripts/prepare_morocco_qgis_delivery.py` 调用。

生成器只读取字段并构造 QML/QGZ XML，不回写业务要素。

### 3.4 查看模式

QGZ 提供两个命名查看模式或等价命名样式：

- `Business / Network View`：默认打开，突出网络角色、施工对象类型和服务区身份。
- `Capacity / Audit View`：突出具体芯数、证据等级和待复核状态。

两个模式引用同一组八业务图层，不复制数据、不增加第九业务层。

## 4. CABLE 设计

### 4.1 事实与判定

`TYPE_CABLE` 由确认的 SITE/BOITE/IMB 端点和从唯一 SITE 根遍历得到；`CAPACITE` 来自 CAD 图层、对象文字、块属性或材料表。二者独立保存。

四套 Golden 的 452 条 CABLE 表明容量只能作为先验或异常提示：144 芯中 30 条为 DISTRIBUTION、2 条为 TRANSPORT；24 芯同时存在 DISTRIBUTION、RACCORDEMENT 和 TRANSPORT。禁止使用“大容量即 TRANSPORT”的确定性规则。

AGA 当前 25 条为：

- 7 条 `TRANSPORT + 144 FO`；
- 18 条 `DISTRIBUTION + 48 FO`。

其角色依据拓扑，不依据容量。

### 4.2 默认网络视图

顶层按 `TYPE_CABLE`：

| 角色 | 颜色 | 语义 |
|---|---|---|
| TRANSPORT | 深蓝 | 根站点至一级汇聚/主干 |
| DISTRIBUTION | 绿色 | 配线与下游分配 |
| RACCORDEMENT | 洋红 | 用户接入支路 |
| 未知 | 灰色虚线 | 角色证据不足 |

角色下按具体 `CAPACITE` 建立二级规则，图例显示 `144 FO`、`48 FO` 等原值。容量只控制有限级差的线宽，不控制角色。

### 4.3 容量视图

按准确 `CAPACITE` 着色，标准目录包括 1、4、8、12、16、24、48、64、72、96、144、288 和未知。模板中较稳定的 64 蓝、16 洋红、24 黑予以保留；其他容量冻结为项目统一色板。

角色作为次级线型或属性显示，不从容量计算。当前项目实际存在的容量优先显示，完整目录保留在样式配置中供未来项目和智能设计使用。

### 4.4 智能设计

设计顺序为：确定拓扑角色 → 汇总下游需求 → 选择容量 → 校验角色与容量组合。容量可产生风险提示但不能改写 `TYPE_CABLE`，例如 1 芯 TRANSPORT、144 芯 RACCORDEMENT进入复核。

## 5. 其他图层业务主分类

### 5.1 INFRASTRUCTURE

主分类使用正式 `TYPE`：SOUTERRAIN、AERIEN、FACADE、IMMEUBLE、COLONNE MONTANTE、AUTRE；另设“已确认承载、安装类型待定”和“未知”兜底。

`INSTALL_ENV` 仅作为内部辅助维度，不再与正式类型重复平铺。AGA 34 条派生承载线保持正式 `TYPE=NULL`，显示为明显的蓝灰色宽半透明承载带；不得因包裹 CABLE 而填成 SOUTERRAIN。INFRASTRUCTURE 保持在 CABLE 上方，但透明承载带应允许下方容量/角色线可辨认。

### 5.2 ZPM

业务主图例固定为“ZPM / PM 服务区”。使用 15%–20% 蓝色填充、1.2–1.5 明亮蓝色边界和 `CODE` 面标签。

`BOUNDARY_STATUS` 只控制边框：权威或 GIS 核实为实线，源确认是长虚线，算法候选为点划线，未解决为灰色点线。证据状态不再作为三个并列业务类别。

### 5.3 ZNRO

即使当前要素数为 0，也输出“ZNRO / NRO 服务区”“候选边界”“未解决边界”预设。使用红棕或紫红色系，与 ZPM 区分。零数量图例不生成 ZNRO 对象，也不填写 CODE、REF_NRO 或边界。

### 5.4 PTECH

即使当前要素数为 0，也输出 APPUI/POTEAU、CHAMBRE、ANCRAGE FACADE、IMMEUBLE、AUTRE、INCONNU。采用模板式蓝、紫、橙、绿、灰色圆点。

`PTECH_FUNCTION` 用于牵引、转向、接续、入口、架空支撑和挂箱能力分析，在审计/设计视图中使用，不挤入默认主图例。

### 5.5 SITE、BOITE、IMB

- SITE 保持点对象，默认按 ROOT/其他网络角色表达，正式 TYPE 无证据时仍为空。
- BOITE 保留已批准的本体、功能、安装方式和状态多维方案，不删除原有规则。
- IMB 保持点表达和建筑业务分类；已记录的 IMB/BOITE 底图定位问题不在本次解决范围。

## 6. 数据流与错误处理

1. 流水线生成八图层和证据字段。
2. 分类器只填有证据的业务或扩展维度。
3. 样式生成器读取图层字段定义与样式目录。
4. 缺少可选字段时使用未知样式；缺少主分类字段、非法过滤表达式或八图层目录不完整时构建失败。
5. 便携 QGZ 使用相对 GPKG 路径并写入业务/审计查看配置。
6. 验证器检查数据身份、样式目录、QGZ 数据源和分类覆盖。

目录外容量不得静默落入相邻容量；应显示为“其他容量 <原值>”或明确未知，并在报告中提示扩充目录。

## 7. 实施范围

预计修改或新增：

- `config/qgis/telecom_legend_catalog.yaml`
- `cad2gis/qgis_style_catalog.py`
- `scripts/build_qgis_project.py`
- `scripts/prepare_morocco_qgis_delivery.py`
- `scripts/validate_morocco_delivery.py`
- 分类、QGIS 合同和验证测试文件
- 八图层标准草案的实施状态说明

`multidimensional_classifier.py` 原则上不改变 CABLE 事实判定；只有验证发现接口字段不完整时才做最小扩展。

## 8. 验收

### 数据不变门禁

- v25 与新候选八层对象数完全一致。
- HANDLE/CODE 身份集合与几何逐层一致。
- AGA CABLE 仍为 7 条 TRANSPORT/144 FO 和 18 条 DISTRIBUTION/48 FO。
- INF 34 条正式 TYPE 仍为空，FACILITY_ROLE 仍为 CARRIER。
- PTECH、ZNRO 仍为 0。

### 样式门禁

- 默认 CABLE 图例先显示角色，再显示准确容量；不出现 high/medium/access。
- 容量视图包含准确容量色板和未知兜底。
- INF 不再出现四组重复 Internal environment 图例。
- AGA 通用承载线清晰可见且不遮住 CABLE。
- ZPM 业务身份、边界和 CODE 清楚可见。
- PTECH、ZNRO 在 0 要素时仍有完整预设分类。
- BOITE 原有多维分类不退化。

### 自动验证

- 新增配置合同、嵌套 CABLE 规则、空图层目录和未知兜底测试。
- 运行相关聚焦测试和完整 `pytest`。
- 运行摩洛哥交付验证器，要求全部门禁通过。
- 生成新的隔离候选目录，不覆盖 v25 或 `final/Morocco`。

### 人工验证

在真实 QGIS 中切换两个查看模式，检查图例层级、颜色、透明度、标签、底图可读性和八层重载。自动 XML 校验不能替代该视觉验收。

## 9. 明确保留的风险

- 四套模板的个别容量颜色不一致，本项目必须冻结统一色板，不能宣称为官方标准。
- ZPM 原始 HANDLE 追溯链缺口继续保留复核状态。
- IMB/BOITE 与卫星底图的精度和重合表达继续按问题记录暂缓。
- 无 PyQGIS 的环境只能完成 QML/QGZ XML 与数据验证，最终视觉正确性需 GIS 人员确认。
