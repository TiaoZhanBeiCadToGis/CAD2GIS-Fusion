# 后续开发者交接：问题定位与解决方向（2026-08-09）

## 先读什么

1. `docs/progress/OUTPUT_CLEANUP_20260809.md`：当前输出目录、权威报告和指标定义。
2. `docs/progress/HANDOFF.md`：当前数字；文件上方“当前数字”优先于下方历史开发记录。
3. `docs/progress/ISSUES.md`：未解决问题和优先级。
4. `docs/progress/AGA_MOROCCO_RULE_KNOWLEDGE.md`、`INDONESIA_MIGRATION_REPORT.md`：两个 profile 的规则边界。

## 当前真实状态

| 数据集 | CAD entities | 已确认业务对象 | 自动接受 | 健康 | 不能误读为 |
|---|---:|---:|---:|---:|---|
| AGA 摩洛哥 | 1046 | 173 | 173/173 | 0.750 | 全量 CAD 正确率 100% |
| Gorontalo 印尼 | 6940 | 253 | 253/253 | 0.730 | 6940 个实体全部成为业务资产 |

100% 的分母是“已经由图层、块名、块属性、文字或空间上下文确认的业务候选”。被判定为表格、图例、标题栏、详图或证据的对象没有被强行塞入八大业务层。真实分类正确率尚未建立，必须通过冻结输入、人工标注和 Wilson 区间评估。

## 已经解决的部分

- `CAD_TEXT` 保留 `TEXT/MTEXT` 的插入锚点和 `TEXT_CONTENT`，文字没有在 DXF→GPKG 过程中消失。
- `CAD_LAYOUT` 保留图例、表格、标题栏、详图和无法确认的对象，避免版面元素污染业务层。
- 摩洛哥已识别 ODF01–ODF07、144FO，并将 Rack→ODF 灰线保存为 `SCHEMATIC_LINK`，不误作物理 `CABLE`。
- Cable FO 表竖线、表格网格和 ODF 内部示意线已经有过滤边界。
- 印尼 `SPLICING FDT`、`FDT LAYOUT` 的拼接结构和端口线只进入证据层；明确的 `FO 24 CORE`、`FO 48 CORE` 才进入 `CABLE`。
- 摩洛哥和印尼 profile 采用独立规则边界；修改一个 profile 后必须运行另一个 profile 的回归。

## 仍然存在的核心问题

### P0：验证闭环尚未完成

印尼 v6 主要是已有 DXF 的规则复跑，不是新的 DWG→DXF 全链路实验。需要确认转换器实际来源（AutoCAD、ODA 或 LibreDWG），重新保存中间 DXF，并在 QGIS 打开 canonical GPKG。

### P1：没有全量 ground truth

自动接受率不能证明分类正确。下一步要固定 AGA/印尼样本，按业务类型、原始图层、几何类型、置信度和 `RULE/LLM/REVIEW` 来源分层抽样，记录 `IS_CORRECT=0/1/2`，再计算人工正确率、召回率、混淆矩阵和 Wilson 95% CI。

### P1：实体覆盖仍不完整

印尼报告中仍有未支持的 `DIMENSION`、`LEADER`、`MULTILEADER`、`OLE2FRAME` 等 CAD entity。它们应有明确的“解析、转证据或丢弃原因”，不能直接当作业务对象，也不能静默计入正确率。

### P1：版面过滤还需要泛化

AGA 的图例过滤仍有历史坐标特征。后续应使用布局边界、密集网格、文本聚类、块属性和空间邻域建立可配置检测器，不能复制某一张图的固定 bbox 到所有国家或供应商。

### P2：LLM 还不是可信业务决策器

当前代码已有 `llm_engine.py`、prompt、缓存和低置信度触发接口，但当前两份报告不能宣称由 LLM 完成全量分类。正确接入方式是：

1. 确定性规则先处理高置信对象；
2. LLM 只处理低置信候选，输出标准类型、理由、置信度和证据引用；
3. 规则门禁检查允许的八大层、字段和空间关系；
4. 不满足阈值的结果进入 `CAD_LAYOUT`/复核队列；
5. 在审计 JSON 中记录 provider、model、prompt 版本、响应摘要和最终是否采纳。

## 修改代码时的验收标准

- 不以自动接受率单指标验收；至少同时报告业务候选数、自动接受数、复核数、证据数、未支持实体数、验证错误数和人工正确率。
- 新规则不能把表格、图例、标题栏、FDT 详图和 `SPLICING FDT/FDT LAYOUT` 结构提升为业务资产。
- 摩洛哥必须保持 ODF01–ODF07、上下游 CABLE、`SCHEMATIC_LINK` 和 Cable FO 表过滤；印尼必须保持 profile-local 的 FDT/FAT/Line/Core 版面边界。
- 运行全量测试：在 `project/` 下设置 UTF-8 环境后执行 `pytest -q`。
- 运行后只把交付物放入 `data/output/final/<dataset>/`；抽检放入 `data/output/inspection/`；历史结果放入本机归档，不以历史目录作为当前报告来源。

## 下一步推荐顺序

1. 关闭占用旧印尼 GPKG 的 QGIS/预览器，清理残留验证目录。
2. 用真实 DWG 完成印尼 DWG→DXF→GPKG 全链路并记录转换器。
3. 在 QGIS 中核对两个 canonical GPKG 的业务层和证据层。
4. 建立两个 profile 的冻结人工基线。
5. 处理未支持 entity 和版面过滤泛化。
6. 最后再接入可插拔 LLM，并做“规则-only vs LLM-assisted”消融实验。
