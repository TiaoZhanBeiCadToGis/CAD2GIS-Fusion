# 摩洛哥 AGA-ALB-TR2 final 细节优化临时交接

> 日期：2026-08-26
> 用途：开启下一轮对摩洛哥 final 图纸的逐层挑细节与优化工作
> 当前范围：仅摩洛哥 `AGA-ALB-TR2`；印尼继续延期
> 工作原则：先只读调查和提出方案，项目负责人批准后才能修改代码、规则或 final

## 1. 下一轮对话可以直接使用的开场说明

当前摩洛哥权威成果是 `project/data/output/final/Morocco` 下的
`AGA-ALB-TR2`。请先阅读本文件、`HANDOFF.md`、`ISSUES.md` 和仓库
`skills/cad2gis-semantic-enrichment/SKILL.md`，再检查 QGZ、正式 GPKG、
audit GPKG、源 CAD 和四套模板。下一轮目标不是重新推翻已经通过的主体
架构，而是在不破坏锁定样本、正式字段、网络拓扑和证据链的前提下，逐层
发现细节问题并优化。

任何问题先区分为：

1. QGIS 视觉表达问题；
2. 正式业务字段问题；
3. 对象识别或数量问题；
4. 网络拓扑和引用问题；
5. 地理配准或底图问题；
6. 缺少外部证据、当前不应自动修复的问题。

禁止只凭“地图看起来怪”直接移动对象，也禁止只凭模板项目的具体值回填
AGA。应先说明源 CAD、AGA 图例、四套 Golden、字段字典、锁定样本、拓扑
关系或人工裁决中的证据，再提出候选修复方案。

## 2. 当前权威成果与 Git 状态

### 2.1 正式入口

- QGIS 工程：`project/data/output/final/Morocco/Shape/AGA-ALB-TR2.qgz`
- 正式业务 GPKG：`project/data/output/final/Morocco/gpkg/AGA-ALB-TR2.gpkg`
- 独立审计 GPKG：`project/data/output/final/Morocco/audit/AGA-ALB-TR2-audit.gpkg`
- 正式预览：`project/data/output/final/Morocco/AGA-ALB-TR2_preview.png`
- 转换报告：`project/data/output/final/Morocco/AGA-ALB-TR2_report.html`
- 严格验证：`project/data/output/final/Morocco/validation/strict_delivery_validation.json`
- 锁定样本报告：`project/data/output/final/Morocco/validation/locked_sample_summary.md`

正式 GPKG 只保留赛方规定的字段。来源 HANDLE、原始编号、分类证据、规则
版本、原始/修复几何、置信度和复核状态等内部字段只放在 audit GPKG，不得
重新混入正式属性表。

### 2.2 当前提交

- `bcdcaa648ac3975b02837cbb44d0caef6f992ae2`：证据化 AGA 交付与回归门禁
- `4effaddaa449d5acbabb6d895815bdd5568d032d`：标准、分类和进度文档
- `4a55d7dd3cc0126d0ad45de21989055720e70172`：提升 `AGA-ALB-TR2` 为 final
- `c2046ad2b4a7409a577a222a9774d59a86897cba`：两份字段回填整合工作簿

上述提交已经推送至 `origin/develop/0-basic-environment`。开始下一轮前仍应
重新执行 `git status` 和 `git fetch --prune origin`，不要假设工作区一直不变。

### 2.3 成果指纹

- 正式 GPKG SHA-256：
  `7064C396EC2CE9C1B738DCE012B5936473962768C0B709099D1EEA5F4B537B55`
- audit GPKG SHA-256：
  `3570CC15FB1944ADDD53E31BD72AD8FE6EEFDB6C66732913C5A559195FCA79CA`
- QGZ SHA-256：
  `86318728817046AFD0617DDB537F5FFDEEA55172A45B80139F8401556B70FA3D`

这些哈希只对应 2026-08-25/26 的当前 final。下一轮产生隔离候选后不得覆盖
这些文件；只有复核通过并明确批准替换 final 时才更新权威哈希。

