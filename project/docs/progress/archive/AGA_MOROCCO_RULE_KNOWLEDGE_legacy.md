# 摩洛哥图纸转换知识库：版面、图例与业务对象

更新时间：2026-08-09

## 1. 当前结论

DXF 不是“已经分好 GIS 图层的数据集”，而是把业务对象、符号块、文字、表格、图例和图框混在一起的 CAD 载体。转换器必须先区分“业务对象”和“制图版面”，再做八大业务层映射。

当前八大标准业务层由 `config/layer_mapping.csv` 的主映射定义：

| CAD 语义 | GIS 层 | 典型几何 |
|---|---|---|
| IMB | IMB | Point |
| OLT Site / FTTS Site | SITE | Point |
| FDT / FAT / PBO / BlackBox / Fibre Optic Closure | BOITE | Point |
| Loose Cable / Micro Cable / ADSS Cable | CABLE | LineString |
| Manhole / CHAMBER | PTECH | Point |
| Micro Duct / Steel Pipe / Blockage | INFRASTRUCTURE | LineString |
| ZPM | ZPM | Polygon |
| ZNRO | ZNRO | Polygon |

`机房`是额外的面状业务类别，不应为了凑八层强行改成上述某一层。

## 2. 本次最小修复

### 2.1 块名优先于承载图层

`New Duct` 图层不再默认判为 PTECH，而判为 `INFRASTRUCTURE`。如果 INSERT 的块名包含 `FDT`、`FAT`、`CLOSURE`、`SLIMBOX` 或 `BLACKBOX`，块名规则优先，映射为 `BOITE`。

这解决了实际对象 `layer=New Duct, block_name=FDT1111` 被误判为 PTECH 的问题，同时没有把所有 `New Duct` 都改成箱体。

### 2.2 BOM 表格不再按单条短线判定

`BOM` 仍然允许短线在有业务证据时映射为 BOITE；但多个水平/垂直线或矩形形成密集正交网格时，预处理器会写入：

```text
BLOCK_ATTRS.layout_role = TABLE
BLOCK_ATTRS.layout_detector = orthogonal_grid
```

该图元保留在审计链中，但语义映射结果为 `IGNORED_LAYOUT`，不会进入 BOITE/CABLE/PTECH 等业务 GPKG 图层。这样可以处理 Cable FO 表、Version/Date 表、图例表和建筑/版面网格，且不依赖 AGA 的固定坐标。

### 2.3 Cable FO 表引线与 Rack/ODF 内部示意线

本次复核确认 36 条 `0` 层线的来源不是光缆：27 条是 9 张 Cable FO 表的竖线，另外 9 条是 Rack/FDT 到 ODF 的内部示意连接线。另有 9 条 `BOM` 斜线是表格到设备符号的引线，也不是 CABLE。

预处理器增加两类保守的几何角色标记：

```text
REFERENCE_LEADER   → Cable FO 表引线，过滤
INTERNAL_SCHEMATIC → 重复 ODF 框之间的内部示意线，过滤
```

检测依据是“表格网格/表格端点关系”和“重复同尺寸 ODF 面 + 连接线关系”，不是 AGA 固定坐标、颜色或单条短线长度。ODF 面本身不删除，仍输出为额外的 `机房` 面，并通过 `TEXT_LABELS` 保留 `ODF01`–`ODF07`；它不被强行塞进八大业务层。

### 2.4 空标准层显式写出

GPKG 现在会按照规则配置建立空的标准层。空层表示“本张图没有该类对象”，不表示转换器丢失了图层。未分类线仍保留为 `0`/`未分类线`，供人工复核，不冒充八大业务层。

## 3. AGA 实测结果

输入：`data/temp/AGA-Al Baraka TR2-含坐标系.dxf`（已保存的 DXF 中间文件；转换器来源以运行日志为准）

| 指标 | 修复后 |
|---|---:|
| 输入图元 / 文字标注 | 539 / 506 |
| 清洗后图元 | 579 |
| AGA 固定图例过滤 | 160 |
| 通用表格网格标记 | 235（BOM 208 + `0` 层 27） |
| Cable FO 表引线 / ODF 内部示意线 | 9 / 9 |
| 业务 GPKG 要素 | 173 |
| 自动接受 / 自动接受率 | 173 / 100%（确认业务对象分母） |
| 待复核 | 0（未确认对象保留在证据/版面层） |
| 综合健康评分 | 0.750 |
| 网络结构质量分项 | 0.950（无语义/几何/拓扑错误；1 个空标准层完整性项） |
| BOITE / CABLE / 机房 / 未分类线 | 95 / 71 / 7 / 0 |

修复后 GPKG 图层记录数：

```text
BOITE 95, CABLE 71, 机房 7, 0 0
IMB 0, SITE 0, PTECH 0, INFRASTRUCTURE 0, ZPM 0, ZNRO 0
```

