# 人工抽检工作区

本目录保存脚本生成和人工处理中的抽检批次，不等同于冻结 ground truth。

- 现有 `v1`—`v4` 是 Morocco AGA 历史批次，为保持现有链接暂不移动。
- 新批次使用 `<country>/<dataset>_<run_id>/`。
- 每个 run 保存样本、指标、必要截图、可移植 QGIS 工程和 README。
- 完成双人复核后，按 `docs/gis/annotation/02_版本冻结与开发交接规范.md` 复制到 `data/ground_truth/`。
- 临时调试输出仍使用 `data/output/_tmp/`，不得混入本目录。