## 3. 当前八层结果与硬性门禁

| 图层 | 要素数 | 当前要点 |
|---|---:|---|
| SITE | 1 | `AGA-ALB-TR2`，Point；作为唯一网络根节点 |
| BOITE | 46 | 37 个 PBO、9 个 BPE；已恢复此前误隔离的 10 个对象 |
| PTECH | 0 | AGA 无真实 PTECH 证据，保留空层及完整分类图例 |
| IMB | 17 | Point；对应 17 个 `Imm` 建筑接入对象 |
| CABLE | 25 | 均有有效 CODE、ORIGINE、EXTREMITE 和网络角色 |
| INFRASTRUCTURE | 34 | 覆盖 25/25 正式 CABLE；不是机械一缆一 INF |
| ZPM | 1 | 当前 AGA/PM 服务区；边界业务结论已采用 |
| ZNRO | 0 | 无足够 NRO 边界证据，保留空层及分类图例 |

当前严格校验 `ready=true`，包括：

- 八层表完整且 EPSG:4326；
- 37 个 PBO 到 CABLE 的最大距离为 0；
- 25/25 CABLE 被一个或多个 INFRASTRUCTURE 段承载；
- SITE 为 Point 且与 7 条上游/下游线路连接；
- Rack 源 footprint 和 7 个源端口证据保存在 audit；
- IMB 与其服务末梢 BOITE 共点；
- CABLE 无自环、无零长度、非空引用均有效；
- 正式 GPKG 字段与赛方架构精确一致，内部字段为 0；
- QGZ 使用相对路径、正式字段名称和八层业务图层；
- PTECH、ZNRO 即使 0 要素，也保留可展开的分类体系。

锁定样本结果为 `28 PASS / 0 REGRESSION / 0 DATA_ERROR`。这表示当前算法输出
与已经确认的 28 个样本一致，不等于 124 个对象已全部由 GIS 人工逐项确认。

## 4. 已经完成、下一轮不应重复推翻的修复

### 4.1 BOITE 对象身份与拓扑分离

此前 `BJ-05`、`BJ-07` 和 `PB251/252、PB311/312、PB321/322、PB331/332`
因线中设备建图失败被错误隔离。当前已明确：有源编号、块属性、符号、容量或
线路接触证据的 BOITE，不得因为方向或引用暂时算不出而被删除。拓扑失败只能
使关系字段转复核，不能否定对象身份。

### 4.2 CODE、原始编号和分类码分离

- `ORIGINAL_ID` 保存 `BJ01`、`PB242`、`Imm 08` 等源编号；
- `CODE` 是统一入库主键；
- `STANDARD_CODE` 是八层分类码，只存在 audit。

当前主要格式：

- PBO：`PBO-AGA-ALB-TR2-242`
- BPE：`BPE-AGA-ALB-TR2-01`
- IMB：`AGA-ALB-TR2-BAT-0001`
- SITE/ZPM：`AGA-ALB-TR2`
- CABLE：`CTR/CDI/CDR-AGA-ALB-TR2-<稳定序号>`

正式 QGZ 中字段显示名保持 `CODE`，不得重新显示为 `Asset ID`。需要注意：
直接加载独立 Shape/QML 时仍可能看到兼容性别名或 DBF 截断字段；正式字段名
与完整属性以 GPKG/QGZ 为权威。

### 4.3 正式字段与内部证据分库

`CLASSIFICATION_EVIDENCE`、`FIELD_PROVENANCE`、`DIRECTION_EVIDENCE`、
`LABEL_SOURCE`、`SEMANTIC_STATUS` 等字段不能出现在正式业务属性表。需要调试
时打开 audit GPKG，不能为了方便排查而污染 final GPKG。

### 4.4 SITE 和 Rack

Rack/FAT 在当前 AGA 业务口径中输出为 SITE Point。正式线路允许汇聚到 SITE
点；源 CAD 中较大的 Rack footprint 和 7 个独立源端口保存在 audit，用于证明
没有丢失源拓扑证据。不要为了让地图看起来横平竖直而增加无源 BOITE，也不要
把正式 SITE 改回面。

