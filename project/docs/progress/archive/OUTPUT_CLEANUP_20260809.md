# 输出目录整理与口径统一（2026-08-09）

## 1. 本次改进范围

本次工作只整理输出物和文档口径，不改变转换算法。整理目标是让项目输出结构与 `CAD2GIS-Fusion-basic-env` 的约定一致：最终交付物进入 `data/output/final/`，抽检材料进入 `data/output/inspection/`，历史运行结果进入可恢复归档，不再把每一次试验目录伪装成最终结果。

对比老项目后确认，老项目的 `data/output/` 也只保留 `final/`、`inspection/` 和少量抽检文件；它的历史 AGA/印尼结果同样不是八大业务层的完整成果，因此不能把老项目的目录整洁误认为业务质量已经达标。

## 2. 当前权威目录

```text
project/data/output/
├─ final/
│  ├─ AGA/
│  │  ├─ AGA-Al Baraka TR2-含坐标系_report.json
│  │  ├─ AGA-Al Baraka TR2-含坐标系_report.html
│  │  ├─ gpkg/AGA-Al Baraka TR2-含坐标系.gpkg
│  │  └─ shapefile/
│  └─ Gorontalo/
│     ├─ APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO_report.json
│     ├─ APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO_report.html
│     ├─ gpkg/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.gpkg
│     └─ shapefile/
└─ inspection/
   ├─ v1/
   ├─ v2/
   └─ v3/
```

顶层的 `inspection_*.csv`/`inspection_*.json` 与 `CAD2GIS-Fusion-basic-env` 保持一致，属于旧抽检流程的兼容副本；它们不是最终转换结果，本次没有误删。

摩洛哥转换后的 DXF 中间文件保存在 `project/data/temp/AGA-Al Baraka TR2-含坐标系.dxf`；它是可复核的中间产物，不属于最终 GPKG 输出。

旧的 `validation_*`、重复报告、旧 `final/AGA` 和旧 `final/Gorontalo` 已移至：

```text
project/data/archive/output_cleanup_20260809/
```

归档是可恢复的，便于追溯，不应再作为当前指标来源。印尼旧 v6 GPKG 仍被外部程序占用，所以 `data/output/validation_20260809_indonesia_profile_v6/` 暂时保留为一个残留目录；关闭 QGIS、文件预览器或其他持有该 GPKG 的程序后再移动即可。

`data/archive/output_cleanup_20260809/` 和 `data/temp/*.dxf` 是本机复核材料，已加入忽略规则，不作为 GitHub 的最终交付内容。

## 3. 当前结果与正确口径

| 数据集 | CAD 实体总数 | 已确认业务对象 | 自动接受 | 报告自动率 | 健康指数 | 主要限制 |
|---|---:|---:|---:|---:|---:|---|
| 摩洛哥 AGA | 1046 | 173 | 173 | 100% (173/173) | 0.750 | 不是 1046 个实体全部成为业务资产；验证错误 3078 |
| 印尼 Gorontalo | 6940 | 253 | 253 | 100% (253/253) | 0.730 | 不是 6940 个实体全部成为业务资产；验证错误 3835 |

这里的“报告自动率”严格定义为“已经确认属于业务对象的候选中，自动接受的比例”。它不是整张 CAD 的真实正确率，也不是召回率。分母不能用筛选后的候选数替代 CAD 全量实体；真实正确率仍需要人工标注的 ground truth 和抽检混淆矩阵。

当前业务层的空缺也必须如实保留：空层表示源图没有足够证据确认该类资产，不允许为了让八层都有数据而制造对象。

## 4. 本次改进的具体内容

1. 将最新的摩洛哥语义 v3 和印尼 profile v6 结果提升到 `data/output/final/AGA/` 与 `data/output/final/Gorontalo/`。
2. 将多次历史验证目录、重复报告和旧中间文件移入带日期的可恢复归档，避免 QGIS 或文档误读旧结果。
3. 为报告、DXF 中间文件和归档增加忽略规则，防止下一次运行再次污染 `data/output/` 顶层。
4. 统一文档中的权威路径，并明确“确认业务对象自动接受率”与“真实转换正确率”的区别。
5. 保留 `CAD_TEXT`、`CAD_LAYOUT`、`SCHEMATIC_LINK` 等证据层，确保被过滤的图例、表格、详图和功能连接仍可追溯，而不是静默丢弃。

## 5. 重大意义

这次整理解决的是实验可复现性和指标可信度问题：以后看到 `final/` 就知道那是当前交付候选，看到 `inspection/` 就知道那是抽检材料，看到 `archive/` 才是历史实验。它不会自动把 100% 变成真实正确率，但消除了“旧结果覆盖新结果”和“用更小分母制造高自动率”的风险，为下一步建立正确率基线创造了条件。

## 6. 下一步工作方向

### P0：先完成闭环验证

- 关闭占用印尼旧 GPKG 的 QGIS/预览程序，移走残留 `validation_20260809_indonesia_profile_v6` 目录。
- 在 QGIS 中打开 `final/AGA` 和 `final/Gorontalo` 的 GPKG，逐层核对业务层、`CAD_TEXT`、`CAD_LAYOUT` 和证据数量。
- 对印尼真实 DWG 重新执行 DWG→DXF→GPKG 全链路；当前 v6 主要证明了已有 DXF 的规则链，不能夸大为新的 DWG 转换器实验。

### P1：建立真实正确率基线

- 从摩洛哥和印尼各抽取固定空间窗口，人工标注 TP、FP、FN、TN 或对象级混淆矩阵。
- 分别报告实体保留率、业务对象召回率、业务分类准确率、几何质量和语义证据保留率。
- 任何 profile 的自动率都必须同时报告分子、分母、候选生成规则和未确认对象数。

### P1：继续提升泛化能力

- 对 `DIMENSION`、`LEADER`、`MULTILEADER`、`OLE2FRAME` 等未支持实体建立显式处理策略。
- 把图例、标题栏、表格、详图和模型空间拆成可配置的版面过滤器，不使用某一张图的固定坐标。
- 将 `TEXT/MTEXT`、块名、图层名、块属性和空间邻域纳入可解释的证据评分，并把低置信对象送入 `CAD_LAYOUT` 或复核队列。

### P2：工程化与可插拔语义引擎

- 建立 profile 注册表和留出图纸集，验证摩洛哥/印尼规则不会互相污染。
- 设计可插拔 LLM provider：LLM 只能提出候选语义或解释证据，最终写入八大业务层必须经过确定性规则、置信度阈值和审计记录。
- 继续保留 QGIS 图层样式、标签和审计报告，避免把 LLM 输出当成不可追溯的黑盒结论。
