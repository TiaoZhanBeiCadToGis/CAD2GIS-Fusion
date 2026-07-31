> ⚠️ 已归档（2026-07-31）：v2 路线图，部分内容与当前实现不符
> 当前权威文档见 docs/README.md（文档地图）、docs/赛题定位与指标.md、docs/progress/HANDOFF.md。
> 本文件保留作历史参考，内容可能与当前实现不符，不要作为开发依据。

# CAD2GIS 开发路线图（v2）

> 基于完整技术路线方案重新思考。核心变化：理清与开源插件的关系、明确开发阻塞项、给出务实可执行的开发顺序。

---

## 一、核心矛盾：技术路线 vs 开源插件

技术路线描述的是一个**从零构建的六层流水线**，但项目里已有一个功能完整的开源QGIS插件（`cad_to_gis_convert` v1.4.0）。两者的处理逻辑存在根本性冲突：

| 设计点 | 技术路线要求 | 开源插件实际行为 | 冲突程度 |
|--------|-------------|-----------------|---------|
| INSERT图块 | "位置重采集"：只取插入点 | keep-merge模式：展开内部图元并合并为线 | **根本冲突** |
| 唯一标识 | Handle作为图元唯一ID | 不暴露Handle，用自增索引 | **根本冲突** |
| 闭合多段线 | 保守处理：LineString + is_closed标记 | 直接按几何类型转POINT/LINE/POLYGON | **逻辑冲突** |
| XData | 按appid+index解析，CASS特殊处理 | 完全不读XData | **缺失** |
| 方向角 | 提取orientation（正北0°顺时针） | 不提取方向角 | **缺失** |
| 语义映射 | 无（开源插件只做格式转换） | 无 | 一致 |
| 标注关联 | 空间连接赋属性 | augment.py只提取TEXT/MTEXT为独立点层 | **逻辑不同** |
| 输出结构 | 固定字段+JSON兜底字段 | 按图层/几何类型分多个GPKG layer | **结构不同** |

**结论：开源插件的转换逻辑（`conversion_service.py`）不能作为本项目的输入层使用。** 它的输出（按图层分组的GeoDataFrame）缺少Handle、XData、方向角等关键字段，无法支撑后续语义映射。

### 正确的调用关系

```
本项目代码                                    开源插件代码（参考，不调用）
─────────────────                            ──────────────────────────────

cad2gis/input_parser.py ─────────────────►  docs/references/cad_to_gis_convert/
                                             │  （仅作算法参考，不import）
cad2gis/dwg_converter.py ────────────────►  │  dwg_support.py 的逻辑
                                             │  （已独立复写，不依赖）
cad2gis/output_writer.py ────────────────►  │  write_outputs() 的写入逻辑
                                             │  （已用GeoPandas直写，不依赖）
                                             │
                                             │  ❌ 不调用 precise_convert()
                                             │  ❌ 不调用 augment.py
                                             │  ❌ 不使用其解析逻辑
```

**input_parser.py 必须用 ezdxf 从头实现DXF解析**，才能提取Handle、XData、方向角等字段。开源插件只提供两个工具函数：DWG转DXF、文件写入。

---

## 二、重新定义的文件结构和职责

### 2.1 核心流水线（cad2gis/）

