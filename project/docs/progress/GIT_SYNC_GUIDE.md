# 更新到 develop/0-basic-environment

目标远端：`https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion.git`
目标分支：`develop/0-basic-environment`

当前工作树包含大量未提交改造，且本地基提交比远端落后 23 个提交。不要直接执行 `git pull`，也不要用 `reset --hard`。

## A. 保存本地成果

关闭 QGIS、AutoCAD 和可能占用 GPKG/QGZ 的程序，然后：

```powershell
cd D:\Avid\CAD2GIS\CAD2GIS-Fusion
git status --short
git diff --check
git switch -c codex/cad2gis-generalization-20260828
```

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
git commit -m "feat: generalize telecom semantic delivery and refresh docs"
```

## B. 将安全分支放到最新远端之上

```powershell
git fetch origin develop/0-basic-environment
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

## C. 重跑验收

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
git status --short
```

只有验收通过且工作树干净才推送。

## D. 推荐：功能分支 + Pull Request

```powershell
git push -u origin codex/cad2gis-generalization-20260828
```

在 GitHub 新建 PR：

- base：`develop/0-basic-environment`
- compare：`codex/cad2gis-generalization-20260828`

让团队检查二进制交付、地区 profile 和文档冲突，PR 通过后再合并。

## E. 确需直接更新目标分支

只有团队允许直接推送且本地验收已通过时：

```powershell
git push origin HEAD:develop/0-basic-environment
```

若提示 non-fast-forward，停止，不要 `--force`；重新 `fetch + rebase`。如历史确需改写，只能由分支负责人明确授权后使用 `--force-with-lease`，绝不能使用裸 `--force`。
