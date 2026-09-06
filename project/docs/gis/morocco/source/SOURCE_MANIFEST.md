# Morocco 新增来源清单（2026-08-19）

## 关联 CAD 输入（TL 复核，2026-09-06）

| 类型 | 项目内位置 | 字节数 | SHA-256 | 状态 |
|---|---|---:|---|---|
| 源 DWG | `project/data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg` | 1,196,605 | `3B842E307EC19C90259A4B176B5A641FCE94D1E5C1B5BF46CB984CEDE89E3CCA` | `LOCKED_BY_TL`；当前正式包、AGA v31 与 final99 manifest 指向同一指纹 |
| 现存 DXF | `project/data/temp/morocco.dxf` | 18,951,396 | `4B4F3EEEB5A3F0181B4597A2202B58D1EC50C5D9D9D4C5798C1BB34343596112` | `INTERMEDIATE_NOT_AUTHORITY`；当前 manifest 未记录其转换 run 绑定 |

正式成果、AGA v31 设计输入和 final99 历史候选的用途与版本边界见 [GIS 复核基线清单](../../20260906_GIS复核基线与前置资料清单.md)。

| 文件 | 外部来源 | 项目内位置 | SHA-256 | 状态 |
|---|---|---|---|---|
| `qgis属性表字段获取与编写顺序表（初版，以EJA02为例）_20260819.xlsx` | `D:\挑战杯\2026年挑战杯\人工标注\` | 本目录 | `B38FCAE9AF29A0C1EB5BDF8BA9D59CB35494D8B93DAA78856D8DEC96E8025710` | `IN_REVIEW` |
| `qgis属性表字段获取与编写顺序表（完整版，以EJA02为例）_20260821.xlsx` | 团队版 `c270943` / GIS 资料 | 本目录 | `9A86F6A95AB968702FFAEB5FBBB232BA59DAB6C8162167A339BD437FCA758C1F` | `CANONICAL_REFERENCE`，仍需按实际图纸证据裁决字段值 |
| `qgis属性表字段获取与编写顺序表（补充版）.xlsx` | 已清理的本地 `work/` GIS 资料 | 本目录 | `1BD7885AA156916FC0FC508A85C198EFA8854B4D3CECC15A7483EF50E61E1FF0` | `SUPPLEMENTAL_REFERENCE`；保留为字段辅助证据 |

三份工作簿大小依次为 10,437、39,861、16,701 字节。初版和完整版基于 EJA02，补充版来自 GIS 工作资料；它们都不是 AGA 的已签字配置。字段填充必须结合 Golden、赛方规范和当前实体证据，无法证实时保留 NULL/候选状态。