```
cad2gis/
├── __init__.py
├── models.py                ← 数据模型（阶段0定稿，所有模块依赖）
├── config.py                ← 配置加载（读取config/*.csv/*.yaml/*.json）
├── exceptions.py            ← 自定义异常
├── context.py               ← 流水线上下文（跨模块状态传递）
├── utils.py                 ← 通用工具
│
├── input_parser.py          ← 层1：CAD输入解析（用ezdxf从头实现）
│   ├── parse_dxf()                  入口：读取DXF→List[CADPrimitive]
│   ├── route_by_geometry()          几何类型4路路由
│   ├── extract_entity()             Handle+图层+颜色+线型提取
│   ├── handle_insert_entity()       INSERT位置重采集（只取插入点）
│   ├── handle_closed_polyline()     闭合多段线保守处理
│   ├── extract_orientation()        方向角提取（正北0°顺时针）
│   ├── read_xdata()                 XData按appid+index解析
│   └── extract_text_and_blocks()    文字标注+图块属性提取
│
├── preprocessor.py          ← 层2：预处理
│   ├── precheck_quality()           源数据质量预检（修复前诊断）
│   ├── fix_geometries()             几何修复主入口
│   ├── fix_closed_polyline()        闭合多段线→面决策
│   ├── create_hole_polygon()        带洞多边形
│   ├── merge_broken_lines()         断线连接
│   ├── remove_duplicates()          重复实体删除
│   └── reproject()                  坐标转换→CGCS2000
│
├── rule_engine.py           ← 层3a：规则引擎
│   ├── load_mapping_tables()        加载两张映射表（CSV）
│   ├── match_by_layer()             图层名精确/模糊匹配
│   ├── match_by_geometry()          几何类型+闭合状态匹配
│   ├── match_by_text()              文字模式正则匹配
│   ├── match_by_xdata()             XData/CASS编码查表
│   └── resolve_mapping()            映射类型分发（1:1/1:n/n:1/n:m）
│
├── llm_engine.py            ← 层3b：LLM语义引擎
│   ├── build_llm_prompt()           提示词构建（含标准分类体系）
│   ├── call_llm()                   调用OpenAI兼容API
│   └── parse_llm_response()         JSON响应解析+校验
│
├── annotation_processor.py  ← 层3：标注空间关联
│   ├── classify_annotation()        标注分类（6种正则）
│   ├── spatial_join()               空间连接（STRtree近邻）
│   └── apply_to_features()          属性赋值
│
├── semantic_mapper.py       ← 层3c：双引擎融合
│   ├── ConfidenceFramework          N₁∧N₂∧R⇒W置信度框架
│   ├── fuse_results()               规则+LLM结果融合
│   ├── handle_cross_layer()         跨图层组合映射（n:m）
│   └── select_unmatched()           筛选未匹配实体
│
├── active_learning.py       ← 层4：人机协同
│   ├── select_active_samples()      低置信度样本筛选（<0.6）
│   ├── apply_human_feedback()       人工反馈回写映射表
│   └── update_rules()               规则库增量更新
│
├── output_writer.py         ← 层5：GIS输出
│   ├── build_gis_feature()          CADPrimitive+SemanticResult→GISFeature
│   ├── write_geojson()              双层结构GeoJSON
│   ├── write_gpkg()                 GeoPackage输出
│   └── write_shapefile()            Shapefile输出
│
├── topology_builder.py      ← 层6：拓扑构建
│   ├── build_topology()             端点→节点→边
│   └── _cluster_points()            端点聚类去重
│
├── design_checker.py        ← 层6：设计合理性检查
│   ├── generate_report()            综合报告生成
│   ├── check_completeness()         编码完整性检查
│   ├── check_topology()             拓扑问题检查
│   ├── check_conflicts()            空间冲突检测
│   └── error_analysis()             三维度八分类误差
│
└── pipeline.py              ← 总调度器
    └── run()                         串联1→6层完整流水线
```

### 2.2 配置文件（config/）

```
config/
├── layer_mapping.csv         ← 表1：要素重分类分层对照表（★ GIS组维护）
├── encoding_mapping.csv      ← 表2：编码转换映射表（★ GIS组维护）
├── default_rules.json        ← 默认规则集（文字模式、几何模式）
├── llm_prompts.yaml          ← LLM提示词模板
└── default_config.yaml       ← 全局配置（路径、模型、阈值）
```

### 2.3 服务层与界面

```
services/
├── __init__.py
├── conversion_api.py         ← FastAPI服务（Web端入口）
└── llm_service.py            ← LLM调用封装（API key管理、缓存）

qgis_plugin/
├── __init__.py
├── plugin.py                 ← 插件主入口
├── ui_converter.py           ← 转换主界面
├── ui_active_learning.py     ← 主动学习交互界面
└── ui_design_report.py       ← 设计健康报告界面

scripts/
├── __init__.py
└── batch_convert.py          ← 命令行批量转换
```

