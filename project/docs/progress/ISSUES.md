# 当前问题与验收缺口

> 更新时间：2026-08-28。只保留仍影响验收的问题；已完成和历史问题见 `CHANGELOG.md` 与 `archive/`。

## P0：必须在正式验收前解决

1. **缺少整图人工 ground truth**
   当前回归只能证明数量、结构、字段契约和指定拓扑断言稳定，不能证明全量要素正确率。需要按两国分别冻结源图哈希、对象清单、人工裁决和容差。

2. **Git 更新尚未提交**
   当前安全分支与远端 `develop/0-basic-environment` 的基提交均为 `a0ee133`，本轮代码、文档和两国交付仍在工作树。按 `GIT_SYNC_GUIDE.md` 先提交，再 fetch 核对；远端未前进时可按团队授权直接推送目标分支。

3. **新图泛化验收不足**
   现有自动回归集中在 Morocco/Indonesia 两张图。需要至少一张未参与规则开发的新图，检查未知层、区域划分、TOPOLOGY 优先级和八层空层行为。

## P1：语义和业务数据缺口

1. **Morocco IMB 服务关系**：17 个源 `Imm xx` 对象全部保留并具有自动派生的服务关系；`Imm 08` 的局部两面歧义已由全局唯一一一匹配消解至 `PBO-AGA-ALB-TR2-241`。这些关系仍待 GIS 人工签字；对象身份不能被误当成 BOITE 的 `MODE_POSE=IMMEUBLE` 证据。
2. **服务区边界**：两国 ZPM/ZNRO 各 1 个是规则生成候选，不是运营商权威边界。
3. **业务字段 NULL**：运营商、地址、产品、状态、规格等字段缺少来源。保持 NULL 是正确行为；不得用项目名或邻近对象伪填。
4. **Indonesia DMPH 锚点**：43 个 FAT/PTECH 共点属于业务语义，不应被“所有 PTECH 必须落在 INF”类通用检查误报或移动。
5. **跨布局冲突**：共享 HANDLE 被多个视口显示时，仍需继续扩充 DMPH 父树和 TOPOLOGY 正反样本。

## P2：工程与交互技术债

1. **远程底图延迟**：标签钩子已与瓦片渲染解耦，但 OSM/Google 下载和 QGIS 主线程绘制仍受网络影响，需要弱网性能基线。
2. **Shapefile 字段限制**：字段名截断、字符编码和 Point/footprint 双重表达依赖 QMD/QML/证据字段；GPKG 是更完整的审计载体。
3. **候选值模型**：`CODE_CANDIDATE`、服务区 candidate 和 provenance 已存在，但尚未统一成跨八层的正式状态机。
4. **增量构建**：大型 DWG 重跑仍以全量流水线为主，缺少基于源文件哈希和阶段缓存的增量复用。
5. **QGIS Python 环境**：普通 Python 无法导入 `qgis`；生成/验收 QGZ 必须使用 QGIS Python，文档和 CI 仍需自动发现环境。

## 已关闭的争议

- FDT/Rack 不再归 BOITE，一律归 SITE。
- FDT 最终不显示大黑箱；源 footprint/端口只作证据。
- Sling Wire、Drop Duct、Feeder Cable Route 属 CABLE 的明确子类，INF 不作未知 CABLE 兜底。
- 有 TOPOLOGY 布局时先识别拓扑，再用后续图层微调。
- 自动接受率不再作为人工正确率表述。
