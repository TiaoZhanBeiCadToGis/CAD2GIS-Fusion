# 使用指南

> 本指南描述当前发行和研究入口的实际能力。完整整网规划、逐纤自动生成、正式成本和施工闭环尚未作为正式交付能力；当前验证范围见[发布说明](RELEASE.md)。

## 网站：新电脑首次使用

1. 使用 Windows 10/11 x64，确保首次启动能够联网。无需预先安装 Python 或 Node.js。
2. 下载并完整解压 `releases/FiberWeave-Web.zip` 到有写入权限的普通目录。路径可以含空格或中文，不放在系统保护目录。
3. 双击 `Start-FiberWeave.cmd`。首次按需下载、校验官方 Python 3.13 运行时，联网安装依赖并创建本地 `.venv`，请等待浏览器打开。安装耗时取决于网络，不要提前关闭窗口。后续仍双击同一文件。
4. 打开后检查运行环境状态。上传 DXF 可以不装 DWG 转换器；使用 DWG 时先安装 ODA File Converter；生成完整 QGIS 工程需安装 QGIS 3.44 LTR。
5. 上传图纸，检查来源与 CRS。未知 CRS 保持未声明，不凭地图外观猜坐标系。启动转换后等待任务完成，下载完整成果包。

相似新图可自动复用有源证据支持的图纸族规则；旧项目代码、具体根绑定和人工裁决只随已审核原图的 SHA256 加载。新图中的明确结构化项目声明可重新提取，冲突声明不自动采用。改名不影响授权，内容变化会失去旧事实授权；手动选择样例配置也不能绕过。核对成果清单中的 `converter.profile_resolution`，详见 [Profile 规则](PROFILE_RULES.md)。

完整源码仓库内附网站发行 ZIP，根目录启动器会按需恢复其中的已构建网页，也无需 Node.js。只有修改前端源码、缺失发行 ZIP 或显式使用 `-Rebuild` 时，才需要 Node.js 22.12+ 和 pnpm 10。

View 展示当前发布的摩洛哥 1 张、印尼 4 张交付，进入页面、切回窗口或点击 Refresh 会更新列表。源码运行时读取 `project/data/cad_input/current.json`，预览、原图审阅、QGIS 打开和下载绑定同一成果。构建发行包时自动刷新 View 快照；安装包只保存一份完整成果 ZIP，打开 QGIS 或审阅时按需解压。每份 ZIP 内的 `audit/source_evidence/original.dwg` 是绑定的原图，可用于重新转换。

## 光纤拓扑复核：从资料到问题闭环

八图层 GIS 只能说明光缆“在哪里、从哪里到哪里”，重合线也不能说明哪条光缆在此结束、哪条只是经过。逐纤设计还需要把束管、纤芯、熔接、端接、光路和来源证据放到同一个查询模型中。因此拓扑工作台不是额外效果图，而是 GIS 设计人员在使用容量前的证据复核步骤。

建议严格按以下顺序工作：

1. 在首页的“竣工资料拓扑项目”填写工程编号，并按角色分别提交：GIS 八层成果（空间对象与几何）、`Routes Optiques`（业务纤芯状态与路由）、`Plans de Boite`（熔接/通过关系）、`Plan de Baie`（机架盘位与端接）、`Synoptique`（主干设备关系）。文件不能互相替代。
2. 点击“登记并预检资料”。状态只有到“资料已登记”才可构建；格式、文件大小或压缩包安全检查失败时先修正资料。
3. 点击“构建拓扑”。只有状态为 `READY` 才进入工作台；构建失败会保留来源资料并显示原因，不会生成看似完整的假拓扑。
4. 在网站先切换 PM，再搜索光缆或设备。沿 PM→BPE→PBO 层级核对主干与分支；对重合走廊查看 segment 成员，区分“共同经过”与“在此终止”。
5. 对目标光缆同时查看“业务容量账”和“连接状态账”。例如业务上的“未知”不等于“明确可用”，熔接数量也不等于在网业务占用量。只有逐芯证据确认的 `AVAILABLE_CONFIRMED` 才可进入智能设计。
6. 点击 Tube/Fibre 查看完整光路，并在“证据”页签回到工作簿、工作表、单元格或 GIS 字段。缺失证据保留为未知，不用容量减法猜测。
7. 在“问题”页签先筛选“阻断设计”，补齐来源资料或交由人工裁决。`NB_SPLICES` 的 GIS 值与逐行熔接关系计算值不一致时，只生成质量问题，不自动覆盖正式字段。
8. 需要空间定位时，在 QGIS 正常菜单打开“光纤拓扑工作台”，加载同一任务的 `topology/` 目录。地图选择与列表选择双向联动；重合展开只创建临时预览层，关闭工作台后清理，不修改正式 CABLE 几何。

