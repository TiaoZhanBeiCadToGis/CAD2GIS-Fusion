# 当前开发交接

> 状态日期：2026-09-01。本文替代旧 v4/v6、173/173、253/253、277 要素和旧 tests 口径。

## 已完成

- 核心系统保持通用模块 + 语义 profile 架构，没有为两张图纸复制专用流水线。
- 团队版摩洛哥思路已抽象为通用的 building/service resolver、图纸语义、树形拓扑、rooted delivery 和 QGIS 样式目录。
- FDT/Rack 全局映射为 SITE；Morocco 1 个 SITE 接 7 条光学 CABLE，Indonesia 2 个 SITE 各接 3 条。
- Indonesia DMPH 父树约束、跨视口 HANDLE 去污染、回走轨迹折叠、FAT/PTECH 共点和非光学 CABLE 分类已落地。
- Indonesia 最终挂杆后保持有证据的光缆尾端共点：只移动同一 `CONNECTED_CABLE_HANDLE` 下唯一匹配的尾端分段，43/43 FAT 到记录光缆距离为 0；P056/P057 已有节点保持不变。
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
| Indonesia | 959 | 2 | 43 | 167 | 682 | 44 | 19 | 1 | 1 |

验证入口：

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
```

最后一次完整测试为 **633 passed、0 skipped**；真实 Morocco DXF 回归测试已改为相对测试文件定位。测试通过不等于 GIS 人工正确率。

## Git 同步状态

- 当前安全工作分支：`codex/cad2gis-generalization-20260828`。
- 2026-09-01 fetch 后，本地 HEAD 与 `origin/develop/0-basic-environment` 均为 `466125d9251a890cf0ab643d82bbf0da263f2716`，提交前 ahead/behind 为 `0/0`。
- 本轮代码、测试、文档和 Indonesia 正式成品尚未 commit/push。已删除的本地 `work`、`web` 当前没有形成 Git 删除项或未跟踪项，不属于本轮提交。

因此应在当前安全分支按白名单暂存并提交，再次 fetch；若远端仍未前进，可按团队授权把 `HEAD` 推送到目标分支。不要使用 `git add -A`、`reset --hard` 或 force push。完整步骤见 [GIT_SYNC_GUIDE.md](./GIT_SYNC_GUIDE.md)。

## 下一步

1. 完成 GIS 组对 Morocco 17 个自动派生 IMB 服务关系、Indonesia 682 个 Homepass/FAT 关系和两国 ZPM/ZNRO 的人工复核；自动唯一匹配仍不等于人工签字。
2. 为新图纸建立不依赖项目名的回归样本，验证 `profile=auto` 与未知图层处理。
3. 把候选字段、证据来源和人工晋级状态纳入稳定 DDL。
4. 评估 QGIS 远程瓦片在弱网和缓存清空时的交互延迟。
5. 按同步指南用显式文件白名单提交、复核并更新 `develop/0-basic-environment`。
