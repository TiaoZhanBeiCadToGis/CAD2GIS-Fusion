# Morocco AGA GIS 资料与人工标注

> 数据集：`AGA-Al Baraka TR2-含坐标系.dwg`  
> 当前状态：存在多轮历史标注，尚未形成统一 `FROZEN` ground truth  
> 开发入口：本目录；外部 `人工标注/` 仅作留档

## 文档

1. [资料权威来源与外部留档索引](./SOURCE_INDEX.md)
2. [AGA 标注批次分析与问题清单](./AGA标注批次分析与问题清单.md)
3. [通用人工标注规范](../annotation/README.md)

## 当前结论

- 4 份术语、块属性和图例资料已经在 `data/reference/field_specs/` 有逐字节一致的权威副本。
- `data/output/inspection/v1`—`v4` 是不同阶段的 AGA 标注/校验批次，不应只按最新文件名覆盖旧版本。
- 当前没有满足双人复核、源文件指纹和 manifest 要求的冻结标签，因此 `data/ground_truth/morocco/` 暂不存放标签文件。
- 外部 `校对试验.xlsx` 是部分标注的中间工作簿；外部 145 条 CSV 是已被项目内标注版本替代的空白输入。
- 外部 QGZ 数据源不完整，在修复前不能作为团队复核入口。
