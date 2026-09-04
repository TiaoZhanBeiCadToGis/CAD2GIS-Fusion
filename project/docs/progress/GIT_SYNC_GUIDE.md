# 更新到 develop/0-basic-environment

目标远端：`https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion.git`

目标分支：`develop/0-basic-environment`

> 现场基线（2026-09-02）：安全工作分支为 `codex/cad2gis-generalization-20260828`；本轮开始时本地 HEAD 与 `origin/develop/0-basic-environment` 均为 `e162c44`，提交前 ahead/behind 为 `0/0`。本轮修改尚未 commit/push。下列命令仍会再次检查远端，不能把这组 SHA 当成永久事实。

## 0. 先关闭占用程序

关闭 QGIS、AutoCAD，以及可能占用 GPKG/QGZ 的文件管理器预览窗口。打开 PowerShell，进入仓库：

```powershell
cd D:\Avid\CAD2GIS\CAD2GIS-Fusion
```

不要执行 `git reset --hard`、`git clean -fd`、`git add -A` 或任何 force push。

## 1. 确认自己站在安全分支

逐条执行：

```powershell
git branch --show-current
git status --short --branch
git fetch origin develop/0-basic-environment
git rev-list --left-right --count HEAD...origin/develop/0-basic-environment
```

本轮提交前预期：

- 分支为 `codex/cad2gis-generalization-20260828`；
- ahead/behind 为 `0 0`；
- `work`、`web` 不出现在 `git status` 中；
- 修改范围仅为本轮代码、测试、文档和 Indonesia 正式成品。

如果分支不对，或者 ahead/behind 的第二个数字不是 0，先停止，不要切分支或 pull 覆盖当前工作树。

## 2. 先验收，再暂存

在仓库根执行：

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
& 'D:\QGIS 3.44.12\bin\python-qgis-ltr.bat' `
  project/scripts/validate_qgis_legends.py `
  'project/data/output/final/Morocco/Shape/AGA_Morocco.qgz' `
  'project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz'
```

当前预期是：

- 双国交付契约通过；
- `690 passed, 63 warnings`；
- 两个 QGZ 均为 8 个业务层、0 个 invalid layer；
- Indonesia 43/43 FAT 到记录来源路线距离为 0，且 43/43 都是正式 CABLE 的精确端点；正式 CABLE 43、组装/定向复核层均为 0。
- Indonesia 41/41 INF 两端精确落在 PTECH；16 条派生 INF 连续覆盖 43/43 正式 CABLE，最大未覆盖长度为 0。

若测试数因后续正常新增测试而增大，以最新 `CHANGELOG.md` 和实际测试结果为准；任何失败都不能仅凭“数量差不多”忽略。

## 3. 用白名单暂存本轮文件

不要使用 `git add -A`。逐条执行下面的显式白名单：

```powershell
git add -- project/cad2gis/network_postprocessor.py
git add -- project/cad2gis/multi_root_cable_delivery.py
git add -- project/cad2gis/pipeline.py
git add -- project/cad2gis/report_writer.py
git add -- project/config/delivery_regression_contract.json
git add -- project/config/semantic_profiles/gorontalo_dmph.yaml
git add -- project/scripts/validate_current_deliveries.py
git add -- project/tests/test_network_postprocessor.py
git add -- project/tests/test_multi_root_cable_delivery.py
git add -- project/tests/test_delivery_regression_contract.py
git add -- project/data/output/final/Indonesia
git add -- README.md
git add -- project/docs/gis/README.md
git add -- project/docs/gis/indonesia/01_三份资料使用说明与问题清单.md
git add -- project/docs/progress/CHANGELOG.md
git add -- project/docs/progress/HANDOFF.md
git add -- project/docs/progress/ISSUES.md
git add -- project/docs/progress/RUNBOOK.md
git add -- project/docs/progress/GIT_SYNC_GUIDE.md
git add -- project/docs/gis/indonesia/README.md
git add -- project/docs/gis/indonesia/02_图层语义确认与映射建议.md
git add -- project/docs/gis/indonesia/03_人工复核与开发交接清单.md
git add -- project/docs/gis/indonesia/05_CABLE拓扑定向与CODE生成实施方案.md
git add -- project/docs/团队配置与协作分工.md
git add -- project/data/ground_truth/README.md
git add -- project/data/ground_truth/indonesia/README.md
git add -- skills/cad2gis-semantic-enrichment/SKILL.md
git add -- skills/cad2gis-semantic-enrichment/references/methodology.md
```

随后检查暂存区：

```powershell
git status --short
git diff --cached --name-status
git diff --cached --check -- README.md project/cad2gis project/tests project/docs project/data/ground_truth
git diff --cached --stat
```

必须确认：

- 没有 `work/`、`web/`、`archive/final_snapshots/`、`staging/`、`validation/`；
- 没有 `.env`、密钥、临时截图、编辑器缓存；
- 没有无关的 `D` 删除项；
- Indonesia `final/` 的成套二进制输出与本轮代码一起提交。

如果误暂存了某个文件，用下面的可恢复命令移出暂存区，不会删除本地文件：

```powershell
git restore --staged -- <误暂存路径>
```

## 4. 创建本地提交

确认第 3 步无误后：

```powershell
git commit -m "fix(topology): close evidenced cable and carrier gaps"
git status --short --branch
```

提交后工作树应为空。若仍有文件，先判断它是遗漏的本轮文件还是无关本地改动，不要立刻补一次 `git add -A`。

## 5. 推送前再次检查团队远端

```powershell
git fetch origin develop/0-basic-environment
git rev-list --left-right --count HEAD...origin/develop/0-basic-environment
```

### 情况 A：输出 `1 0`

表示本地只领先刚创建的一个提交，远端没有新提交，可以进入第 6 步。

### 情况 B：第二个数字大于 0

表示提交期间团队更新了远端。执行：

```powershell
git rebase origin/develop/0-basic-environment
```

若无冲突，重新执行第 2 步完整验收，再进入第 6 步。

若出现冲突：

```powershell
git status
```

- 文本文件逐项合并远端新内容和本轮证据规则；
- 不对整个仓库使用 `--ours` 或 `--theirs`；
- 若 GPKG、QGZ、SHP/DBF 等生成物冲突，先执行 `git rebase --abort`，不要盲选某一侧。应先确认合并后的代码和配置，再重建整套 Indonesia 成品。

安全退出 rebase：

```powershell
git rebase --abort
```

## 6. 更新目标分支

只有团队允许直接更新 develop，且第 5 步仍为 `1 0` 时执行：

```powershell
git push origin HEAD:develop/0-basic-environment
```

如果提示 non-fast-forward，停止，不要加 `--force`；返回第 5 步重新 fetch。

## 7. 确认 GitHub 已更新

```powershell
git fetch origin develop/0-basic-environment
git rev-parse HEAD
git rev-parse origin/develop/0-basic-environment
git status --short --branch
git log -1 --oneline origin/develop/0-basic-environment
```

验收标准：

- 两个 SHA 完全相同；
- `git status` 无未提交文件；
- 远端最新提交信息是本轮 DMPH 尾端修复；
- GitHub 目标页能看到代码、测试、说明文档和 Indonesia 最新成品。

确认推送成功后，如果希望本地也回到开发主线继续工作：

```powershell
git switch develop/0-basic-environment
git merge --ff-only origin/develop/0-basic-environment
```

此操作只能在工作树干净且远端推送已确认后执行。
