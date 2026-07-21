# 开源插件参考：CAD to GIS Converter (v1.4.0)

> 本目录存放开源 QGIS 插件 **CAD to GIS Convert** 的源代码，作为本项目的参考实现。
> 本项目**不依赖**该插件的任何代码，所有核心逻辑已在 `cad2gis/` 中独立实现。

---

## 一、插件基本信息

| 项目 | 内容 |
|------|------|
| 名称 | CAD to GIS Convert |
| 版本 | 1.4.0 |
| 作者 | Mingyi Hsu |
| 许可证 | GPL-3.0-or-later |
| 仓库 | https://github.com/skyflying/CAD_to_GIS_QGIS_Plugin |
| QGIS版本 | 3.22+ (测试于 3.28 LTR) |
| 定位 | QGIS Processing 插件，提供 GUI 界面的 CAD→GIS 格式转换 |

---

## 二、插件架构

```
cad_to_gis_convert/
├── __init__.py                  ← QGIS插件入口
├── plugin.py                    ← 插件注册/注销
├── provider.py                  ← Processing Provider 注册
├── alg_cad_to_gis_convert.py   ← Processing Algorithm 封装
├── ui_dialog.py                 ← PyQt5 对话框（图层预览+参数设置）
├── metadata.txt                 ← QGIS 插件元数据
├── LICENSE                      ← GPL-3.0
├── README.md                    ← 插件自述
├── icons/
│   └── icon.ico
└── services/
    ├── __init__.py
    ├── conversion_service.py    ← ★ 核心转换逻辑（1200+行）
    ├── dwg_support.py           ← DWG→DXF格式转换
    ├── augment.py               ← TEXT/MTEXT/INSERT属性提取
    └── deps.py                  ← ezdxf可用性检测
```

### 2.1 核心模块说明

#### `services/conversion_service.py`（核心，约1200行）

插件的最核心文件，包含完整的CAD→GIS转换流水线：

**公开接口：**

| 函数 | 功能 | 本项目是否使用 |
|------|------|:---:|
| `precise_convert()` | 主入口：DXF/DWG → GeoDataFrame分组 | NO |
| `write_outputs()` | 输出GPKG/SHP/GeoJSON | NO |

**内部实现（可供参考的关键算法）：**

| 函数 | 功能 | 参考价值 |
|------|------|---------|
| `_precise_convert_ezdxf()` | ezdxf路径：逐实体解析+INSERT处理 | 中 — 本项目用ezdxf独立实现，逻辑不同 |
| `_convert_ogr_fallback()` | OGR路径：GDAL/OGR读取DXF | 低 — 本项目不使用OGR路径 |
| `_merge_lines_robust()` | 鲁棒线段合并（grid-snap + linemerge） | 高 — 断线连接算法可参考 |
| `_merge_lines_graph()` | 图论贪心缝合（端点聚类） | 高 — 复杂线网合并可参考 |
| `_grid_snap_lines()` | 端点网格对齐 | 中 — 预处理层几何修复参考 |
| `_coords_to_geom()` | 坐标序列→Shapely几何 | 低 — 本项目有独立路由逻辑 |
| `_extract_block_meta()` | INSERT元数据提取 | 中 — block_attrs提取方式可对比 |
| `_assign_block_instance_ids()` | INSERT实例ID分配（STRtree近邻） | 中 — 空间索引使用方式参考 |
| `_collapse_gc_preserve_multis()` | GeometryCollection降维 | 低 — 特定于OGR路径 |
| `_normalize_bucket_geoms()` | 按桶类型校准几何 | 低 — 本项目用不同的输出结构 |
| `_sanitize_fields_for_driver()` | 字段名清洗（GPKG兼容） | 低 — 本项目用GeoPandas直写 |

**`precise_convert()` 的处理流程：**

```
输入：DXF/DWG文件路径 + 参数
  │
  ├── 检测ezdxf可用性
  │   ├── 可用 → _precise_convert_ezdxf()
  │   └── 不可用 → _convert_ogr_fallback()
  │
  ├── ezdxf路径：
  │   ├── 逐实体遍历modelspace
  │   ├── INSERT处理：
  │   │   ├── keep-merge模式：展开virtual_entities() → 线段收集 → 合并
  │   │   └── explode模式：展开为独立实体
  │   ├── 非INSERT：_precise_rows_from_entity() → 坐标→几何
  │   └── 输出：Dict[(layer, geom_type), GeoDataFrame]
  │
  └── OGR路径：
      ├── 两次打开DXF（inline + no-inline）
      ├── SQL按图层过滤
      ├── 线段按INSERT实例分组合并
      └── 输出：Dict[(layer, geom_type), GeoDataFrame]
```