### 4.5 IMB 与末梢 BOITE

IMB 的正式几何为 Point。建筑面只作为识别和复核证据：先确定 `Imm NN` 所属
建筑面，再选择该面内唯一的末梢服务 BOITE，最后让 IMB Point 与该 BOITE
共点。禁止继续使用 `Imm NN` 文字插入点作为 IMB 几何。

已确认特例：`Imm08 → PB241`。共享墙、多建筑候选或没有唯一末梢 BOITE 的
情况不得只按最近距离自动决定。

### 4.6 INFRASTRUCTURE 承载关系

AGA 已确认存在 INF 包裹/承载 CABLE 的图纸级关系，但该关系只证明“存在承载
设施”，不自动证明 `SOUTERRAIN`。没有 GC、Facade、Aerial 或其他明确敷设
证据时，TYPE/MODE_POSE 保持空值。禁止使用非标准值 `UNDERGROUND`。

INF 应按连续设施段、交汇点和敷设方式变化分段，因此当前 INF 34 多于 CABLE
25 是允许的，不能为了数量相等机械合并或删除。

### 4.7 空图层分类

PTECH 和 ZNRO 当前要素数为 0，但 QGIS 中必须保留标准分类目录，为后续图纸
和智能设计提供统一表达。不得为了让分类图例“有数据”而编造要素。

## 5. 当前仍未完全解决或明确暂缓的事项

### 5.1 IMB/BOITE 与卫星底图的绝对配准精度

当前建筑编号顺序、图纸轮廓方向和卫星底图总体相似，源 CAD 含
`EPSG:26192 (Merchich / Sud Maroc)` 及本地网格变换证据，输出已转 EPSG:4326。
但尚无独立控制点、权威地籍建筑面或现场测量残差，不能宣称测绘级绝对精度。

下一轮可以优化标签、符号大小和辅助诊断表达，但未经单独方案批准，不移动
IMB/BOITE 或重新拟合整张图纸。

### 5.2 ZPM 原始 HANDLE 追溯链

当前 ZPM 业务边界已采用，预期原始边界 HANDLE 为
`10071200/10071201/100711FF/100711FE`。现有派生过程记录还未完整复现
“原始 HANDLE → 派生子段 → ZPM 面”的链路。此项可以补追溯证据，但在追溯
完成前不移动或重建当前 ZPM。

### 5.3 Shapefile 限制

DBF 字段名最多 10 个字符，Shape 只用于八层兼容交付和样式表达。字段完整性、
正式字段名称和属性检查均以 GPKG 为准。下一轮若看到 `REF_PRODUI` 等截断名，
先判断是否仅为 Shapefile 格式限制，不要误认为代码擅自改名。

### 5.4 QGIS/PyQGIS 环境

本机原生 QGIS 3.44.13 已能真实重载 QGZ并生成预览。普通虚拟环境直接导入
QGIS/PyQt 仍可能出现 DLL 搜索路径问题；自动化应使用 QGIS 自带启动环境或
OSGeo shell。不能因为批处理 PyQGIS 失败就声称 QGZ 本身失效。

### 5.5 印尼范围

印尼拓扑未解决前不做属性字段填写，也不借摩洛哥细节优化修改印尼规则或
final。任何看似通用的规则都应先证明不依赖 AGA 图纸的局部颜色、坐标或图例。

## 6. 下一轮逐层细节检查清单

### 6.1 SITE

- 核对 SITE Point 是否真正落在 7 条连接线的共同端点；
- 核对正式点表达、audit footprint 和源 7 端口是否一致；
- 检查 SITE 标签是否遮挡线路或 BOITE；
- 检查多线汇聚在不同缩放级别是否仍可辨认；
- 不自动增加过渡 BOITE，不把 SITE 改为正式面。

### 6.2 BOITE

