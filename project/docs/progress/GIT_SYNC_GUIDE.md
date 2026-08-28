# 更新到 develop/0-basic-environment

目标远端：`https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion.git`
目标分支：`develop/0-basic-environment`

2026-08-28 最新核对：当前安全分支 `codex/cad2gis-generalization-20260828` 的基提交与远端目标分支均为 `a0ee133`，ahead/behind 为 `0/0`；工作树包含本轮尚未提交的通用样式、两国 QGIS 产物与文档更新。不要执行 `reset --hard`，也不要在这些改动未提交时切换或 pull。

## A. 提交当前成果

关闭 QGIS、AutoCAD 和可能占用 GPKG/QGZ 的程序，然后：

```powershell
cd D:\Avid\CAD2GIS\CAD2GIS-Fusion
git status --short
git diff --check
git branch --show-current
```

当前应显示 `codex/cad2gis-generalization-20260828`。若不是，先停止并确认自己所在分支，不要重复执行 `git switch -c`。

检查待提交的未跟踪文件：

```powershell
git ls-files --others --exclude-standard
git diff --stat
```

确认没有 `staging/`、`validation/`、`node_modules/`、临时截图、密钥或本地绝对路径后：

```powershell
git add -A
git status --short
git diff --cached --check
git commit -m "fix: generalize IMB service matching and QGIS labels"
```

## B. 提交后再次核对远端

```powershell
git fetch origin develop/0-basic-environment
git rev-list --left-right --count HEAD...origin/develop/0-basic-environment
```

- 正常情况下输出 `1 0`：本地新提交领先 1 个，远端没有新提交，可进入 C。
- 如果第二个数字不是 0，说明团队刚刚更新了远端，先执行：

```powershell
git rebase origin/develop/0-basic-environment
```

如果出现冲突：

```powershell
git status
```

逐个打开冲突文件，保留：

- 远端新增的团队资料、规范和通用框架；
- 本地现行 FDT→SITE、DMPH 父树、CABLE 分类、地图钩子和两国交付逻辑；
- 本地最新 README/HANDOFF/ISSUES 口径。

不要整仓使用 `--ours` 或 `--theirs`。每解决一个文件：

```powershell
git add <已解决文件>
git rebase --continue
```

想安全退回 rebase 前：

```powershell
git rebase --abort
```

## C. 重跑验收并直接更新目标分支

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
& 'D:\QGIS 3.44.12\bin\python-qgis-ltr.bat' `
  project/scripts/validate_qgis_legends.py `
  'project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz' `
  'project/data/output/final/Morocco/Shape/AGA_Morocco.qgz'
git status --short
```

预期为 `556 passed, 1 skipped`，两个交付验证退出码均为 0，且工作树干净。团队已允许直接推送时执行：

```powershell
git push origin HEAD:develop/0-basic-environment
```

若提示 non-fast-forward，停止，不要 `--force`；回到 B 再次 `fetch + rebase`。

## D. 快速确认已经更新成功

```powershell
git fetch origin develop/0-basic-environment
git rev-parse HEAD
git rev-parse origin/develop/0-basic-environment
git status -sb
git log -1 --oneline origin/develop/0-basic-environment
```

前两个 SHA 必须完全相同；`status -sb` 不应显示未提交文件；最后一行应是刚才的提交信息。再打开 GitHub 目标页，顶部最新提交也应一致。

如果希望本地也回到目标分支继续工作，可在确认推送成功后执行：

```powershell
git switch develop/0-basic-environment
git merge --ff-only origin/develop/0-basic-environment
```
