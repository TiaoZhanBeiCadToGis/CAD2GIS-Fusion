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

本地 `work/`、聊天附件、未签字 XLSX 或历史“锁定样本”不属于本目录的冻结真值。若要复用，先复制到 `data/output/inspection/<country>/<run_id>/`，按现行八层口径重新裁决并完成双人复核，再创建新的冻结版本。对象分类、字段、服务关系和拓扑必须分别统计，不能混成一个总体正确率。
