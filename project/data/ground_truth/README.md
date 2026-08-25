# 冻结人工真值

本目录保存由 GIS 二次校对锁定表编译出的、可追溯且不可原位覆盖的回归真值。原始工作簿继续留在 `data/output/inspection/`，JSONL 不替代原始人工证据。

冻结要求和 manifest 格式见 [`docs/gis/annotation/02_版本冻结与开发交接规范.md`](../../docs/gis/annotation/02_版本冻结与开发交接规范.md)。

目录约定：

```text
ground_truth/<country>/<dataset_version>/
├── objects.jsonl
└── manifest.json
```

禁止直接覆盖冻结版本；修订必须创建新版本并通过 manifest 关联前一版本。

当前门禁范围：Morocco `v1` 为阻断门禁；Indonesia `v1` 仅保留诊断证据。按 2026-08-22 项目负责人决定，印尼拓扑解决前不做属性字段填写，也不阻断摩洛哥发布。
