# 同源转换对比

实验日期：2026-10-23。使用同一印尼 Gorontalo、摩洛哥 Al Baraka 原图，对比 FiberWeave 与七种开源转换路径；[输入摘要、固定版本和参数](evidence/comparison-20261023/provenance.json)、[逐对象判定](evidence/comparison-20261023/manual-decisions.json)、[完整分项结果](evidence/comparison-20261023/scores.json) 随源码保留。

## 已观察到的优势

FiberWeave 的优势集中在**通信资产语义、可查询的业务关系、源证据追溯和后续审查设计**。通用方法能完成图元迁移，但未配置同口径通信规则，不能用导出图元数量代替业务资产质量。

| 同一印尼原图，原生流程实跑 | FiberWeave | Mola 固定版本 |
|---|---:|---:|
| 冻结样本分类与物理纳入判定 | 54/54 | 39/54 |
| 住户有效引用服务箱 | 682/682 | 0/682 |
| 业务光缆有效引用光学端点 | 43/43 | 0/179 |
| 被误列为光缆的吊线分段 | 0 | 40 |

“有效引用”表示引用可解析，不表示现场关联已核实；43 条业务光缆与 179 个输出分段粒度不同。Mola 本轮实际重跑，以上不是旧历史成果替代当前运行。原生流程补验见 [quality-metrics.json](evidence/comparison-20261023/quality-metrics.json)。

![通信业务关系对比](evidence/comparison-20261023/figure-business-advantage.png)

两图合并的冻结样本：101 个物理对象中分类正确 100 个，23 个非物理对象全部正确排除，合计 **123/124（99.19%）**。这是既有开发图纸的回顾性样本，另有 8 条无法唯一映射的排除标注；不是陌生图盲测、整图召回率或赛题最终准确率。唯一原表冲突另见 [源证据裁定](evidence/comparison-20261023/source-adjudication.json)，严格分数保留未追改。

印尼 **170/170** 尺寸标注符合整数米舍入；这验证标注读取和数值规则，不证明测量精度。摩洛哥交付保留 **17/17** 住户服务箱引用及 **25/25** 光缆光学端点引用。三个学校的正式 CODE 仍缺失，不能以 HANDLE 或学校名称填成正式编号。

## 比较设置与限制

七种路径为 GDAL/OGR、QGIS 原生导入、CAD To GIS Convert、CAD to GIS Studio、02CadGis、runker54/cad2gis、Mola CAD2GIS。各自版本与上游 URL 均记录在 provenance。按其实际支持的输入和配置执行，几何、文本、语义分别评价。

- 摩洛哥为带 GEODATA 的本地网格，仅指定 EPSG 不等于应用本地变换。FiberWeave 自动读取变换；Studio 显式输入旋转、缩放、平移的正对照也成功。因此优势是自动化程度，不能说其他工具没有转换能力。
- Mola 摩洛哥源快照导出成功，自动业务接入在 CRS 候选选择处停止；源快照没有被当作完整业务交付。
- 通用方法可保留更多原始文字；FiberWeave 主业务层精简文字，完整解释依赖源证据回放。保留数量与业务可读性分别报告。
- 耗时只作单次运行记录。纯图元转换与完整交付计算范围不同，不能据此宣称相对提速或人工节时。
- 二维图示重合、来源匹配及小残差不能代替实测控制点。原图保真、光预算/接续、共同风险/可用容量、电力交越/净距四类专业检查仍可能待核。

[印尼全图对照](evidence/comparison-20261023/figure-indonesia-comparison.png) · [摩洛哥全图对照](evidence/comparison-20261023/figure-morocco-comparison.png) · [样本与排除说明](evidence/comparison-20261023/evaluation-cases.json) · [标注恢复正对照](evidence/comparison-20261023/label-recovery-control.json)

## 复核与复跑

上述 JSON/CSV 可复核已发布的分子、分母和判断。完整原输出、共同 DXF、16 个对照 QGIS 工程及 PDF/Excel 在本地历史证据归档中保存，不将重复二进制纳入 Git。`project/scripts/benchmark_conversion_methods.py`、`score_conversion_benchmark.py`、`benchmark_native_quality.py` 保留实验方法；全量重跑还需恢复脚本指定的原始实验目录与固定上游依赖，小型摘要不是独立可执行证据包。