- 逐个核对 46 个对象的源编号、TYPE、CODE、容量和所属分支；
- 检查 PBO/BPE 类型是否与 CODE 前缀一致；
- 检查线中 BPE/PBO 是否被正确保留且没有跨分支吸附；
- 检查末梢 PBO 与 IMB 的共点关系；
- 检查 BOITE 多维分类的类别名称、颜色、符号和空类别；
- 重点关注标签重叠、同一点 BOITE/IMB 的符号遮挡和高密度区域表达。

### 6.3 IMB

- 将 17 个 IMB 与源 `Imm01`–`Imm17` 建筑面逐个对照；
- 验证每个 IMB 对应唯一建筑面和唯一末梢服务 BOITE；
- 重点检查共享墙、相邻建筑和一个面内多个 PBO 的歧义；
- 核对 `BPE_CODE` 是否引用真实 BOITE.CODE；
- 不以卫星屋顶中心或文字位置替代服务接入点。

### 6.4 CABLE

- 逐条核对 25 条 CABLE 的 CODE、CAPACITE、TYPE_CABLE、ORIGINE、EXTREMITE；
- 网络方向必须从唯一 SITE 根节点指向下游；
- 高容量可作为 Transport 的支持信号，但不能只靠容量决定角色；
- 角色优先使用端点层级、CAD/原理图标注和网络位置，容量用于一致性校验；
- 检查 QGIS 首层按角色、次层按精确容量的图例是否直观；
- 检查线颜色、图例样例和地图实际渲染是否一致；
- 不因 BOITE 位于线中就机械切断源 CABLE，除非有明确业务分段证据。

### 6.5 INFRASTRUCTURE

- 验证 25/25 CABLE 仍被 INF 连续覆盖；
- 检查 34 个 INF 分段是否由设施连续性、交汇或敷设方式变化决定；
- 区分 `SOUTERRAIN/AERIEN/FACADE/IMMEUBLE/通用承载/未知`；
- 未证明敷设方式的对象应留空并使用“待确认承载”表达；
- 检查 INF 与 CABLE 的绘制层级、线宽、透明度和颜色差异；
- 不把“包裹”直接转换为地下，不为减少空值伪造 TYPE。

### 6.6 ZPM

- 检查面填充透明度是否足以看清底图和网络；
- 保持 `AGA-ALB-TR2` 与 SITE/REF_PM 的引用一致；
- 补充四个预期 HANDLE 的完整追溯链；
- 未经批准不调整边界几何。

### 6.7 PTECH 与 ZNRO

- 确认图层即使为 0 仍有完整分类图例；
- PTECH 分类至少覆盖杆、井、Facade anchor、建筑支撑、其他、未知；
- ZNRO 分类至少覆盖正式服务区、候选边界和未解决边界；
- 不为了演示分类而生成虚假对象或边界。

## 7. QGIS 表达专项检查

1. 用正式 `AGA-ALB-TR2.qgz` 打开，不从文件对话框把 QGZ 当普通数据层加载；
2. 确认八层零失效、路径为相对路径、工程 CRS 为 EPSG:4326；
3. 比较 OSM、卫星底图和无底图三种显示，不把在线瓦片延迟当成本地图层错误；
4. 检查 `CODE`、`ORIGINE`、`EXTREMITE`、`TYPE_CABLE`、`CAPACITE` 的正式显示名；
5. 检查 Shape 独立 QML 是否仍含 `Asset ID/From Asset/To Asset` 等兼容别名；
6. 检查 CABLE 图例的角色→精确容量两级结构是否与实际地图颜色一致；
7. 检查 INF 图例是否能被非开发人员理解，避免“内部环境”等工程术语失去业务含义；
8. 检查 ZPM 面是否过淡或遮挡网络；
9. 检查 SITE、BPE、PBO、IMB 标签优先级、遮挡、缩放阈值和碰撞策略；
10. 检查 0 要素的 PTECH/ZNRO 分类是否可以展开并显示标准类别。

样式调整不得改变几何、CODE、拓扑引用或正式字段值。需要改变数据的现象必须
单独列为数据修复方案，不能借调整 QML 顺带修改业务对象。

