# GIS 待处理资料（2026-08-17）

## 已确认口径

- CSV 版本顺序：`校对4.0.1(1).csv`（最新完成体）→ `校对3.0.csv`（上一完成体）。
- `inspection_aga_clean_20260807_二次核对.csv` 为未完成问题样本，不得作为 ground truth。
- 上传 CSV 已统一为 UTF-8 BOM；转码前后行列与单元格值已校验一致。
- 两份 QGZ 因外部 GPKG/绝对路径依赖未补齐，本批不上传。
- 《通信基建拓扑关系说明》DOCX/MD 重叠，本批仅保留 MD。
- 未进入正式目录的文件继续保留在 `gis_pending`；正式迁入 reference / inspection / ground_truth 前仍需业务复核。

## 合并去重记录（2026-08-26）

合并到 `develop/0-basic-environment` 时，以下待处理副本与仓库正式位置文件的 Git 对象哈希完全一致，因此只保留正式位置版本。此处记录映射，不再重复保存二进制副本。

| 已移除的待处理副本 | 保留位置 | Git blob |
|---|---|---|
| `01_标准与业务参考/BOITE.docx` | `project/docs/references/八个图层分析/BOITE.docx` | `3e94144bf11b` |
| `01_标准与业务参考/CABLE.docx` | `project/docs/references/八个图层分析/CABLE.docx` | `e6d042db8d95` |
| `01_标准与业务参考/IMB.docx` | `project/docs/references/八个图层分析/IMB.docx` | `ed3189f11010` |
| `01_标准与业务参考/INFRASTRUCTURE.docx` | `project/docs/references/八个图层分析/INFRASTRUCTURE.docx` | `515c26918126` |
| `01_标准与业务参考/PTECH.docx` | `project/docs/references/八个图层分析/PTECH.docx` | `23c7bcce5dec` |
| `01_标准与业务参考/SITE.docx` | `project/docs/references/八个图层分析/SITE.docx` | `bce58cf51914` |
| `01_标准与业务参考/ZNRO.docx` | `project/docs/references/八个图层分析/ZNRO.docx` | `b040b3201143` |
| `01_标准与业务参考/ZPM.docx` | `project/docs/references/八个图层分析/ZPM.docx` | `f61eb7e64d23` |
| `01_标准与业务参考/CAD图例中英文对照表.docx` | `project/data/reference/field_specs/CAD图例中英文对照表.docx` | `50eeb446b711` |
| `01_标准与业务参考/PS法语对照表属性参考词条(4).xlsx` | `project/data/reference/field_specs/PS法语对照表属性参考词条(4).xlsx` | `b00954873926` |
| `01_标准与业务参考/块属性记录.xlsx` | `project/data/reference/field_specs/块属性记录.xlsx` | `3beb2e714514` |
| `01_标准与业务参考/有问题字段校对.xlsx` | `project/data/reference/field_specs/有问题字段校对.xlsx` | `7c4b55e37d24` |
| `01_标准与业务参考/法语 CAD 图层翻译与资产类型对照表(3).xlsx` | `project/data/reference/field_specs/法语 CAD 图层翻译与资产类型对照表(3).xlsx` | `2ca5f1b1e475` |
| `02_流程方案与问题清单/印尼CAD图层校验规则适配_GIS组反馈清单初版.docx` | `project/docs/gis/indonesia/source/印尼CAD图层校验规则适配_GIS组反馈清单初版.docx` | `283deee42773` |

## 推荐处理顺序

1. 以 4.0.1 为最新人工完成版本，3.0 用于版本回溯与差异分析。
2. 将未完成问题样本中的失败原因转为 issue，不计入准确率真值分母。
3. 业务参考资料确认权威版本后再拆入 `data/reference` 或配置目录。
4. 需要改规则或代码时，先附原始证据、预期映射和回归样本。