关键断言：235 个 `TABLE`、9 个 `REFERENCE_LEADER`、9 个 `INTERNAL_SCHEMATIC` 图元中，0 个进入业务映射；`FDT1111` 映射为 `BOITE/4103011`；9 条表格引线没有再写入 CABLE；7 个 ODF 面仍可在 `机房` 图层中查看。

当前报告自动接受率为 `173/173 = 100%`，但它只表示已经确认属于业务对象的候选通过自动门禁；不能推导整份 1046 个 CAD entities 的真实正确率。报告仍有 3078 个验证错误，下一步必须用冻结样本和人工 ground truth 建立正确率基线。

## 4. 不应过拟合的规则边界

- 不用 AGA 坐标判断 FDT、PBO 或 Cable FO 表；坐标只允许作为单独的项目图例配置。
- 不把所有 `BOM` 短线删除；孤立短线仍需结合块名、文字、邻接关系和人工抽检。
- 不把所有 `New Duct` 判为 BOITE；只有块名明确表示箱体时才覆盖图层语义。
- 不把 ODF/Rack 内部示意线自动当 CABLE；在当前数据中按内部示意线过滤，但保留 ODF 面和文字标注用于复核。
- PBO 的 CAD 框在 GIS 中变为 Point 是合理的几何抽象，但必须保留 `TYPE`、容量、CODE、原始块名和文字标注等属性。

## 5. 可复用的外部参考

- QGIS FiberQ：开源 FTTH/GPON/FTTx 设计工具，适合参考网络对象、拓扑和 QGIS 工作流。
- ArcGIS Hub Telecommunication DXF：可用于比较通信设施 DXF 的对象组织方式；使用前需核对数据许可。
- netDxf：可参考 DXF 中 INSERT、属性、TEXT、MTEXT、Leader 及表格实体的读取边界。

这些项目可借鉴数据模型和验证思路，不能直接替代本项目对摩洛哥图纸的业务规则。
# CURRENT VERIFIED RUN (2026-08-09)

The following supersedes the earlier 95.95% trial figures. The canonical AGA run is stored under `data/output/final/AGA/`; the former validation directory is historical and archived locally.

- ODF01-ODF07 are all linked from CAD text to the seven ODF polygons; each has `ODF_ID`, `EQUIPMENT_TYPE=ODF`, and `CAPACITE=144`.
- `MICRO CABLE 144FO` is `UPSTREAM/TRANSPORT/FEEDER`; `MICRO CABLE 48FO` is `DOWNSTREAM/DISTRIBUTION`.
- Nine FDT-to-ODF gray schematic lines are retained in `SCHEMATIC_LINK` with relation attributes and are excluded from physical CABLE.
- All 506 CAD text annotations are retained in `CAD_TEXT`; 235 table-grid features and 9 table leaders are retained in `CAD_LAYOUT`.
- Business auto-conversion is **100% (173/173)** with zero review items; health is 0.750 and structural score is 0.950.

When an ODF label overlaps an outer frame, semantic linking uses the nearest polygon and chooses the smallest polygon on ties. This avoids frame geometry taking the ODF label and does not depend on AGA-specific coordinates.
# 2026-08-09 Legacy branch and text-preservation note

## Output cleanup override (2026-08-09)

The canonical AGA artifacts are now under `data/output/final/AGA/`:

- GPKG: `data/output/final/AGA/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg`
- Audit JSON: `data/output/final/AGA/AGA-Al Baraka TR2-含坐标系_report.json`

The earlier `validation_20260809_morocco_semantic_v3` path is historical and has been moved to `data/archive/output_cleanup_20260809/`. The latest run still reports 173 confirmed business features, 173/173 strict automatic acceptance, and health 0.750. This is not a whole-CAD accuracy claim; the report contains 3078 validation errors and 750 evidence features that must remain visible during review.

The legacy `CAD2GIS-Fusion-legend-recognition` branch was reviewed. Its reusable design idea is to preserve `TEXT/MTEXT`, INSERT attributes, and block transforms as independent evidence before spatial association. The current branch already implements this as `CAD_TEXT` and `CAD_LAYOUT`; the legacy business rules were not copied wholesale because they are less conservative around layout and generic geometry.

The latest AGA run proves that the DXF-to-GPKG path did not destroy text:

```text
TEXT=505, MTEXT=1
parsed_annotations=506
nonempty_annotations=506
preserved_as_cad_text_evidence=506
geometry_representation=POINT_anchor_with_TEXT_CONTENT
```

The POINT is the CAD insertion anchor. The readable value is the `TEXT_CONTENT` field in `CAD_TEXT`; QGIS must label that field to display the text. This is consistent with the GDAL DXF driver behavior, which exposes `TEXT/MTEXT` as POINT features with label style information.

Latest AGA artifacts:

- GPKG: `data/output/final/AGA/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg`
- Audit JSON: `data/output/final/AGA/AGA-Al Baraka TR2-含坐标系_report.json`
- Business output: 173 features, strict automatic acceptance 173/173, health 0.750.
- Evidence output: `CAD_TEXT` 506, `CAD_LAYOUT` 244, `SCHEMATIC_LINK` 9.
