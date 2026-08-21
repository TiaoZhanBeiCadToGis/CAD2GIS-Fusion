# AGA 标注批次分析与问题清单

## 一、现有批次

| 批次 | 行数 | 标签分布 | 生命周期状态 | 说明 |
|---|---:|---|---|---|
| `inspection/v1/sample.csv` | 73 | 空65、正确1、不确定5、错误2 | `ARCHIVED` | 早期不完整批次 |
| `inspection/v2/sample.csv` | 99 | 正确46、不确定46、错误7 | `ARCHIVED` | 已被 v3 扩样覆盖 |
| `inspection/v3/sample.csv` | 130 | 正确46、不确定46、错误7、空31 | `SUPERSEDED` | 合并扩样但仍有空白 |
| `inspection/v3/sample_heuristic.csv` | 130 | 正确61、不确定46、错误23 | `IN_REVIEW` | AI/规则预标，不等于人工冻结真值 |
| 外部 `校对试验.xlsx` | 130 | 正确62、不确定40、空28 | `IN_REVIEW` | 与 heuristic 版本有 29 个 HANDLE 标签不同 |
| `inspection/v3/校对3.0_utf8.csv` | 48 | 正确30、错误8、不确定10 | `IN_REVIEW` | 局部人工校对，未与 130 条主表完成合并 |
| `inspection/v4/校对4.0.csv` | 59 | 正确49、不确定10 | `SUPERSEDED` | 已被 4.0.1 二次修改替代 |
| `inspection/v4/校对4.0.1.csv` | 59 | 正确46、不确定13 | `IN_REVIEW` | 当前最完整复核结果之一，但缺冻结 manifest 和双人签字 |

这里的 `正确/错误` 表示对系统预测的判断，不等同于每行都具备独立的标准类别标签。

## 二、必须解决的问题

| ID | 问题 | 主责 | 完成标准 | 状态 |
|---|---|---|---|---|
| AGA-GT-001 | 锁定源 CAD 和生成配置 | 技术负责人 | 记录 CAD、配置、样本 SHA-256 和代码版本 | `PENDING` |
| AGA-GT-002 | 解释 `校对试验.xlsx` 与 v3 的 29 条差异 | GIS/数据组 | 每个 HANDLE 选定最终结论并记录证据 | `PENDING` |
| AGA-GT-003 | 合并 v3、校对3.0 和 v4.0.1 的覆盖关系 | 算法/开发 + GIS/数据 | 输出 HANDLE 级版本对照表，不丢弃冲突 | `PENDING` |
| AGA-GT-004 | 补齐错误样本正确类型 | GIS/数据组 | `IS_CORRECT=0` 均有 CORRECT_TYPE/CODE/NOTE | `PENDING` |
| AGA-GT-005 | 复核不确定样本 | GIS/数据组 | 能判断的转为 0/1；仍为 2 的有 QGIS 证据和原因 | `PENDING` |
| AGA-GT-006 | 修复可移植 QGIS 工程 | 移动人员或开发 | 所有 datasource 相对且可打开 | `PENDING` |
| AGA-GT-007 | 双人复核并冻结 | GIS/数据组 + 技术负责人 | manifest 完整、accuracy 可复算、进入 ground_truth | `PENDING` |

## 三、开发消费边界

- v1—v4 当前只能用于历史误差分析和规则候选，不得称为最终 ground truth。
- heuristic 标签不能替代人工确认；其价值是减少人工优先级筛选成本。
- `IS_CORRECT=2` 默认排除 accuracy 分母，但必须在报告中同时披露数量和占比。
- 只有冻结 manifest 中列明的文件才能用于正式 before/after 曲线和答辩指标。
- 规则回写必须能追溯到错误 HANDLE、正确目标和 GIS 判断依据。
