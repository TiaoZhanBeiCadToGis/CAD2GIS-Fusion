> ⚠️ 已归档（2026-07-31）：阶段1对比历史记录，截至 #47
> 当前权威文档见 docs/README.md（文档地图）、docs/赛题定位与指标.md、docs/progress/HANDOFF.md。
> 本文件保留作历史参考，内容可能与当前实现不符，不要作为开发依据。

# 阶段1 并存对照(摩洛哥 AGA,两套同输入)

> ⚠️ **历史文档,截至 #47(2026-07-22)。** `alt_impl/` 已删除,命令示例不可运行。保留供对照记录追溯。
>
> 2026-07-22。把我们转的摩洛哥 AGA DXF 喂队友 pipeline,两套同输入对照。**不是精度评估**(无配对真值),是分类召回/输出形态/审计能力的横向对照。

## 输入

同一份:`data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg` → ODA 转 `data/temp/morocco.dxf`(19MB)
- 我们:`python -m cad2gis -i ...dwg -o data/output/AGA -f gpkg`
- 队友:`cd alt_impl/project && PYTHONPATH=src python -m cad2gis.cli ...dxf --output-dir data/output/teammate_compare`

## 对照结果

### 要素数与分类召回

| | 我们(AGA_guess 猜测8层) | 队友 |
|---|---|---|
| 总要素 | 739 | 238 |
| 分类成功 | 198(SITE2+BOITE101+CABLE87+PTECH3+INFRASTRUCTURE5) | 238(BOITE120+CABLE99+PTECH2+INFRASTRUCTURE17) |
| 未分类/丢弃 | 541(UNCLASSIFIED,保留) | 0(未匹配丢弃,版面过滤) |
| BOITE | 101 | 120(+19) |
| CABLE | 87 | 99(+12) |
| PTECH | 3 | 2(-1) |
| INFRASTRUCTURE | 5 | 17(+12) |
| IMB/SITE/ZNRO/ZPM | 0/2/0/0 | 0/0/0/0 |

**关键差异**:队友分类召回高 40 要素(238 vs 198),因版面过滤+子类型 taxonomy 更细(Slimbox/closure/FDT/FAT 全进 BOITE,*Cable*/*Pipe* 全进 CABLE/INFRASTRUCTURE)。我们 541 UNCLASSIFIED(BOM/BOEDER/outline/0/COMPASS)保留待定,队友直接过滤丢弃。

**设计哲学不同**:队友"干净输出"(未匹配丢弃,只留分类成功),我们"全保留"(UNCLASSIFIED 留着待配对数据验证)。各有利弊——队友输出干净但可能丢真要素,我们全保留但含噪音。

### 输出形态

| | 我们 | 队友 |
|---|---|---|
| 格式 | GPKG + Shapefile(双格式按8层分文件) | GPKG 单格式 |
| 图层 | 6标准+UNCLASSIFIED | 4层(BOITE/CABLE/PTECH/INFRASTRUCTURE) |
| 双层结构 | 固定字段+JSON兜底 | feature.attributes+5固定列 |
| HTML 报告 | ❌ 无 | ✅ morocco_report.html |
| JSON 审计报告 | ❌ 无(design_checker 仅内存) | ✅ morocco_report.json(1.2MB) |
| review_queue | ❌ 仅 review_required 标志 | ✅ 539 项独立队列 |
| CAD 图元审计 | ❌ 仅总数 | ✅ entity_inventory(分类计数+未支持清单) |

### 校验

| | 我们 design_checker | 队友 findings |
|---|---|---|
| 校验类 | 7类(文件/CRS/空图层/字段/孤立性/几何/数据逻辑) | schema required_field + code_unique + cable_endpoint |
| findings 数 | 1 ERROR(健康0.950) | 1192(required_field 1131 + code_unique 58 + endpoint 3) |
| 值域码表 | ✅ 8字段13码表 | ❌ 无 |
| 双向孤立性 | ✅ SITE↔ZPM/CABLE端点↔BOITE | 单向(只查引用存在) |
| 健康评分 | ✅ 0.950 | ❌ 仅计数 |
| 数据逻辑 | ✅ NB_FIBRE≤CAPACITE | ❌ 无 |

队友 1131 required_field 警告:队友 schema 每层有 required_fields(CODE/REF_PM/TYPE...),摩洛哥 AGA 这些字段大多空(CODE 提取率低)→ 大量必填缺失。口径比我们严(我们按 layer_fields.json rule_required)。

## 队友 CAD 图元审计(我们完全缺)

队友 entity_inventory(摩洛哥 AGA 原始 CAD 构成):
```
INSERT 108  LINE 140  LWPOLYLINE 254  POLYLINE 37  TEXT 505  MTEXT 1  OLE2FRAME 1(未支持)
```
总图元 ~1045。TEXT/MTEXT 506 是标注(不进要素正常)。LINE/LWPOLYLINE/POLYLINE 431 线图元里:队友认 116(CABLE99+INFRA17),我们认 92(CABLE87+INFRA5)。INSERT 108 块:队友大多归 BOITE(120 含部分)。

## 结论

1. **分类召回队友略高**(238 vs 198),但都是猜测无真值,差距不足以判优劣。根本瓶颈相同:图层名失配+CODE 提取率 9.9%(#53 白名单后 14.3%)。
2. **审计/可交付能力队友明显强**:HTML/JSON报告 + CAD图元审计 + review_queue,我们全缺——这是阶段2高优先移植项。
3. **设计哲学差异**:队友干净输出(丢未匹配),我们全保留(留UNCLASSIFIED)。融合时可配(默认全保留+可选过滤)。
4. **校验互补**:我们系统(7类+值域+评分+双向),队友声明式(rules.yaml DSL)。可共存。
5. **无配对数据(官方口径已厘清)**:4 份摩洛哥成品是相似 GIS 参考非配对真值,官方不会给配对数据(见 `docs/progress/ISSUES.md` §已厘清)。两套都无法验要素级精度——这是永久约束非待解卡点,对照只能停在 schema/分布/审计维度。

## 阶段2 移植优先级(基于本对照确认)

| 优先级 | 项 | 本对照验证 |
|---|---|---|
| 高 | CAD 输入审计(entity_inventory) | ✅ 队友 108/140/254 分类计数+OLE2FRAME 未支持,我们全缺 |
| 高 | HTML/JSON 审计报告 | ✅ 队友 1.2MB JSON + HTML,我们仅 stdout |
| 高 | review_queue 独立队列 | ✅ 队友 539 项,我们仅标志 |
| 中 | 版面过滤(图框/图例) | ✅ 队友过滤使召回+40,我们 541 UNCLASSIFIED 含噪音 |
| 中 | 子类型 taxonomy | ✅ 队友 BOITE 多 19(细认 Slimbox/closure) |

## 复现

```bash
# 转 DXF(队友只吃 DXF)
ODA_CONVERTER=D:/Tools/... ../../cadTogis/.venv/Scripts/python -c "from cad2gis.dwg_converter import dwg_to_dxf; import shutil; shutil.move(dwg_to_dxf('data/cad_input/AGA...dwg'), 'data/temp/morocco.dxf')"

# 我们
python -m cad2gis -i data/cad_input/AGA...dwg -o data/output/AGA -f gpkg

# 队友(借我们 .venv,PYTHONPATH=src 隔离同名包)
cd alt_impl/project && PYTHONPATH=src python -m cad2gis.cli ../../data/temp/morocco.dxf --output-dir ../../data/output/teammate_compare --verbose
```
