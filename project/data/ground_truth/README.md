# 冻结人工真值

本目录只保存完成 GIS 标注、独立复核、指纹锁定和指标复算的数据集。当前处理中间表继续留在 `data/output/inspection/`。

冻结要求和 manifest 格式见 [`docs/gis/annotation/02_版本冻结与开发交接规范.md`](../../docs/gis/annotation/02_版本冻结与开发交接规范.md)。

目录约定：

```text
ground_truth/<country>/<dataset_version>/
├── labels.csv
├── manifest.yaml
├── accuracy.json
└── README.md
```

禁止直接覆盖冻结版本；修订必须创建新版本并通过 manifest 关联前一版本。
