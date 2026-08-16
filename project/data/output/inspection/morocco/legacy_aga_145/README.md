# AGA 145条历史抽检批次

> 生命周期状态：`ARCHIVED` / `IN_REVIEW`
> 适用范围：摩洛哥 AGA 单图
> 禁止用途：不得作为当前模板成品的 `FROZEN` ground truth 或正式正确率

本目录由远程合并前的项目顶层抽检文件迁移而来，用于保留外部空白表与项目内标注表之间的 HANDLE 对照证据。

- `inspection_sample_aga.csv`：145条；`IS_CORRECT=1` 共129条，`IS_CORRECT=2` 共16条。
- `inspection_sample_aga_accuracy.json`：该历史批次当时的指标文件。
- 16条不确定样本未完成冻结裁决，因此整个批次不能进入 `data/ground_truth/`。
- 当前摩洛哥人工抽检基线另见 `data/output/inspection/v4/`；新模板发布仍需重新抽检。
