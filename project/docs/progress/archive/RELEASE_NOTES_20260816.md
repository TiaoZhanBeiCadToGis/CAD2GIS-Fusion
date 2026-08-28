# CAD2GIS-Fusion 阶段发布说明（2026-08-16）

## 发布结论

本轮形成了摩洛哥与印尼两套可重复构建的模板式 QGIS 交付物，主流水线已经覆盖空间分区、证据回填、确定性拓扑修复、八层输出与 QGIS 样式。它仍是“待 GIS 组冻结 GT 的发布候选”，不是已证明达到某一真实正确率的正式验收版。

## 成品入口

- `project/data/output/final/Morocco/Shape/AGA_Morocco.qgz`
- `project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz`

两个目录均包含八层 Shapefile 文件族、QML、QMD、GeoPackage、审计报告和预览。旧 `final/AGA`、`final/Gorontalo` 仅是历史结构，本次 Git 变更将其删除。

## 主要改进

1. 物理区、原理图区、图例区、材料表和标题栏识别已进入主流水线；非物理区只供证据抽取。
2. 图层、块属性、邻近文字、图例、材料表、原理图可联合回填业务属性，且保留来源和置信度。
3. PBO/BOITE 的符号边界小间隙、PTECH 到 INFRASTRUCTURE 的小间隙可确定性修复；多候选和超阈值不盲猜。
4. FDT/Rack 不再被错误点化后拖动所有出缆。源矩形轮廓和多端口都被保留，QGIS 放缩不改变设备与线的相对关系。
5. 标签来自属性字段而非 CAD 文字图层，BOITE/PTECH 等重点图元保持地图单位无关的可读样式；CABLE 不重复贴 FO 文本。
6. 模板交付文件结构、QGIS 图层顺序、英文图例和在线底图已经统一。
7. 构建脚本实时输出阶段和耗时。此前印尼运行“像卡住”是因为耗时阶段没有控制台输出，并非死锁；实际主要时间消耗在 DWG 转换、DXF 全实体解析和空间分区。

## 验证结果

- 完整测试：`452 passed, 63 warnings`。
- 摩洛哥：FDT 关联线 7、独立源端口 7、端口落在源轮廓 7/7；BOITE 标签 47/47。
- 印尼：两处 FDT 各关联 3 条线；PTECH 167/167 位于 INFRASTRUCTURE 上。
- 两套 QGZ 经 PyQGIS 重载均无失效业务图层。

## 不足与风险

- 尚无冻结 GT，不能以“自动接受率”代替准确率。
- 印尼地理配准未获得权威证据。
- ZPM/ZNRO 空层是诚实结果；不能为追求八层非空而推断边界。
- 远程 XYZ 底图取决于网络、缓存、限流和服务端稳定性。
- 全量运行仍缺中间结果指纹缓存；大型 DWG 需分钟级时间。
- FDT 轮廓在严格 Point Shape 中通过 `COMMENT/FDT_WKT` 重建，是兼容方案而非最终 DDL 设计。
- 当前规则在摩洛哥/印尼做过回归，但跨国家泛化必须通过新国家图纸的局部图例、字段字典和抽检 GT 校准，不能声称零配置通用。

## 团队开发方法

仓库内 `skills/cad2gis-semantic-enrichment/` 是方法论真源，`AGENTS.md` 要求相关任务先加载该 Skill。新成员在仓库根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\project\scripts\install_codex_skill.ps1
```

修改规则或拓扑逻辑后至少运行：

```powershell
python -m pytest project/tests -q
python project/scripts/validate_current_deliveries.py
```

涉及 QGIS/FDT 轮廓时再运行 `project/scripts/validate_fdt_footprint.py`，并用 QGIS 人工查看两个固定 QGZ。
