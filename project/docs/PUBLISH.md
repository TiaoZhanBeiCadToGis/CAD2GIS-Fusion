# 发布指南

在仓库根目录的 PowerShell 执行。发布保持既有 Git 历史，不使用强制推送。

## 验证并构建

```powershell
$env:PYTHONPATH = "$PWD\project"
.\.venv\Scripts\python.exe -m pytest project/tests -q
pnpm.cmd --dir web lint
.\.venv\Scripts\python.exe project/scripts/validate_current_deliveries.py
.\.venv\Scripts\python.exe project/scripts/build_release.py
```

构建器重新构建网页、插件、网站 ZIP 和两份 SHA256 校验值。插件内嵌核心必须与源代码相同；网站包包含前端构建、后端、配置、启动器与原始样例，不包含虚拟环境、模型、开发历史或旧转换任务。

## 检查提交内容

```powershell
git rev-parse --show-toplevel
git status --short --branch
git diff --check
git add -A
git diff --cached --stat
git diff --cached --check
.\.venv\Scripts\python.exe project/scripts/check_release.py
```

核对本次变更的核心模块、`profile_families`、`project_facts`、组合入口、使用文档、最终成品及两个发行 ZIP 已纳入暂存。密钥、运行日志、模型、本机依赖与对比实验的中间产物不得提交。Profile 调整需同时验证已审核原图、未知图纸的事实隔离，以及与源属性冲突时的处理。

## 更新远端 main

检查通过后提交当前分支的最终交付快照：

```powershell
git commit -m "release: FiberWeave 1.0.0"
git fetch origin
git merge-base --is-ancestor origin/main HEAD
```

最后一条应退出成功（`$LASTEXITCODE` 为 0）。这表示远端 main 是当前提交的祖先，能够保留历史快进。若不为 0，先检查远端新提交并合并，不能继续强推。

确认祖先检查通过后：

```powershell
git push origin HEAD:main
git fetch origin
git rev-parse HEAD
git rev-parse origin/main
```

最后两个哈希相同表示这次交付已到远端 main。`HEAD:main` 明确更新远端主分支，不要求把当前工作分支重命名为 main。若仓库分支保护拒绝直推，按仓库要求创建合并请求，不关闭保护规则。

然后在 GitHub 的 main 页面检查 README、两个 releases ZIP 和 `project/data/output/final/`。下载网站 ZIP，完整解压，在目标演示电脑按使用指南进行一次真实图纸转换及模型测试。

## 标记首个正式版本

确认 main 与本地提交哈希相同后，为该提交建立发布标签：

```powershell
git tag -a v1.0.0 -m "FiberWeave 1.0.0"
git push origin v1.0.0
```

若标签已经存在，先检查它指向的提交，不删除或强制覆盖。标签用于固定本次版本，后续更新使用新版本号。在 GitHub Releases 页面可基于 `v1.0.0` 创建发布条目，标题为 `FiberWeave 1.0.0`，附上两个 ZIP 和 `SHA256SUMS.txt`；发布说明应保留当前能力边界与外部软件要求。