网站适合全网层级、容量、问题和证据复核；QGIS 适合把同一对象落回真实地图。两端读取同一拓扑包和同一共享查询逻辑，不分别推断业务规则。

## QGIS 插件

1. 安装并打开 QGIS 3.44 LTR。
2. 进入“插件 → 管理并安装插件 → 从 ZIP 安装”，选择 `FiberWeave-QGIS.zip`。
3. 升级插件后重启 QGIS，打开 FiberWeave，先运行内置 DXF 样例。
4. 导入自己的 DWG/DXF，选择输出目录并转换。DWG 需要本机转换器。
5. 用插件打开成果 QGZ，按报告核对属性、连通性和来源。已有网站设计候选可用候选审核入口加载；当前缺口分析和局部候选工作流在网站完成，整网规划仍处于后续路线。
6. 若成果含 `topology/`，从 FiberWeave 菜单直接打开光纤拓扑工作台；不要通过隐藏调试入口加载。选择地图 CABLE 可定位树和纤芯，选择树中对象可缩放并闪烁地图要素。

## 智能审查与试验性辅助设计

转换完成后进入成果页。先执行智能审查，定位问题并填写人工判定；规则无法核实的问题保持 UNVERIFIABLE，不自动改为通过。

当前辅助设计适用于已经被系统识别的有限缺口和局部候选，不等于从一组IMB自动完成PM/ZPM划分、设备选址、全网路由、逐纤和BOM。在工作区中先分析缺口，再选择确需处理的对象，检查工程证据与约束后生成候选。模型规划需要已安装并启动的 Ollama 模型（默认 `qwen3:4b`）；首次下载模型可在仓库根目录执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File project/scripts/start-local-model.ps1 -Model qwen3:4b -Download
```

模型下载体积较大，耗时取决于网络与硬件。基础转换不要求下载模型。

检查方案说明、引用和硬约束。阻断项应补充真实资料，不降低约束强行通过。人工批准所需候选后创建新设计版本，再执行复审。原始转换成果保持独立。模型成功响应、生成候选、人工批准和发布版本是不同状态。

如果任务要求整网设计，应先准备可路由工程底图、需求、现网、容量、规则和禁入约束，并使用后续路线中的设计模块；当前界面不会把缺少依据的自动连线包装成可施工方案。

### 摩洛哥统一辅助设计入口

开发接口 `run_unified_assisted_design` 已把三套摩洛哥研究工作流收敛为同一种请求和摘要格式，设计人员可以用一致方式查看阶段是否完成、为什么阻断、生成多少候选以及使用了哪些业务摘要。统一入口只负责协议和安全边界，不抹平各项目的真实差异：

| 项目 | `BASE` | `DETAILED` | 当前主要用途 |
|---|---|---|---|
| EJA02-MRJ02 | 支持 | 不支持 | 完整十阶段树形设计研究与三方案比较 |
| HCA02 | 支持 | 不支持 | 45栋未分配建筑的混合增量规划 |
| HCA03 | 支持 | 支持 | 基础接入方案；详细模式增加承载、全局方案、容量与逐纤草案 |

最小调用方式如下。`scenario`必须是经过项目场景策略生成、已显式遮蔽`IMB.BPE_CODE`的公开输入；`config_root`指向项目配置目录；时间必须带时区。

```python
from cad2gis.design import UnifiedDesignRequest, run_unified_assisted_design

