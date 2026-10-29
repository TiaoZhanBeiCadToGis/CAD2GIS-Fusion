# FiberWeave 1.4.0 发布准备

工程在本地准备，尚未提交、推送或创建 GitHub Release。

```text
FiberWeave-develop/
  README.md                     项目与快速开始
  Start-FiberWeave.cmd           网站启动入口
  docs/assets/                  品牌素材
  project/
    cad2gis/                    共享转换、证据和设计核心
    services/                   Web、Worker、MCP 与审阅会话
    qgis_plugin/                QGIS 插件
    config/                     规则、结构型 profile 与绑定项目事实
    data/cad_input/             摩洛哥 1 张、印尼 4 张及来源清单
    tests/                      回归测试
    scripts/                    构建、转换、验证工具
    docs/                       使用流程与本版验证
  web/                          网站源码
  releases/                     当前 QGIS/Web 包与 SHA256
```

`cad_input/runs/`、`deliveries/`、`inspection/` 是本地生成目录，不提交 Git，也不装入网站发行包。首次获取源码后按 WORKFLOW.md 复跑即可生成。

## 本地复核和提交

验证期间保持 `project/cad2gis/` 和 `project/config/` 不变。引擎摘要进入预览、设计事务和交付证据；运行中改代码会使旧预览失效。代码有修改时，重新运行受影响测试，并以新批次复跑样例、重建发行包。

```powershell
Set-Location D:\Avid\CAD2GIS\FiberWeave-develop
git branch --show-current
git status --short
git diff --cached --stat
.\.venv\Scripts\python.exe project/scripts/check_release.py
# 检查 errors 为 [] 后，由你执行：
git commit -m "release: FiberWeave 1.4.0"
```

## 由你更新 GitHub

```powershell
git fetch origin refs/heads/main:refs/remotes/origin/main
git merge-base --is-ancestor origin/main HEAD
if ($LASTEXITCODE -ne 0) { throw '先整合远端的新改动并复测，不要强推。' }
git push -u origin release/1.4.0
```

在 GitHub 为 `release/1.4.0` 创建合入 `main` 的 Pull Request。合并后在实际 main 提交上创建 `v1.4.0` 标签和 Release，正文使用 RELEASE.md，上传 `FiberWeave-QGIS.zip`、`FiberWeave-Web.zip`、`SHA256SUMS.txt`。本地版本采用功能只操作工程交付，不进行 Git 发布。