#### `services/dwg_support.py`（约160行）

DWG→DXF格式转换，逻辑与本项目 `cad2gis/dwg_converter.py` 几乎一致：

| 函数 | 功能 | 本项目对应 |
|------|------|----------|
| `find_oda()` | 查找ODA File Converter | `dwg_converter.find_oda()` — 逻辑相同 |
| `find_libredwg()` | 查找LibreDWG | `dwg_converter.find_libredwg()` — 逻辑相同 |
| `convert_with_oda()` | ODA转换 | `dwg_converter.convert_with_oda()` — 逻辑相同 |
| `convert_with_libredwg()` | LibreDWG转换 | `dwg_converter.convert_with_libredwg()` — 逻辑相同 |
| `detect_dwg_converter()` | 检测可用工具 | `dwg_converter.detect_dwg_converter()` — 逻辑相同 |
| `dwg_to_temp_dxf_auto()` | 自动选择工具转换 | `dwg_converter.dwg_to_dxf()` — 逻辑相同 |

**差异：** 本项目的 `dwg_converter.py` 增加了 `DWGConvertError` 异常类型（继承自项目自定义异常层次），其余逻辑为同一作者思路的独立复写。

#### `services/augment.py`（约187行）

TEXT/MTEXT和INSERT属性的额外提取：

| 函数 | 功能 | 本项目是否使用 |
|------|------|:---:|
| `collect_annotations_and_blocks()` | 提取TEXT/MTEXT为独立点层 + INSERT属性 | NO |
| `attach_block_transform_to_buckets()` | 将INSERT变换参数附加到最近几何 | NO |

**与本项目的差异：**

| 设计点 | 开源插件 | 本项目 |
|--------|---------|--------|
| TEXT提取 | 独立点层 `{layer}_TEXT` | 标注空间关联子模块（annotation_processor.py），做空间连接赋属性 |
| INSERT处理 | 只提取属性标签+变换参数 | "位置重采集"：提取插入点+方向角+属性 [STD-06][STD-08] |
| 输出结构 | 按图层分组独立桶 | 固定字段+JSON兜底的双层结构 [STD-18] |

#### `services/deps.py`（约15行）

仅一个函数 `ensure_ezdxf_safe()`，检测ezdxf是否可用。本项目不使用。

#### UI层

| 文件 | 功能 | 本项目是否使用 |
|------|------|:---:|
| `ui_dialog.py` | PyQt5对话框（文件选择+图层预览+参数设置） | NO |
| `plugin.py` | QGIS插件注册/注销 | NO |
| `provider.py` | Processing Provider注册 | NO |
| `alg_cad_to_gis_convert.py` | Processing Algorithm封装 | NO |

本项目计划实现自己的QGIS插件（`qgis_plugin/`），UI设计不同。

---

## 三、与本项目的关系

### 3.1 总体定位

```
本项目 (cad2gis/)                    开源插件 (docs/references/cad_to_gis_convert/)
─────────────────────                ──────────────────────────────────────────────

六层流水线：                          QGIS格式转换插件：
  层1 输入解析                         直接CAD→GIS格式转换
  层2 预处理                           无
  层3 语义映射                         无
  层4 人机协同                         无
  层5 GIS输出                          GPKG/SHP输出
  层6 检查报告                         无

核心创新：LLM语义理解                  纯格式转换，无语义理解
```

**开源插件是"格式转换器"，本项目是"语义转换器"。** 开源插件只解决"DXF/DWG里的几何怎么变成GIS格式"，本项目解决"这些几何代表什么、属于什么类型、符合什么标准"。

### 3.2 为什么不复用开源插件的代码

| 冲突点 | 开源插件行为 | 本项目要求 | 冲突程度 |
|--------|------------|-----------|---------|
| INSERT图块 | keep-merge：展开内部图元并合并为线 | "位置重采集"：只取插入点 [STD-06] | **根本冲突** |
| 唯一标识 | 不暴露Handle，用自增索引 | Handle作为唯一ID [STD-01] | **根本冲突** |
| 闭合多段线 | 直接按几何类型转POINT/LINE/POLYGON | 保守处理：LineString + is_closed [STD-07] | **逻辑冲突** |
| XData扩展属性 | 完全不读 | 按appid+index解析，CASS特殊处理 [STD-09] | **缺失** |
| 方向角 | 不提取 | 提取orientation（正北0°顺时针）[STD-08] | **缺失** |
| 标注关联 | 独立点层 | 空间连接赋属性 | **逻辑不同** |
| 输出结构 | 按图层/几何类型分多个桶 | 固定字段+JSON兜底双层结构 [STD-18] | **结构不同** |

