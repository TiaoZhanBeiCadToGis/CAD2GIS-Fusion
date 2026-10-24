# 更新 main

本次整理位于 `release/1.3.0`，本地提交完成后再执行下面步骤。保留既有 main 和开发历史，不使用 `--force`。

## 1. 检查待发布提交

在 PowerShell 中：

```powershell
Set-Location D:\Avid\CAD2GIS\FiberWeave-develop
git switch release/1.3.0
git status --short
git log -3 --oneline
.\.venv\Scripts\python.exe project/scripts/check_release.py
```

`git status --short` 应为空，发布检查应返回 `errors: []`。当前分支已包含整理、README、两张正式样例和两个安装包；不需要再次全量添加文件。

## 2. 获取远端并检查可快进

```powershell
git fetch origin refs/heads/main:refs/remotes/origin/main
git merge-base --is-ancestor origin/main HEAD
if ($LASTEXITCODE -ne 0) { throw '远端 main 有新改动，先合并并复测，不能强推。' }
git diff --stat origin/main HEAD
```

只有祖先检查成功才继续。如果 main 在本次准备后有新提交，应先合并和复测，保留对方的工作；不要用重置或强推绕过。

## 3. 发布 main 和版本标签

```powershell
git push origin HEAD:main
if ($LASTEXITCODE -ne 0) { throw 'main 推送未成功，停止打标签。' }
git fetch origin refs/heads/main:refs/remotes/origin/main
if ((git rev-parse HEAD) -ne (git rev-parse origin/main)) { throw '远端提交不一致，停止打标签。' }
git tag -a v1.3.0 -m 'FiberWeave 1.3.0'
git push origin v1.3.0
```

如果分支保护拒绝直接更新 main，先 `git push -u origin release/1.3.0`，在 GitHub 创建合入 main 的 Pull Request；不要关闭保护。合并后为实际 main 提交打标签。

随后可在 GitHub Releases 选择 `v1.3.0`，正文引用 [RELEASE.md](RELEASE.md)，上传 `releases/FiberWeave-QGIS.zip`、`FiberWeave-Web.zip`、`SHA256SUMS.txt`。本地准备不会自动创建远端 Release。

## 后续重建

```powershell
.\.venv\Scripts\python.exe -m pytest project/tests -q
pnpm.cmd --dir web lint
pnpm.cmd --dir web test
pnpm.cmd --dir web test:e2e
.\.venv\Scripts\python.exe project/scripts/validate_current_deliveries.py
.\.venv\Scripts\python.exe project/scripts/build_release.py
git add -A
.\.venv\Scripts\python.exe project/scripts/check_release.py
```

新修改后要重新构建，确保网站、插件、内嵌核心和摘要一致。运行缓存、密钥、历史任务和本机依赖不应纳入 Git。