result = run_unified_assisted_design(
    UnifiedDesignRequest(
        project_id="HCA03",
        scenario=scenario,
        config_root=config_root,
        generated_at=generated_at,
        detail_level="DETAILED",
    )
)
summary = result.to_record()
```

`COMPLETE`表示该阶段至少有一个未阻断的确定性运行，`BLOCKED`表示已经到达但全部被证据门阻断，`NOT_REACHED`表示项目支持但本次未运行，`UNSUPPORTED`表示该适配器没有此能力。摘要不会序列化原生图层、隐藏真值句柄或真实分配编码；发现不同输入摘要混入同一运行时直接拒绝。三套项目的输出当前都固定为`construction_grade=false`，不能据此生成施工指令、正式BOM或未经人工批准的编码修复。

### 赛题一隐藏真值评测

候选完整设计冻结并写成八层GeoPackage后，可使用`survey_scenario.py evaluate`与隔离的赛题一完整设计比较。评测先判八层、需求、引用、容量和根可达等硬约束，再报告编码、历史服务分配、端点、空间距离、服务区重合和总容量差异等软指标。软指标低不等于工程错误，尤其替代编码、替代合法走廊和不同服务区边界不应被历史图纸一票否决。

报告中`metric_details`说明每个指标属于`HARD_GATE`、`SOFT_TRUTH`还是`DIAGNOSTIC`，并记录计算依据。`unavailable_metrics`表示缺少几何、CRS或字段而无法计算，不能解释为0分或满分。评测器只输出汇总值和原因码；不得把报告用于反推、复制或自动修复候选设计。

### 候选冻结与建筑—盒体关系

统一辅助设计完成后，先由设计人员选定一个未阻断方案，再调用`freeze_unified_option(result, option_key)`生成不可变候选冻结包。冻结包使用独立的`assignments`列表表达服务关系：一栋高需求建筑可以由多个PBO分担，一个PBO也可以服务多栋低需求别墅，不再把单值`IMB.BPE_CODE`当作完整服务模型。

冻结时会再次检查公开输入摘要、方案唯一性、关系端点、重复关系和逐建筑需求守恒。EJA02冻结全量需求；HCA02/HCA03只冻结规划增量需求，已建对象仍保持原状。存在阶段阻断、需求少配/多配或输入摘要不一致时直接拒绝。冻结包是后续隐藏真值评测和GIS候选适配的安全边界，不代表人工批准、正式编码或施工发布。

### 候选工程证据、评价与多方案排名

统一候选选择后，推荐按以下顺序运行。每一步都生成新的不可变工件，后一步不能回写前一步：

```python
from cad2gis.design import (
    CandidateScoringPolicy,
    MetricNormalizationRule,
    evaluate_candidate_engineering,
    freeze_candidate_engineering_snapshot,
    freeze_unified_option,
    rank_candidate_scorecards,
    run_unified_assisted_design,
)