**结论：** 开源插件的 `precise_convert()` 输出不包含Handle、XData、方向角等关键字段，且INSERT展开逻辑与本项目冲突，因此**不能作为本项目的输入层使用**。

### 3.3 本项目独立实现的对照

| 开源插件函数 | 本项目对应模块 | 关系 |
|------------|-------------|------|
| `precise_convert()` | `cad2gis/input_parser.py` | 从头用ezdxf实现，逻辑不同 |
| `dwg_to_temp_dxf_auto()` | `cad2gis/dwg_converter.py` | 逻辑相同，独立复写 |
| `collect_annotations_and_blocks()` | `cad2gis/annotation_processor.py` | 设计目标不同 |
| `write_outputs()` | `cad2gis/output_writer.py` | GeoPandas直写，结构不同 |
| 无 | `cad2gis/preprocessor.py` | 本项目独有 |
| 无 | `cad2gis/rule_engine.py` | 本项目独有 |
| 无 | `cad2gis/llm_engine.py` | 本项目独有 |
| 无 | `cad2gis/semantic_mapper.py` | 本项目独有 |
| 无 | `cad2gis/active_learning.py` | 本项目独有 |
| 无 | `cad2gis/design_checker.py` | 本项目独有 |

---

## 四、可参考的算法

虽然不直接调用，但以下算法在后续开发中值得参考：

### 4.1 线段合并算法（`_merge_lines_robust` + `_merge_lines_graph`）

**适用场景：** 预处理层（`preprocessor.py`）的断线连接功能

开源插件实现了两种合并策略：
1. **鲁棒合并**：grid-snap端点对齐 → `unary_union` → `linemerge`
2. **图论缝合**：端点按容差分桶 → 贪心遍历构建路径

本项目 `preprocessor.py` 中的 `merge_broken_lines()` 可参考此算法实现。

### 4.2 INSERT实例ID分配（`_assign_block_instance_ids`）

**适用场景：** 标注空间关联（`annotation_processor.py`）的近邻匹配

使用 `STRtree` 空间索引按block_name分组查找最近INSERT点，自动学习匹配半径。本项目在做标注→图元空间连接时可参考此思路。

### 4.3 几何降维（`_collapse_gc_preserve_multis`）

**适用场景：** 输入解析层的几何规范化

将 GeometryCollection 递归拆分为 POINT/LINE/POLYGON 三类，保留 Multi 类型不拆散。

---

## 五、如何使用本参考代码

### 5.1 作为算法参考

```python
# 参考：断线合并算法
# 文件：docs/references/cad_to_gis_convert/services/conversion_service.py
# 函数：_merge_lines_robust()、_merge_lines_graph()

# 在 cad2gis/preprocessor.py 中实现 merge_broken_lines() 时，
# 可以参考这些算法的实现思路，但不要直接 import
```

### 5.2 作为对比基准

开源插件的 `precise_convert()` 可以作为**消融实验的基线**：
- 消融配置A（纯规则引擎）的对比对象
- 验证本项目在格式转换层面的正确性

### 5.3 作为独立QGIS插件安装

开源插件本身仍可独立安装到QGIS中使用：

1. 将 `docs/references/cad_to_gis_convert/` 目录复制到 QGIS 插件目录
2. QGIS → Plugins → Manage and Install Plugins → 启用 "CAD To GIS Convert"
3. 使用其 GUI 界面做基础的 CAD→GIS 格式转换

这与本项目的 `qgis_plugin/` 不冲突，两者独立运行。

---

## 六、不建议参考的部分

| 功能 | 原因 |
|------|------|
| `_precise_convert_ezdxf()` 的INSERT处理 | 展开内部图元 → 与 [STD-06] 冲突 |
| `_coords_to_geom()` 的闭合判断 | 直接转Polygon → 与 [STD-07] 冲突 |
| `write_outputs()` 的字段清洗 | 会破坏双层结构 [STD-18] |
| OGR路径 (`_convert_ogr_fallback`) | 不暴露Handle，且GDAL依赖重 |
| `ui_dialog.py` | 本项目自定义UI |

---

## 七、版本历史

| 版本 | 日期 | 变更 |
|------|------|------|
| 1.4.0 | 2025-09-05 | 修复GPKG导出问题 |
| 1.3.0 | 2025-09-05 | 修复OGR使用问题，优化性能 |
| 1.2.1 | 2025-09-02 | 减少迭代处理，优化性能 |
| 1.2.0 | 2025-09-01 | 修复bug，支持OGR和ezdxf |
| 1.1.0 | 2025-08-22 | 提取TEXT/MTEXT属性，保留block属性，支持spline和hatch |
| 1.0.0 | 2025-08-18 | 初始发布 |
