# 印尼 Gorontalo GIS 资料与开发交接

> 适用源图：`APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg`  
> 当前范围：Gorontalo 单图适配，不代表全部印尼项目  
> 当前状态：原始资料已归档；语义冲突和人工抽检待闭环

## 阅读顺序

1. [原始资料清单](./source/SOURCE_MANIFEST.md)：先确认资料版本和来源。
2. [三份资料使用说明与问题清单](./01_三份资料使用说明与问题清单.md)：理解能用什么、不能直接采用什么。
3. [图层语义确认与映射建议](./02_图层语义确认与映射建议.md)：开发人员查看规则候选、状态和落点。
4. [人工复核与开发交接清单](./03_人工复核与开发交接清单.md)：GIS 组登记裁决，开发组回填实现与测试。
5. [当前实现知识库](../../progress/INDONESIA_RULE_KNOWLEDGE.md)：核对 v6 已实现行为和真实回归数据。

## 使用边界

- `source/` 中的文件是证据副本，不是机器可执行配置。
- `CONFIRMED` 才能直接进入 Indonesia profile。
- `CONDITIONAL` 必须同时实现其空间、布局、块名或几何条件。
- `PENDING` 只能进入人工复核，不能为了提高自动率强制分类。
- 同一图层在业务区和详图区可能表示不同对象，图层名不是唯一判断依据。

## 当前最重要的结论

- XLSX 列出 111 个唯一图层，命名规律 DOCX 写 109 个，必须以锁定 DXF 的 `doc.layers` 统计消除差异。
- DOCX 称 `FO n CORE` 有 7 个，XLSX 实际列出 8 个芯数层。
- `Service Core`、`Expansion Core`、`Line`、`FDT STRUCTURE` 的业务语义与当前整层详图过滤存在冲突，必须用正反样本建立条件规则。
- EPSG 未知、块是否炸开未确认、反馈人和日期未填写，当前反馈尚不能视为签字冻结真值。