result = run_unified_assisted_design(request)
package = freeze_unified_option(result, option_key)
snapshot = freeze_candidate_engineering_snapshot(result, package)
scorecard = evaluate_candidate_engineering(package, snapshot)
```

前三行评价不需要也不允许传入完整设计。`package`保存服务分配，`snapshot`保存容量、路由、约束和可选逐纤汇总，`scorecard`保存硬门槛与质量指标。三者都绑定公开输入和上游工件摘要，混用其他场景、方案或版本会被拒绝。

状态含义如下：

- `PASS`：现有证据足以证明该规则通过；
- `FAIL`：现有证据已经证明违反规则；
- `ERROR`：候选内部出现结构性错误；
- `UNVERIFIABLE`：资料不足，既不能写成0，也不能按通过处理；
- `NOT_APPLICABLE`：规则对该候选不适用，并从相应分母中明确排除。

没有策略时，`total_score`和`rank`必定为空。需要比较同一场景内的候选时，必须显式提供版本化策略。例如：

```python
policy = CandidateScoringPolicy.create(
    policy_id="MOROCCO-RESEARCH-COMPARE-1",
    project_id="HCA03",
    detail_level="DETAILED",
    assignment_scope="INCREMENTAL_TARGET",
    metric_weights=(("DEMAND_COVERAGE_RATIO", 2.0),),
    required_metric_codes=("DEMAND_COVERAGE_RATIO",),
    normalization_rules=(
        MetricNormalizationRule.create(
            "DEMAND_COVERAGE_RATIO",
            "HIGHER_IS_BETTER",
            0.0,
            1.0,
            ("POLICY@1",),
        ),
    ),
    authority="RESEARCH_TEST_POLICY",
    rule_refs=("POLICY@1",),
)
scored = evaluate_candidate_engineering(package, snapshot, policy)
ranked = rank_candidate_scorecards((scored, other_scored))
```

只有项目、场景、公开输入版本、分配范围、详细级别、策略及必需指标集合完全相同的记分卡可以一起排名。正权重指标缺失时系统保留空总分，不会改变分母。当前EJA02、HCA02、HCA03基础和HCA03详细结果仍存在承载、产品、分光、端口、上游占纤、审批或成本资料缺口，不能标记为批准就绪或施工级。完整设计只能在工程评价完成后进入独立汇总评测，不能参与候选生成或改变工程门槛。

### EJA02研究型分阶段设计

开发接口已能对EJA02三类内存场景执行十阶段研究流程：输入审计、需求标准化、服务域、PBO、BPE聚合、逻辑树、楼内接入点、承载路由、容量需求和全面审查。设计人员可以比较均衡、少聚合器和承载感知三种候选，锁定或拒绝对象，并在单栋需求变化后只重算相关分支。

使用时必须识别两个停止信号：最小场景没有公开承载时返回`ROUTABLE_CARRIER_MISSING`，不会生成假线路；复用场景即使形成路线，也因权属、禁入区、穿越、审批和正式产品资料不全保持`construction_grade=false`。容量阶段的804户需求可以守恒到每条逻辑边，但没有正式芯数规则时只报告`CAPACITY_RULE_MISSING`，不会自动选择产品。

该入口当前是测试和工程师复核用API，尚未接入正式网站/QGIS交付流程，也不会写出GPKG、Shapefile、QGZ或逐纤工作簿。完整设计只在候选冻结后用于隔离评测，不参与方案生成。

### 研究规则使用说明

普通运行保持`FORMAL`。只有逆向研究、算法评测或合成场景才显式选择`RESEARCH`或`SCENARIO`。报告中的`nonformal_rule_refs`表示实际使用的研究/测试规则；只要该列表非空，结果就不是正式工程批准或施工级成果。

德国规范可以为普适原理提供证据，但德国运营商产品、分光、预留、价格、施工和审批参数不会自动用于摩洛哥。PushPK照片字段、地址相似关系和八层映射先显示为候选；只有唯一、存在且受支持的显式清单链接可自动标为已接受关系。

## 故障处理

- Python 自动下载失败：检查到 python.org 的网络连接后重试。也可手动安装 Python 3.12/3.13 x64；不要把 QGIS 主程序当作 Python。
- 首次依赖下载失败：检查网络；日志在 `project/data/temp/web-runtime/`。修复网络后重试。
- 8000 端口被占用：关闭原有 FiberWeave 服务再启动；启动器会拒绝误用另一个目录的服务。
- 缺少 ODA / QGIS：安装对应软件后重新运行环境检查。自定义安装可配置 `ODA_CONVERTER`、`QGIS_PYTHON_BAT`。
- 只有空白网页：确认完整解压了网站发行 ZIP；源码运行需要完成前端构建。
- 模型不可用：检查 Ollama 服务与模型名称；仍可使用普通转换和规则审查。
- Windows 后台转换速度：网站和插件 worker 启动时会请求本进程的交互计算性能，避免隐藏窗口触发节能调度。保持系统电源方案、CPU 亲和性和进程优先级不变；系统不支持时仍可正常运行。
- 成果文件被占用：关闭 QGIS 中的旧工程，换新的输出目录或重新启动。
- 拓扑入口显示但无法查询：确认任务目录包含完整 `topology/manifest.json` 及数据表，并确认五类来源文件已经构建到 `READY`；不要把普通八图层转换任务误当作逐纤拓扑任务。
- 容量显示“未知”：这表示来源证据没有逐芯确认，不是程序漏算。先查看证据与问题页签，再决定补资料；不要手工把未知改为可用。
- 底图没有显示：在线底图需要网络；这不影响本地业务图层。未知 CRS 的图纸不会被强行放到地球坐标。

网站启动器用于本机浏览器访问。向其他电脑交付时复制发行 ZIP；如需公网或局域网多人服务，应另行配置部署、身份验证与资源限制。

自动下载的 Python 位于 `%LOCALAPPDATA%\FiberWeave\Python313`，依赖位于解压目录的 `.venv`。启动器不修改系统 PATH 或注册表。后续启动无需重新安装；在线底图、远程模型与依赖修复仍可能需要联网。
