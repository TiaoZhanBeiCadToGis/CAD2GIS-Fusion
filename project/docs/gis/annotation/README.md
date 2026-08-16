# GIS 人工标注工作流

> 状态：现行规范入口  
> 适用对象：GIS/数据组、辅助标注人员、算法与开发组  
> 数据范围：摩洛哥、印尼及后续 CAD→GIS 数据集

## 文档

1. [人工标注流程与判断规则](./01_人工标注流程与判断规则.md)
2. [版本冻结与开发交接规范](./02_版本冻结与开发交接规范.md)

数据集专属图层含义和例外不写入通用规范：

- 摩洛哥 AGA：[`../morocco/`](../morocco/README.md)
- 印尼 Gorontalo：[`../indonesia/`](../indonesia/README.md)

## 数据流

```text
sample_for_inspection.py
        ↓ GENERATED
data/output/inspection/<country>/<run_id>/
        ↓ GIS 人工判断
      IN_REVIEW
        ↓ 组内复核 + 指标复算
       FROZEN
        ↓
data/ground_truth/<country>/<dataset_version>/
        ↓
开发回归、accuracy、错误分析和规则改进
```

## 责任边界

- GIS/数据组对业务语义、人工标签和证据负责。
- 算法与开发组对样本生成、标签消费、规则实现和自动测试负责。
- 技术负责人审核版本、数据契约、回归和跨 profile 影响。
- 队长批准正式指标和对外表述。

人工标注不是把机器预测重新抄一遍。无法独立判断时必须标记不确定，不用强制分类制造虚高正确率。
