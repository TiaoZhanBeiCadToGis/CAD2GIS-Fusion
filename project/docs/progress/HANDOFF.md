# 当前开发交接

> 状态日期：2026-09-01。本文替代旧 v4/v6、173/173、253/253、277/959 要素和旧 tests 口径。

## 已完成

- 核心系统保持通用模块 + 语义 profile 架构，没有为两张图纸复制专用流水线。
- 团队版摩洛哥思路已抽象为通用的 building/service resolver、图纸语义、树形拓扑、rooted delivery 和 QGIS 样式目录。
- FDT/Rack 全局映射为 SITE；Morocco 1 个 SITE 接 7 条光学 CABLE；Indonesia 组装后的 2 个 SITE 各直接接 2 条正式 CABLE，3 个源端口仍保留为证据。
- Indonesia DMPH 父树约束、跨视口 HANDLE 去污染、回走轨迹折叠、FAT/PTECH 共点、Sling Wire→INF/AERIEN 和双根 CABLE 定向/CODE 已落地。
- Indonesia 正式 CABLE 为 26 条 Distribution；全部填写标准 `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE/REF_PM`，CODE 按下游设备稳定派生，`REF_PM` 引用 FDT SITE。未发现可证实的 Transport 或 Raccordement，不按容量猜角色。
- 25 条 Sling Wire 进入 INFRASTRUCTURE，另有 16 条派生承载设施；18 条无设备分叉/悬端和 4 条根不可达线路进入专用复核层，不污染正式 CABLE。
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
| Indonesia | 963 | 2 | 43 | 167 | 682 | 26 | 41 | 1 | 1 |

验证入口：

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
```

本轮完成后的测试与正式成品校验结果见 `CHANGELOG.md` 最新条目。测试通过不等于 GIS 人工正确率。

## Git 同步状态

- 当前工作目录分支：`develop/0-basic-environment`
- 当前本地 HEAD：`48b78b8cfec2bff92a573eab22e831349ca5bdd0`；上游为 `origin/develop/0-basic-environment`
- 2026-08-31 本地跟踪状态 ahead/behind 为 `0/0`；本轮代码、文档和二进制交付仍在已有脏工作树中，尚未 commit/push，也未覆盖或清理用户的其他改动。

因此先在当前安全分支提交，再次 fetch；若远端仍未前进，可按团队授权直接把 `HEAD` 推送到目标分支。完整步骤见 [GIT_SYNC_GUIDE.md](./GIT_SYNC_GUIDE.md)。

## 下一步

1. 完成 GIS 组对 Morocco 17 个自动派生 IMB 服务关系、Indonesia 682 个 Homepass/FAT 关系和两国 ZPM/ZNRO 的人工复核；自动唯一匹配仍不等于人工签字。
2. 为新图纸建立不依赖项目名的回归样本，验证 `profile=auto` 与未知图层处理。
3. 把候选字段、证据来源和人工晋级状态纳入稳定 DDL。
4. 评估 QGIS 远程瓦片在弱网和缓存清空时的交互延迟。
5. 按同步指南提交、复核并更新 `develop/0-basic-environment`。
