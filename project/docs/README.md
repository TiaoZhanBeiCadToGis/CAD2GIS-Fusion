# 文档索引

- 当前发布说明：`progress/RELEASE_NOTES_20260816.md`
- 当前问题：`progress/ISSUES.md`
- 开发历史：`progress/CHANGELOG.md`
- 会话恢复：`progress/HANDOFF.md`
- 语义增强方法论：仓库根 `skills/cad2gis-semantic-enrichment/`
- 实验操作与 Skill 安装：`progress/实验操作手册.md`
- 摩洛哥锁定样本：`../data/ground_truth/morocco/v1/`
- 摩洛哥统一入库标准：`standards/摩洛哥八图层统一入库暂行标准_20260822.md`
- 智能设计与自动审查会话资料归档：`archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/README.md`

## 摩洛哥回归入口

代码修改后的快速比较（`--morocco-gpkg` 指向本次候选产物，不应拿旧 final 代替候选）：

```powershell
$env:PYTHONPATH='project'
project/.venv/Scripts/python.exe project/scripts/run_regression_suite.py --mode fast --output project/data/output/regression/latest --morocco-gpkg <候选.gpkg>
```

发布前从固定 DWG、固定项目回填表完整重跑：

```powershell
$env:PYTHONPATH='project'
project/.venv/Scripts/python.exe project/scripts/run_regression_suite.py --mode full --output project/data/output/regression/latest_full
```

退出码 `0` 表示摩洛哥锁定对象无 `REGRESSION/DATA_ERROR`；退出码 `2` 表示门禁失败。印尼默认不运行；`--include-indonesia-diagnostic` 仅输出延期诊断，不影响摩洛哥门禁。

`archive/` 只用于历史追溯；其中数字和路径不能覆盖上述当前文档。