## 8. 字段检查专项

### 8.1 可继续优化的字段

- 源对象明确编号对应的 `ORIGINAL_ID`；
- 由正式主键规则生成的 `CODE`；
- 有端点和网络证据的 `ORIGINE/EXTREMITE`；
- 有唯一项目根节点的 `REF_PM/REF_SRO`；
- 有明确服务 BOITE 的 `IMB.BPE_CODE`；
- 有明确上游关系的 `BOITE.CABLE_AMONT`；
- 有 CAD 图层、块、文字、图例或材料表证据的容量、类型和敷设方式。

### 8.2 应保持合理空值的字段

- 厂家、产品型号、产权、管理单位、状态；
- 无权威地址库支持的详细地址字段；
- 无真实 NRO 台账的 `REF_NRO`；
- 无真实 PTECH 的 `CODE_PTC`；
- 无明确敷设方式证据的 TYPE/MODE_POSE；
- 无边界证据的 ZNRO；
- 无官方回答或业务台账支持的其他行政、施工和运营字段。

减少空值不是独立目标。只有“现有证据尚未利用”的空值才应修复；合理空值和
等待外部资料字段必须在质量报告中单独统计。

## 9. 下一轮推荐执行顺序

### 阶段 A：只读全面检查

1. 保存当前 Git 状态、final 哈希和严格校验结果；
2. 在 QGIS 并排打开 AGA final、源 CAD 截图和四套模板；
3. 按八层逐对象或逐分支记录问题，不立即改代码；
4. 每个问题写明对象 CODE/HANDLE、截图位置、现象、证据和严重级别；
5. 区分样式问题、正式数据问题、audit 证据问题和外部资料问题。

### 阶段 B：形成修复方案

每类问题至少说明：

- 根因位于识别、后处理、字段回填、拓扑、输出还是 QGIS 样式；
- 修改哪些文件和规则；
- 是否只对 AGA 生效，还是有足够多样本支持通用化；
- 对对象数量、CODE 稳定性、锁定样本和其他图纸的影响；
- 最小复现、回归测试和人工复核方法；
- 哪些项仍需项目负责人或 GIS 组裁决。

项目负责人批准方案前，不修改代码或 final。

### 阶段 C：隔离候选实现

- 新运行结果写入 `data/output/regression/` 下的隔离候选目录；
- 不覆盖 `data/output/final/Morocco`；
- 保持正式 GPKG、audit GPKG、Shape、QGZ、报告和验证文件成套生成；
- 对比旧 final 的对象数量、CODE、字段、几何、引用和样式；
- 任何对象减少或 CODE 变化都必须逐项解释。

### 阶段 D：验收后再决定是否替换 final

自动门禁、锁定样本和 QGIS 重载均通过后，仍需项目负责人/GIS 组做视觉与
业务复核。只有明确批准后才能提升候选为新的 final，并更新 HANDOFF、
CHANGELOG、ISSUES、成果哈希和 Git 提交记录。

## 10. 最小验证命令

以下命令均从仓库根目录执行。pytest 应显式使用仓库内已忽略的 basetemp，避免
Windows 系统临时目录权限问题和测试污染。

### 10.1 全量测试

```powershell
cd project
.venv\Scripts\python.exe -m pytest tests -q --basetemp .tmp\pytest-morocco-detail
```

当前基线：`583 passed, 75 warnings`。测试前后应核对
`config/active_learning_feedback.jsonl` 的 SHA-256 完全一致。

### 10.2 当前成品验证

```powershell
cd project
.venv\Scripts\python.exe scripts/validate_current_deliveries.py
```

预期：摩洛哥 `strict_delivery.ready=true`，八层数量与本文件第 3 节一致。

### 10.3 摩洛哥严格验证

```powershell
cd project
.venv\Scripts\python.exe -m scripts.validate_morocco_delivery `
  data/output/final/Morocco/gpkg/AGA-ALB-TR2.gpkg `
  --audit-gpkg data/output/final/Morocco/audit/AGA-ALB-TR2-audit.gpkg `
  --qgz data/output/final/Morocco/Shape/AGA-ALB-TR2.qgz
