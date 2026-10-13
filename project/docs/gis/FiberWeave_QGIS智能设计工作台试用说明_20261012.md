# FiberWeave QGIS 智能设计工作台试用说明

## 试用范围

本次试用验证一条完整但受控的辅助设计闭环：从已经遮蔽设计答案的 EJA02 场勘包生成多套候选方案，在 QGIS 中比较方案、查看证据、审核候选、撤销决定并创建不可变草案。

当前版本为 `1.1.0-preview`，始终标记为 `NOT_PUBLISHED` 和“非施工级”。它不会修改源场勘 GPKG，也不会自动发布正式八图层、占用纤芯端口或替代设计人员签字。

## 需要准备的文件

- 插件安装包：`project/dist/qgis-plugin/FiberWeave-QGIS-1.1.0-preview.zip`
- EJA02 完整成果的 `Shape` 目录，仅用于生成并核验隐藏真值隔离后的测试场勘包
- 场景规则：`project/config/survey_scenarios/eja02_reuse.yaml`
- 评分规则：`project/config/design/eja02_candidate_scoring_v1.yaml`
- 本地验收工作区：`project/data/output/eja02_engineering_workspace_v1_20261013/workspace`

完整成果不会被复制进工程工作区。工作区只保存公开场勘 GPKG 的只读副本、候选方案、证据、评分、审核日志和草案版本。

## 生成 EJA02 验收工作区

在项目根目录运行以下命令。首次运行时，`--prepare-public-if-missing` 会先生成遮蔽 `IMB.BPE_CODE` 的公共场勘包，再从公共边界运行算法。

```powershell
project\.venv\Scripts\python.exe project\scripts\build_engineering_workspace.py `
  --project-id EJA02-MRJ02 `
  --survey-dir project\data\output\eja02_engineering_workspace_v1_20261012\survey_package `
  --full-dir "D:\挑战杯\2026年挑战杯\组委会提供资料\CAD GIS\摩洛哥地区工程 4个\模版\EJA02-MRJ02\Shape" `
  --scenario-policy project\config\survey_scenarios\eja02_reuse.yaml `
  --config-root project\config `
  --scoring-policy project\config\design\eja02_candidate_scoring_v1.yaml `
  --source-gpkg project\data\output\eja02_engineering_workspace_v1_20261012\survey_package\input\survey_input.gpkg `
  --output-dir project\data\output\eja02_engineering_workspace_v1_20261013\workspace `
  --generated-at 2026-10-13T15:00:00+08:00 `
  --prepare-public-if-missing
```

成功摘要应显示 47 个 IMB、804 户、至少两套方案、工作区编号、方案排序信息和源 GPKG 的 SHA-256。再次生成时请换一个新的输出目录；系统不会覆盖已有工作区。

### 2026 年 10 月 13 日本机验收结果

- 工作区：`FW-1F1D023FDE60D19309AB`
- 场景：`eja02_reuse_v1`
- 输入边界：`PUBLIC_SURVEY_ONLY`
- 需求：47 个 IMB、804 户
- 候选：`BALANCED_CAPACITY`、`CARRIER_AWARE`、`FEWER_AGGREGATORS`
- 源场勘与工作区事实快照 SHA-256：`9A8ACEFB20BDB3C0B3F4731242B040CDBFC0AA5C6E7584CAC9EF4BDE276FA754`
- 状态：三套方案均因根可达性和路由完整性证据不足而不具备工程资格，排名为空；系统保留方案及缺口供比较，没有补画不存在的路由。
- 分层审核：每套方案的实体盒体和物理光缆继续被硬约束阻断；93 条 `SERVES_PREMISE` 建筑—盒体逻辑分配关系可逐条人工接受并形成非施工草案。接受逻辑关系不代表批准盒体、路由或整套方案。

## 安装插件

1. 打开 QGIS 3.44.x。
2. 选择“插件 → 管理并安装插件 → 从 ZIP 安装”。
3. 选择 `FiberWeave-QGIS-1.1.0-preview.zip`。
4. 接受实验性插件提示并完成安装。
5. 在 `FiberWeave CAD2GIS` 菜单中打开“FiberWeave 智能设计工作台（预览）”。

旧的“候选审核”和“光纤拓扑”仍然保留，并明确标注为兼容入口。

## 打开并比较方案

