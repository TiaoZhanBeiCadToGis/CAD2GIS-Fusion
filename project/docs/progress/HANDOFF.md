# 当前开发交接

> 状态日期：2026-09-06。本文替代旧 v4/v6、173/173、253/253、277/959 要素和旧 tests 口径。

## 智能设计分支补充（2026-09-05—09-06）

本轮仅向四条 `codex/feat-design-*` 任务分支集成，不推送 `develop/0-basic-environment`。下文转换底座 Git 状态保留为 DEV-A 原交接记录，不代表当前智能设计工作树分支。

本组已接收 DEV-A `9464bf6`，保留其拓扑与动态标签演进，新增本地候选审核、独立版本化候选包及人工/辅助配对指标。原 AGA v31 字段规则单独冻结，活动设计输入仍为 124 要素、ZNRO=0、PROVISIONAL；当前 Morocco 125 要素转换包不能静默替换它。QGIS 接入和本轮最终门禁见 [第四次集成复核](./智能设计阶段一TL第四次集成复核_20260904.md)，用户可见说明见 [本周成果](./本周用户可见成果概述_20260904.md)。

本次续行增加只读候选验收命令及可搬移的离线合成审核演示。内部一致 `ok=true` 不等于所有候选可接受，更不是 GIS 签字；严格检查使用 `--require-acceptable`。演示提供 A/B 两方案和相对空间样本，来源为手写 `SYNTHETIC_TEST`，始终 `NOT_PUBLISHED`。独立评审、最终门禁与本地产物位置见 [第五次集成复核](./智能设计阶段一TL第五次集成复核_20260905.md)，接收方按 [离线演示操作手册](../competition/智能设计演示操作手册.md) 构建、搬移、自检和启动 QGIS。它们仅完成 Task16/18 的组内技术子集，不表示真实全链路已完成。

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_design_delivery.py '<候选包目录>'
# 父目录须已存在，输出目录必须全新且不能位于 final。
python -B project/scripts/build_design_demo.py --output '<新演示目录>'
```

真实候选链/约束重校验、GIS 输入及事实签署、真实配对基线和 CAP 阶段验收仍待外组交接；审核技术能力不等于正式发布。现有 Morocco 转换报告仍有 1 条规则 5.30 ERROR，与最终包 SITE 七条出线检查存在口径/时点差异，需 DEV-A/TL/GIS 核对，不能宣称全部报告零问题。

## 已完成

- 核心系统保持通用模块 + 语义 profile 架构，没有为两张图纸复制专用流水线。
- 项目参与方由系统从 DWG 标题栏、纸空间块及 OLE/Logo 可搜索回退文字自动抽取，不依赖用户口头指定。角色采用项目级默认＋对象级覆盖：运营方低等级填写适用资产 `PROPRIETAIRE/GESTIONNAIRE`，对象自有运营方证据优先；FiberHome 等工程/供应单位写入 `COMMENT` 标记，并在 `FIELD_EVIDENCE_JSON` 的独立 `PROJECT_ENGINEERING_SUPPLIER` 项中保留来源与置信度，不覆盖原 COMMENT 证据。
- 2026-09-03 两套正式包均已按 DWG 自动参与方规则重建。Morocco 仍为 125 要素，自动得到 `INWI + FiberHome`，106 个适用资产填产权/管理方、125 个要素保留供应方证据；Indonesia 仍为 980 要素，自动得到 `PT Eka Mas Republik (MyRepublic) + PT FiberHome Technologies Indonesia`，296 个适用资产填产权/管理方、980 个要素保留供应方证据。两套严格字段门禁均为 0 invalid。Indonesia 发布前旧包已归档到 `20260903_before_project_participants_publish_976ba02_Indonesia/`；983 要素诊断包被明确拒绝，修复后 3 条图例样线均未进入正式业务层。
- 团队版摩洛哥思路已抽象为通用的 building/service resolver、图纸语义、树形拓扑、rooted delivery 和 QGIS 样式目录。
- FDT/Rack 全局映射为 SITE；Morocco 1 个 SITE 接 7 条光学 CABLE，并保留 7 个来源端点身份及 7 个源坐标；Indonesia 组装后的 2 个 SITE 各直接接 4 条正式 CABLE，各保留 3 个来源端点身份（HANDLE＋START/END），这 3 个身份共用 1 个源坐标。来源身份数、坐标去重数与正式连接数不可混用。2026-09-04 验证器逐项核对冻结身份清单、来源坐标/WKT 与 CABLE 来源关联，不再用交付几何替代缺失的来源证据。
- Indonesia DMPH 父树约束、跨视口 HANDLE 去污染、回走轨迹折叠、FAT/PTECH 共点、Sling Wire→INF/AERIEN 和双根 CABLE 定向/CODE 已落地。
- Indonesia 正式 CABLE 为 43 条 Distribution；全部填写标准 `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE/REF_PM`，CODE 按下游设备稳定派生，`REF_PM` 引用 FDT SITE。未发现可证实的 Transport 或 Raccordement，不按容量猜角色。
- 字段证据账本区分 `SOURCE_STRICT/TOPOLOGY_STRICT/HUMAN_CONFIRMED/RULE_INFERRED/PROFILE_DEFAULT`；严格 CABLE 字段禁止 default，所有受控推断均可在 GPKG 的 `FIELD_EVIDENCE_JSON` 追溯。
- Gorontalo 八层状态已启用：源 Existing/New 优先，其余授权对象才按规划图默认 `EN PROJET`。规划 CABLE 无占用台账时写 `已用=0、可用=容量`，并明确为 profile default。
- Gorontalo 单图经人工裁决采用 `MODULO=12`，束管数由可整除的容量计算；48C 正式写 4T。源图层 `48C_2T` 与图例 `48C/4T` 的竞争证据不会被覆盖，完整保存在 GPKG 审计字段中；该规则不作为全局默认。
- 25 条 Sling Wire 进入 INFRASTRUCTURE，另有 16 条派生承载设施；41 条均具有稳定 `INF-IDN-GOR-xxxxxx` CODE/NOM。Sling 不具有光学容量、束管或光学设备关系；INF 的 `ORIGINE/EXTREMITE` 表达 PTECH 物理端点。当前 41/41 INF 两端均精确落在 PTECH，CABLE 组装与定向复核层均为 0。
- 43/43 FAT 与 PTECH 精确共点，并与各自原图记录的光缆 HANDLE 精确相交；7 个来源路线尾端和 36 个来源路线内部节点执行了同 HANDLE 证据化共点。验收不再把复核几何当作正式连通替代品，还要求 43/43 FAT 是正式 CABLE 的精确 `ORIGINE/EXTREMITE` 端点。
- 16 条来源光学路线对象通过图纸画像授权的完整有序父树证据收缩为 43 条设备间逻辑 CABLE；算法只依赖同 HANDLE、唯一根、连续分支序号和无环物理树，不依赖国家名、坐标或特定 HANDLE。证据不完整时仍回到保守复核。
- 派生 INF 生成早于 FAT 最终挂杆，历史成品因此有 7 个最长约 5.05 m 的暴露光缆尾段。现按“派生状态 + 来源 CABLE HANDLE + 旧精确节点”同步 43 个 FAT 节点并保存修复前 WKT；25 条源绘 Sling 和不同 HANDLE 设施不动。正式验收为 16 条派生 INF 覆盖 43/43 CABLE、最大未覆盖 0 m。
- 服务关系策略按结构证据自动选择，不依赖国家名。Indonesia 682 条 Home Number 以源文字点生成 IMB，43 个区域与最终共点 FAT 做唯一完整匹配；679 个数字门牌按批准前缀生成 CODE，3 个具名学校不编造 CODE，682 个 BPE_CODE 均可解析。
- Morocco 17 个 IMB 均保留源 `Imm xx` 名称并落在服务 PBO 上；共享墙附近的 `Imm 08` 通过唯一完整标签—服务面匹配落到 `PBO-AGA-ALB-TR2-241`，精确共点。17 个唯一引用且精确共点的 PBO 按项目负责人确认写入 `MODE_POSE=IMMEUBLE` 与建筑接入角色；普通邻近或多候选不得反推。
- QGIS 点标注冲突采用 `IMB > SITE > BOITE > PTECH`，解决 BOITE 文字遮住 IMB；SITE 全部使用六边形，IMB 使用单一方形 `Building / premise`，全局地图钩子未改。
- Indonesia 密集 IMB 在 1:2500 以外隐藏文字、近景显示源门牌/名称；Shapefile 不含扩展 `DISPLAY_LABEL` 时由结构字段回退到 `NUMERO_VOIE/NOM_BATIMENT`，不会显示长资产 CODE。1:5000、1:1500、1:500 三档均为 0 标注碰撞。
- 摩洛哥的确认承载网按交汇节点拆成 34 条 INF link；这是 25 条 CABLE 的 node-to-node 网络表达，不是凭空识别出 34 条独立管道，逐段保留来源句柄且无证据的安装类型保持 NULL。
- 两套八层 QGIS 交付已生成；父图层和标准细分类均显示实际计数（包括 `[0]`），标签钩子与远程 OSM 解耦。
- 字段回填只使用 CAD、几何、项目配置和受控参考；无证据字段保持 NULL/candidate。
- 可再生的 staging、validation、标签截图、node_modules 和重复 work 收件箱已清理；唯一源资料迁入 `docs/gis/**/source/`。
- 旧进展说明移入 `docs/progress/archive/`，现行入口统一为 README/HANDOFF/ISSUES/RUNBOOK。

## 当前正式基线

| 数据集 | 总数 | SITE | BOITE | PTECH | IMB | CABLE | INF | ZPM | ZNRO |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Morocco | 125 | 1 | 46 | 0 | 17 | 25 | 34 | 1 | 1 |
| Indonesia | 980 | 2 | 43 | 167 | 682 | 43 | 41 | 1 | 1 |

验证入口：

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
```