---

## 三、开发顺序（重新梳理）

### 关键认知：没有数据就没有开发

开发的最大风险不是代码难度，而是**没有实际CAD数据来验证**。因此开发顺序必须围绕"尽早用真实数据跑通"来组织。

```
阶段0：基础设施（1-2天）
│  models.py + config.py + exceptions.py + utils.py
│  config/default_config.yaml（骨架，后续迭代）
│  产出：数据协议定稿，所有模块可import
│
阶段1：输入解析（3-5天）  ← 最关键，决定后续一切
│  input_parser.py
│  依赖：models.py + ezdxf + dwg_converter
│  产出：给定DXF→List[CADPrimitive]，含Handle/XData/方向角
│  ★ 必须有样本DXF文件才能开发此模块
│
阶段2：预处理（2-3天）
│  preprocessor.py
│  依赖：input_parser输出
│  产出：precheck报告 + 几何修复后的CADPrimitive
│
阶段3：规则引擎（3-5天）  ← 语义映射的基线
│  config/layer_mapping.csv + config/encoding_mapping.csv
│  rule_engine.py + annotation_processor.py
│  依赖：preprocessor输出 + 映射表
│  产出：规则引擎能完成1:1/1:n映射，输出SemanticResult
│  ★ 必须有映射表数据才能开发此模块
│
阶段4：语义融合（2-3天）
│  semantic_mapper.py
│  依赖：rule_engine + annotation_processor
│  产出：置信度计算 + 双引擎融合框架（LLM部分先mock）
│
阶段5：输出层（2-3天）
│  output_writer.py + topology_builder.py + design_checker.py
│  依赖：semantic_mapper输出
│  产出：双层结构GeoJSON/GPKG + 拓扑 + 检查报告
│
阶段6：端到端流水线（1-2天）
│  pipeline.py + context.py
│  依赖：上述所有模块
│  产出：python -m cad2gis.pipeline --input xx.dxf --output xx.gpkg 可运行
│  ★ 里程碑：首个端到端Demo
│
阶段7：LLM集成（3-5天）
│  llm_engine.py + services/llm_service.py + config/llm_prompts.yaml
│  依赖：pipeline.py + .env（API key已有）
│  产出：低置信度实体自动调用LLM增强
│
阶段8：人机协同+产品化（5-7天）
│  active_learning.py + qgis_plugin/ + services/ + scripts/
│  依赖：完整pipeline
│  产出：Web确认界面 + QGIS插件 + 批量转换脚本
│
阶段9：验证+文档（3-5天）
│  tests/ + 消融实验 + 验证报告
│  产出：kappa系数 + 误差分析 + 演示视频
```

**总工时估算：22-38天（1人全职），团队并行可压缩至2-3周**

---

## 四、与开源插件的关系

**本项目完全解耦，不调用开源插件的任何代码。**

开源插件已移至 `docs/references/cad_to_gis_convert/`，作为参考实现保留，但不是本项目的依赖。详见 `docs/references/README.md`。DWG→DXF转换已在 `cad2gis/dwg_converter.py` 中独立实现。

### 4.2 不使用的部分

| 函数/模块 | 原因 |
|----------|------|
| `precise_convert()` | 不暴露Handle、XData、方向角；INSERT展开逻辑与本方案冲突 |
| `_precise_convert_ezdxf()` | 同上，闭合多段线直接转面，不保守处理 |
| `_convert_ogr_fallback()` | OGR路径不提取Handle |
| `collect_annotations_and_blocks()` | 只提取为独立点层，不做空间关联赋属性 |
| `write_outputs()` | 字段清洗会破坏双层结构 |
| `dwg_to_temp_dxf_auto()` | 已在dwg_converter.py中独立实现，开源插件已移至 docs/references/ |
| `ui_dialog.py` / `plugin.py` | 本项目自定义QGIS插件UI |