1. 点击“打开工程工作区”，选择工作区根目录，不要选择其中某个 JSON 或 GPKG。
2. 确认顶部横幅同时显示“NOT_PUBLISHED”“非施工级”和“源场勘只读”。
3. 在“项目概览”查看项目、场景、工作区状态、源文件指纹和硬阻断数量。
4. 在“方案比较”查看各方案的排名、评分、不可用指标、警告和工程资格。
5. 使用顶部方案下拉框切换方案。场勘建筑层只加载一次，候选图层通过 `option_key` 过滤，不重复复制源数据。

没有正式单价、权属、禁入区或产品目录时，对应指标会显示不可用或待确认，不会自动补成事实。方案无排名不表示算法失败，而表示当前证据不足以作有效排序。

## 地图与对象联动

- 在“地图与对象”选择候选，地图会选中、缩放并闪烁对应要素。
- 在候选图层中选择要素，列表会回填其稳定 ID。
- 在“场勘建筑 IMB（只读）”层选择建筑，工作台会定位当前方案的候选服务盒体。
- “逻辑关系（非施工路由）”使用独立虚线样式。它只表达建筑与盒体的服务关系，不能当作可施工光缆路径。

坐标系未知或候选没有可靠几何时，仍可查看文字证据，但工作台不会猜测并叠加路线。

## 审核候选

1. 选择候选并查看“证据与审查”。证据分为源数据事实、规则推导、设计假设和来源不明或待确认。若要验证“接受—草案”闭环，请选择类型为 `SERVES_PREMISE` 的逻辑分配关系。
2. 点击“接受”“拒绝”或“待补资料”，填写审核人和理由。
3. 系统先显示影响预览；只有确认后才向追加式审核日志写入一条事件。
4. 实体盒体和物理光缆只要存在硬约束失败、不可验证或出错，“接受”按钮就会禁用；这不会阻止设计人员单独审核不宣称施工路由的逻辑分配关系。
5. “待补资料”还需填写缺失资料和责任角色。
6. 点击“撤销”会追加一条补偿事件，不删除原审核记录。

确认后的决定已经即时写入工作区，不需要另点“保存”。未确认的影响预览只存在于内存中；切换方案、切换对象、重载、关闭或卸载插件时，系统会先询问是否放弃。

## 创建和重开草案

1. 在当前方案中至少接受一个无候选级硬阻断的候选；当前 EJA02 样本应选择 `SERVES_PREMISE` 逻辑分配关系。
2. 点击“创建不可变草案”。草案只包含已接受且通过证据约束的候选。
3. 创建完成后点击“打开草案目录”。目录名由内容摘要生成，相同输入和审核状态不会被覆盖成不同内容。
4. 关闭工作台后重新打开同一工作区，确认已应用决定、撤销历史和工作区状态仍然一致。

草案仍为 `NOT_PUBLISHED`，不能直接作为施工交付。

## 验证源文件没有变化

在生成前后分别运行：

```powershell
Get-FileHash project\data\output\eja02_engineering_workspace_v1_20261012\survey_package\input\survey_input.gpkg -Algorithm SHA256
```

两次哈希必须一致。还应确认工作区中的 `facts/source_facts.gpkg` 是独立只读快照，关闭插件后只移除插件创建的临时图层，不移除用户自行加载的图层。

## 建议验收步骤

1. 确认需求摘要为 47 个 IMB、804 户。
2. 比较至少两套候选方案及其证据缺口。
3. 从一个 IMB 定位候选服务盒体。
4. 对一个 `SERVES_PREMISE` 逻辑分配关系执行“预览接受—确认应用”，同时确认实体盒体或物理光缆的硬阻断仍未被绕过。
5. 对另一个候选标记“待补资料”。
6. 撤销最后一个决定。
7. 关闭并重开工作区，核对状态恢复。
8. 创建不可变草案并打开目录。
9. 对比源场勘 GPKG 前后 SHA-256。

## 已知限制

- 当前首条纵向样本是 EJA02；HCA02 和 HCA03 将在下一轮接入同一工作台。
- 未提供可施工道路、权属、禁入区、审批限制和正式单价时，只能形成研究级候选与相对比较。
- 候选服务关系不等于施工路由；缺失路线几何时不会画猜测线。
- 当前草案不会生成正式光路、逐纤熔接、机架端口占用或施工工单。
- 摩洛哥逆向规则可用于研究测试；升级为正式工程规则仍需证据、审查和人工批准。

## 问题反馈模板

```text
工作区编号：
QGIS 版本：
操作步骤：
预期结果：
实际结果：
方案编号：
候选稳定 ID：
是否出现硬阻断或待确认项：
是否修改过工作区外部文件：
截图或日志位置：
```