```

预期：返回码 0，`ready=true`，全部 checks 为 true。

### 10.4 原生 QGIS 重载

```powershell
& 'D:\Tools\QGIS 3.44.13\bin\qgis-ltr-bin.exe' `
  --nologo `
  --snapshot 'project\data\output\regression\morocco_detail_preview.png' `
  --width 1600 --height 1000 `
  'project\data\output\final\Morocco\Shape\AGA-ALB-TR2.qgz'
```

自动截图只能证明工程可加载，不能代替人工检查标签、颜色、分支和建筑对应关系。

## 11. 停止条件

出现以下任一情况，应停止实施并向项目负责人说明，不自行扩大任务：

- 新判断与四套模板、赛方字段字典或已确认业务裁决冲突；
- 需要编造 CRS、控制点、ZPM/ZNRO 边界、容量、角色或业务编号；
- 一个问题同时要求改变对象身份、拓扑和正式字段，但证据不能唯一支持；
- 修改会减少 BOITE 46、CABLE 25、IMB 17 等当前对象，且无法逐对象解释；
- 锁定样本出现任何 REGRESSION 或 DATA_ERROR；
- QGZ 出现失效图层、绝对路径或字段架构漂移；
- 需要修改印尼、引入新依赖、安装软件或改变赛方 DDL；
- 无法在合理时间内判断问题属于视觉、数据还是配准误差。

## 12. 建议下一轮优先检查顺序

1. **QGIS 字段名和独立 Shape QML 别名**：确认正式 QGZ 没有 `Asset ID`，再判断
   是否需要同步清理独立 Shape QML 的兼容别名；
2. **高密度区标签与符号遮挡**：尤其是 IMB/末梢 PBO 共点、BPE 附近和 SITE
   七线汇聚处；
3. **17 个 IMB 逐建筑面复核**：重点检查共享墙、唯一末梢 BOITE 和
   `Imm08 → PB241`；
4. **25 条 CABLE 的角色/容量/颜色对账**：模板图例、属性表和地图实际显示
   三方一致；
5. **34 条 INF 的分段与类型表达**：确认多于 CABLE 的原因均可解释，并改善
   图例可读性；
6. **ZPM HANDLE 追溯**：补证据链但不改边界；
7. **合理空值清单**：确认还有哪些字段属于“证据存在但尚未利用”，哪些必须
   等待运营商或赛方资料。

建议先完成第 1–2 项的只读审计并给出截图化问题清单，再决定第一批细节修改。
这样风险最小，也最容易区分“图纸其实正确但表达不清”和“底层业务数据确实
错误”。

## 13. 相关参考文件

- `project/docs/progress/HANDOFF.md`
- `project/docs/progress/ISSUES.md`
- `project/docs/progress/CHANGELOG.md`
- `project/docs/references/code_naming_golden_analysis.md`
- `project/docs/references/烽火八大图层字段字典.xlsx`
- `project/docs/gis/morocco/source/qgis属性表字段获取与编写顺序表（完整版，以EJA02为例）_20260821.xlsx`
- `project/docs/standards/摩洛哥八图层统一入库暂行标准_20260822.md`
- `project/docs/standards/BOITE多维分类与QGIS表达标准草案_20260823.md`
- `project/docs/standards/八图层多维分类与智能设计字段标准草案_20260823.md`
- `project/config/templates/AGA项目字段回填_待确认_20260819.xlsx`
- `project/data/output/inspection/morocco/field_fill/AGA项目字段回填_GIS规则整合_20260822.xlsx`
- `project/data/output/inspection/morocco/field_fill/AGA项目字段回填_统一标准整合_20260822.xlsx`
- `project/data/ground_truth/morocco/v1/manifest.json`
- `project/data/ground_truth/morocco/v1/objects.jsonl`

本文件是会话临时交接入口，不替代正式业务标准、赛方 DDL 或 GIS 组签字结果。
