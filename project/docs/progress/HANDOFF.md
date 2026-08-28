# 当前开发交接

> 状态日期：2026-08-28。本文替代旧 v4/v6、173/173、253/253 和 452/504 tests 口径。

## 已完成

- 核心系统保持通用模块 + 语义 profile 架构，没有为两张图纸复制专用流水线。
- 团队版摩洛哥思路已抽象为通用的 building/service resolver、图纸语义、树形拓扑、rooted delivery 和 QGIS 样式目录。
- FDT/Rack 全局映射为 SITE；Morocco 1 个 SITE 接 7 条光学 CABLE，Indonesia 2 个 SITE 各接 3 条。
- Indonesia DMPH 父树约束、跨视口 HANDLE 去污染、回走轨迹折叠、FAT/PTECH 共点和非光学 CABLE 分类已落地。
- Morocco IMB 识别保留 IMM 名称，先使用源边界/光缆接触，再用 PB 编号族补充。
- 两套八层 QGIS 交付已生成；图例删除 0 数量分类，标签钩子与远程 OSM 解耦。
- 字段回填只使用 CAD、几何、项目配置和受控参考；无证据字段保持 NULL/candidate。
- 可再生的 staging、validation、标签截图、node_modules 和重复 work 收件箱已清理；唯一源资料迁入 `docs/gis/**/source/`。
- 旧进展说明移入 `docs/progress/archive/`，现行入口统一为 README/HANDOFF/ISSUES/RUNBOOK。

## 当前正式基线

| 数据集 | 总数 | SITE | BOITE | PTECH | IMB | CABLE | INF | ZPM | ZNRO |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Morocco | 116 | 1 | 46 | 0 | 17 | 25 | 25 | 1 | 1 |
| Indonesia | 277 | 2 | 43 | 167 | 0 | 44 | 19 | 1 | 1 |

验证入口：

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
```

最后一次完整测试基线为 537 passed、1 skipped。测试通过不等于 GIS 人工正确率。

## Git 同步状态

- 当前工作目录分支：`develop/0-basic-environment`
- 当前本地基提交：`1202ffbdb412323417bad4df16609de82353f86a`
- 2026-08-28 fetch 后远端及 `CAD2GIS-Fusion-main`：`c2709436d180c3a35e409a7e398b820e090dd4cf`
- 当前本地基线落后远端 23 个提交，并包含大量未提交的通用化改造和二进制交付。

因此不能直接 `git pull`。先在安全分支提交本地成果，再 rebase 到远端，步骤见 [GIT_SYNC_GUIDE.md](./GIT_SYNC_GUIDE.md)。

## 下一步

1. 完成 GIS 组对 Morocco 16 个候选 IMB 和两国 ZPM/ZNRO 的人工复核。
2. 为新图纸建立不依赖项目名的回归样本，验证 `profile=auto` 与未知图层处理。
3. 把候选字段、证据来源和人工晋级状态纳入稳定 DDL。
4. 评估 QGIS 远程瓦片在弱网和缓存清空时的交互延迟。
5. 按同步指南推送功能分支并通过 PR 合入 `develop/0-basic-environment`。