本轮完成后的测试与正式成品校验结果见 `CHANGELOG.md` 最新条目。测试通过不等于 GIS 人工正确率。

## Git 同步状态

- 当前工作分支和远端目标均为 `develop/0-basic-environment`。
- 本轮以普通 merge commit 整合远端 DMPH 尾缆修复与本地 Indonesia 光缆交付实现，不使用 force push；最终同步状态以 `git rev-list --left-right --count HEAD...origin/develop/0-basic-environment` 为准。
- 本地无关的 CAD 工作副本、临时目录和 Morocco 预览/GPKG 不纳入提交；禁止使用 `git add -A`、`reset --hard` 或 force push。
- 覆盖前版本已归档到 `data/archive/final_snapshots/20260901_211425_Indonesia_219353c/`，合并前提交 `8323654` 的正式 Indonesia 又精确归档为 `data/archive/final_snapshots/20260901_before_remote_tail_merge_8323654.zip`。
- 2026-09-02 的 `MODULO=12` 成品覆盖前，上一版 Indonesia 已归档到 `data/archive/final_snapshots/20260902_before_modulo12_65e89eb_Indonesia/`。
- 本轮字段证据版覆盖前，上一版 Indonesia 已复制归档到 `data/archive/final_snapshots/20260902_before_field_evidence_d6b24b5_Indonesia/`；源目录未删除。
- 本轮 DMPH 正式端点修复覆盖前，上一版 Indonesia 已移动归档到 `data/archive/final_snapshots/20260902_before_dmph_endpoint_repair_e162c44_Indonesia/`；该目录仅作本地恢复，不提交远端。
- 本轮派生 INF 挂杆同步前，正式目录分别备份/保留在 `data/archive/final_snapshots/20260902_before_infrastructure_mount_sync_Indonesia/` 与 `data/archive/final_snapshots/20260902_locked_export_before_infrastructure_mount_sync_Indonesia/`；两份仅作本地恢复，不提交远端。
- 本轮 DWG 自动参与方正式发布前，旧 Indonesia 包已完整复制到 `data/archive/final_snapshots/20260903_before_project_participants_publish_976ba02_Indonesia/`。

完整同步与验收步骤见 [GIT_SYNC_GUIDE.md](./GIT_SYNC_GUIDE.md)。

## 下一步

1. 完成 GIS 组对 Morocco 17 个自动派生 IMB 服务关系、Indonesia 682 个 Homepass/FAT 关系和两国 ZPM/ZNRO 的人工复核；自动唯一匹配仍不等于人工签字。
2. 为新图纸建立不依赖项目名的回归样本，验证 `profile=auto` 与未知图层处理。
3. 将已实现的字段证据 JSON/依赖核心升级为稳定 DDL、QGIS 联动表单和多人裁决流程。
4. 评估 QGIS 远程瓦片在弱网和缓存清空时的交互延迟。
5. 后续提交继续按同步指南使用显式文件白名单，并在推送前后复核 `develop/0-basic-environment`。