### 4.3 output_writer.py 的实现选择

output_writer使用GeoPandas直接写入，不调lib。保证双层结构（固定字段+JSON兜底字段）不被开源插件的字段清洗逻辑破坏。

---

## 五、必须外部输入的内容（按阻塞优先级）

### 5.1 立即阻塞（没有就无法开始阶段1）

| # | 内容 | 为什么阻塞 | 给谁 | 格式 |
|---|------|-----------|------|------|
| **1** | **2-3个样本DXF文件** | input_parser.py必须用真实数据开发调试；没有数据写出来的代码无法验证 | 放入 `data/cad_input/` | DXF（DWG也行，但DXF优先） |
| **2** | **样本文件的图层清单** | 告诉我你的DXF里有哪些图层名，我才能设计layer_mapping.csv | 文本/截图 | 图层名列表 |
| **3** | **目标标准编码体系** | LLM Prompt需要完整分类体系做上下文；编码完整性检查依赖它；standard_code字段的值域 | config/ | 编码+名称对照表 |

### 5.2 阻塞阶段3（规则引擎）

| # | 内容 | 为什么阻塞 | 格式 |
|---|------|-----------|------|
| **4** | **要素重分类分层对照表** | 规则引擎的核心驱动，没有映射表规则引擎输出全空 | config/layer_mapping.csv |
| **5** | **编码转换映射表** | CASS编码→标准编码，XData解析依赖它 | config/encoding_mapping.csv |

**关于映射表的务实建议**：先给一份覆盖5-10个常见类型的初版，后续通过人机协同闭环逐步补全。不必等到映射表100%完整才开发。

### 5.3 阻塞阶段7（LLM集成）

| # | 内容 | 为什么阻塞 |
|---|------|-----------|
| **6** | **LLM提示词模板** | 决定LLM调用效果，需要和标准分类体系一起设计 |
| **7** | **含CASS扩展数据的DXF样例** | XData解析逻辑需要真实数据验证appid和index结构 |

### 5.4 验证阶段需要

| # | 内容 | 说明 |
|---|------|------|
| **8** | **300+样本人工标注** | kappa系数+误差分析，各类型均衡分布 |
| **9** | **FME/GDAL对比结果** | 消融实验基线对比 |

---

## 六、我现在可以立即开始做的事

即使没有外部输入，以下工作可以立刻推进：

| 模块 | 内容 | 依赖 | 预计时间 |
|------|------|------|---------|
| `models.py` | 按技术路线定义所有数据类 | 无 | 0.5天 |
| `config.py` | 配置加载框架（CSV/YAML/JSON） | 无 | 0.5天 |
| `exceptions.py` | 自定义异常层次 | 无 | 0.5天 |
| `utils.py` | 通用工具函数 | 无 | 0.5天 |
| `input_parser.py` | 骨架代码（用ezdxf读DXF的基本流程） | 无 | 1天 |
| `config/default_config.yaml` | 全局配置骨架 | 无 | 0.5天 |
| `tests/test_models.py` | 数据模型单元测试 | models.py | 0.5天 |

**但input_parser的调试、规则引擎的开发、端到端验证都卡在样本数据上。**

---

## 七、关键风险重新评估

| 风险 | 严重程度 | 应对 |
|------|---------|------|
| **无样本DXF数据** | 🔴 致命 | 必须先获取，否则无法开发调试 |
| **映射表空白** | 🔴 高 | 先用5-10条规则启动，LLM+人机协同补全 |
| **开源插件不兼容** | 🟢 已解决 | 完全解耦，DWG转换独立实现，不调用lib/任何代码 |
| **XData结构未知** | 🟡 中 | 先实现通用解析，拿到真实数据后适配CASS |
| **LLM成本** | 🟢 低 | 只对低置信度实体调用；.env已配置PPIO API |
| **人工标注工作量** | 🟡 中 | 主动学习筛选+分阶段标注 |
