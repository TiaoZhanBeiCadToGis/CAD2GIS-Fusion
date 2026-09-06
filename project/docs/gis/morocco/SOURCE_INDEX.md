# Morocco AGA 资料权威来源与外部留档索引

> 盘点日期：2026-08-15  
> 外部留档：`D:\挑战杯\2026年挑战杯\人工标注\`  
> 原则：外部文件暂不删除或移动；开发人员使用“项目内权威位置”

## 一、参考资料

| 外部文件 | SHA-256 | 项目内权威位置 | 状态 |
|---|---|---|---|
| `法语 CAD 图层翻译与资产类型对照表.xlsx` | `C78730AD64D4F072BD7153292B03E450B3E42813547EC4FA53F2735DAE7A1715` | [`data/reference/field_specs/法语 CAD 图层翻译与资产类型对照表(3).xlsx`](<../../../data/reference/field_specs/法语 CAD 图层翻译与资产类型对照表(3).xlsx>) | `SUPERSEDED` 外部重复副本 |
| `块属性记录.xlsx` | `9355A5B99FAD70400D0AA853AB004E89B640E242D88A0F11840C9FFB7D492F57` | [`data/reference/field_specs/块属性记录.xlsx`](../../../data/reference/field_specs/块属性记录.xlsx) | `SUPERSEDED` 外部重复副本 |
| `PS法语对照表属性参考词条.xlsx` | `08A93E8C7D63E23DD2F8E8290DF50221671FA7B9BD7BD405C43DFF13555E0CFD` | [`data/reference/field_specs/PS法语对照表属性参考词条(4).xlsx`](<../../../data/reference/field_specs/PS法语对照表属性参考词条(4).xlsx>) | `SUPERSEDED` 外部重复副本 |
| `CAD图例中英文对照表(1).docx` | `AEF024C35890AF3938EF45B5B3E8B7CBE3B454C19CEB9FE4BB026DE276EF1C2C` | [`data/reference/field_specs/CAD图例中英文对照表.docx`](../../../data/reference/field_specs/CAD图例中英文对照表.docx) | `SUPERSEDED` 外部重复副本 |
| `qgis属性表字段获取与编写顺序表（完整版，以EJA02为例）_20260821.xlsx` | `9A86F6A95AB968702FFAEB5FBBB232BA59DAB6C8162167A339BD437FCA758C1F` | [`docs/gis/morocco/source/`](./source/qgis属性表字段获取与编写顺序表（完整版，以EJA02为例）_20260821.xlsx) | `CANONICAL_REFERENCE`，与团队版 `c270943` 逐字节一致 |
| `qgis属性表字段获取与编写顺序表（补充版）.xlsx` | `1BD7885AA156916FC0FC508A85C198EFA8854B4D3CECC15A7483EF50E61E1FF0` | [`docs/gis/morocco/source/`](./source/qgis属性表字段获取与编写顺序表（补充版）.xlsx) | `SUPPLEMENTAL_REFERENCE`，由已清理的本地 `work/` 迁入 |
| `qgis属性表字段获取与编写顺序表（初版，以EJA02为例）_20260819.xlsx` | `B38FCAE9AF29A0C1EB5BDF8BA9D59CB35494D8B93DAA78856D8DEC96E8025710` | [`docs/gis/morocco/source/`](./source/qgis属性表字段获取与编写顺序表（初版，以EJA02为例）_20260819.xlsx) | `SUPERSEDED_REFERENCE`，保留作版本证据 |

上述四组文件内容和 SHA-256 完全一致，文件名末尾的 `(1)/(3)/(4)` 不是内容版本差异。

## 二、人工标注与工作区

| 外部文件 | 事实 | 权威/后续位置 | 状态 |
|---|---|---|---|
| `校对试验.xlsx` | 130 条；62 个 `1`、40 个 `2`、28 个空白；与 v3 heuristic 有 29 条标签差异 | 暂留外部；差异解决前不进入 ground truth | `IN_REVIEW` |
| `对抽检.csv进行人工标注/inspection_sample_aga.csv` | 145 个 HANDLE 与项目旧批次相同，但外部版本人工标签全部为空 | [`legacy_aga_145/inspection_sample_aga.csv`](../../../data/output/inspection/morocco/legacy_aga_145/inspection_sample_aga.csv) 为项目内历史标注版本（129条正确、16条不确定） | 外部空表 `SUPERSEDED`；项目批次 `ARCHIVED/IN_REVIEW` |
| `抽检人工标注判断规则.md` | 与 `docs/archive/inspection/` 历史副本正文一致 | 现行规则见 [`docs/gis/annotation/`](../annotation/README.md) | `ARCHIVED` |
| `inspection_sample_aga.csv字段质量分析.md` | 与 `docs/archive/inspection/` 历史副本正文一致 | 历史分析保留在 `docs/archive/inspection/` | `ARCHIVED` |
| `AGA-AI...TR2(color).qgz` | 引用缺失的相对 GPKG，并引用不存在的 `D:/jiebangguashuai/v3_待核查_原始标注.csv` | 修复后进入 `data/output/inspection/morocco/qgis/<run_id>/` | `BROKEN_WORKSPACE` |

## 三、QGIS 工程修复条件

- 使用相对路径；
- QGZ、GPKG、标注 CSV 放在同一可移动 run 目录；
- 打开时 13 个图层数据源均有效；
- CSV 编码、HANDLE 类型和几何图层连接正常；
- README 记录 QGIS 版本、源数据、构建日期和用途；
- 修复前保留原 QGZ 哈希 `7C2E58BF8E48B8E94BCABD6406A252EF8266594A30C8537A48D35790FAE01D22`。
