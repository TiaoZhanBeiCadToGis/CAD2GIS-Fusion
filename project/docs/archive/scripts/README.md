# archive/scripts/ — 已归档的一次性分析脚本

> 2026-08-01 净室整理：以下脚本为一次性分析/演示用途，非可复用 CLI 工具，从 `project/scripts/` 归档至此。可复用 CLI（`close_inspection_loop.py`、`sample_for_inspection.py`）仍保留在 `project/scripts/`。

| 脚本 | 用途 | 归档原因 |
|------|------|---------|
| `compare_schema_distribution.py` | 对 4 份相似成品做图层组织/schema 字段一致性/分布对照（不配对，仅相似参考） | 一次性分析脚本，产物已固化为 `docs/archive/references/schema_distribution_compare.md`，无需重复运行 |
| `remap_layers_demo.py` | 凭语义把原始 CAD 层名猜测映射到标准 8 层，生成 `<工程名>_guess/` 对照输出 | 演示性脚本，猜测结果不污染正式 `layer_mapping.csv`；正式规则已补全后无需再猜 |
| `run_auto_rate_ablation.py` | 跑 A0-A4 自动率消融实验（不修改项目配置） | 实验脚本，结论已记录；非日常工具 |
| `sync_field_config_from_xlsx.py` | 基于「有问题字段校对.xlsx」生成校正后的 `config/layer_fields.json` 等配置 | 一次性配置生成脚本，产物已落入 `config/`，源 xlsx 仍在 `data/reference/field_specs/` |

> 这些脚本仍可独立运行（`python docs/archive/scripts/<name>.py`），但不再纳入日常开发流程。如需重新启用，`git mv` 回 `project/scripts/` 即可。
