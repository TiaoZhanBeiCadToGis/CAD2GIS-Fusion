# 下一步开发安排

> 本文档记录待开发任务的具体分解，每项任务需达到"拿到就能写代码"的粒度。
> 状态：🔴 阻塞（等外部输入）| 🟡 可开发（不依赖外部数据）| ✅ 已完成

> ✅ **测试基础设施已就绪（2026-07-21）**：`tests/` 13 文件 141 用例 + `pytest.ini` + `conftest.py`，每层有固定输入输出样例（golden）。运行(venv 在同级 `../../cadTogis/.venv`):`PYTHONIOENCODING=utf-8 ../../cadTogis/.venv/Scripts/python.exe -m pytest tests/ -q`。详见 CHANGELOG #36-37。任务 1-10 代码层面均已完成。

---

## 一、当前可开发（不依赖外部输入）

### 任务1：preprocessor.py — 预处理层

**优先级**：高
**依赖**：models.py（已完成）、input_parser.py输出（已完成）
**目标**：输入 List[CADPrimitive] → 输出 PrecheckReport + 清洗后 List[CADPrimitive]

**具体子任务**：

| # | 函数 | 功能 | 参照标准 | 预计行数 |
|---|------|------|---------|---------|
| 1.1 | `precheck_quality(primitives, source_file)` | 遍历所有图元，检测5类问题，返回PrecheckReport | [STD-16] | ~80 |
| 1.2 | `fix_geometries(primitives, precheck_report)` | 根据预检报告执行可自动修复的项 | [STD-16] | ~60 |
| 1.3 | `fix_closed_polyline(prim, config)` | 根据图层名关键词/面积阈值决定闭合线→面 | [STD-07] | ~40 |
| 1.4 | `create_hole_polygon(shell, holes)` | 外轮廓.difference(内轮廓)→带洞多边形 | [STD-17] | ~20 |
| 1.5 | `merge_broken_lines(primitives, tolerance)` | 合并首尾距离<阈值的LINE | [STD-16] | ~50 |
| 1.6 | `remove_duplicates(primitives)` | 基于Handle去重（同Handle只保留一个） | [STD-16] | ~20 |
| 1.7 | `reproject(primitives, src_epsg, tgt_epsg)` | pyproj坐标转换→CGCS2000 | [STD-16] | ~30 |
| 1.8 | `preprocess(primitives, config)` | 主入口：串联步骤0-4 | — | ~30 |

**验证方式**：构造测试用的CADPrimitive列表（含已知的闭合线、重复实体等），验证precheck_report和修复结果

### 任务2：rule_engine.py — 规则引擎

**优先级**：高
**依赖**：models.py（已完成）、config/layer_mapping.csv（初版已有）
**目标**：输入 CADPrimitive → 输出 RuleMatch

**具体子任务**：

| # | 函数 | 功能 | 参照标准 | 预计行数 |
|---|------|------|---------|---------|
| 2.1 | `load_mapping_tables(config)` | 从AppConfig加载两张映射表到内存索引 | [STD-12] | ~40 |
| 2.2 | `build_layer_index(mappings)` | 构建 source_layer→List[LayerMappingRow] 的查找字典 | [STD-12] | ~20 |
| 2.3 | `build_encoding_index(mappings)` | 构建 source_code→EncodingMappingRow 的查找字典 | [STD-12] | ~20 |
| 2.4 | `match_by_layer(prim, layer_index)` | 图层名精确匹配 + n:1聚合匹配 | [STD-13] | ~30 |
| 2.5 | `match_by_xdata(prim, encoding_index)` | 从XData中提取CASS编码查表 | [STD-09] | ~30 |
| 2.6 | `match_by_text(prim, text_rules)` | 文字模式正则匹配 | [STD-13] | ~25 |
| 2.7 | `match_by_geometry(prim, geom_rules)` | 几何类型+闭合状态+面积匹配 | [STD-13] | ~30 |
| 2.8 | `evaluate_filter(prim, condition)` | 解析filter_condition字符串（"area>50"） | [STD-13] | ~30 |
| 2.9 | `resolve_one_to_many(prim, matched_rows)` | 1:n映射：按filter_condition过滤 | [STD-13] | ~20 |
| 2.10 | `match(prim, config)` | 主入口：按优先级依次尝试4种匹配，返回最佳RuleMatch | — | ~40 |

**验证方式**：用layer_mapping.csv的10条规则，构造匹配/不匹配的CADPrimitive，验证RuleMatch输出

### 任务3：annotation_processor.py — 标注空间关联

**优先级**：中
**依赖**：models.py（已完成）、input_parser.py的annotations输出
**目标**：将TEXT/MTEXT标注的空间信息关联到邻近图元

**具体子任务**：

| # | 函数 | 功能 | 参照标准 | 预计行数 |
|---|------|------|---------|---------|
| 3.1 | `classify_annotation(text)` | 6种正则分类（容量/名称/规格/编号/结构/楼层） | 技术路线3.6 | ~25 |
| 3.2 | `spatial_join(annotations, features, max_distance)` | STRtree近邻搜索 | 技术路线3.6 | ~40 |
| 3.3 | `apply_to_features(features, annotation_map)` | 将解析后的标注属性写入feature.attributes | 技术路线3.6 | ~20 |

### 任务4：llm_engine.py — LLM语义引擎

**优先级**：中
**依赖**：models.py、config/llm_prompts.yaml（已完成）、.env（已有API key）
**目标**：对低置信度实体调用LLM增强

**具体子任务**：

| # | 函数 | 功能 | 参照标准 | 预计行数 |
|---|------|------|---------|---------|
| 4.1 | `build_llm_prompt(prim, standard_schema, prompt_template)` | 填充prompt模板 | [STD-15] 技术路线3.7 | ~30 |
| 4.2 | `call_llm(prompt, config)` | 调用OpenAI兼容API | [STD-15] | ~30 |
| 4.3 | `parse_llm_response(response_text)` | 解析JSON响应+校验 | — | ~30 |
| 4.4 | `enhance(prim, config)` | 主入口：构建prompt→调用→解析→返回SemanticResult | — | ~20 |

**注意**：需要先安装 `openai` 包

### 任务5：semantic_mapper.py — 双引擎融合

**优先级**：高（核心模块）
**依赖**：rule_engine.py + annotation_processor.py + llm_engine.py
**目标**：融合规则引擎+LLM结果，输出带置信度的SemanticResult

**具体子任务**：

| # | 函数 | 功能 | 参照标准 | 预计行数 |
|---|------|------|---------|---------|
| 5.1 | `apply_rule_engine(prim, config)` | 调用rule_engine.match()，得到RuleMatch | [STD-14] | ~15 |
| 5.2 | `apply_llm_if_needed(prim, rule_confidence, config)` | 置信度<0.6时触发LLM | [STD-15] | ~20 |
| 5.3 | `fuse_results(prim, rule_result, llm_result)` | 规则优先+LLM补充的融合策略 | [STD-14] | ~40 |
| 5.4 | `handle_cross_layer_combination(prims, config)` | n:m跨图层组合映射 | [STD-13] 技术路线3.4 | ~50 |
| 5.5 | `map_all(primitives, annotations, config)` | 主入口：遍历所有图元，返回List[SemanticResult] | — | ~40 |

### 任务6：output_writer.py — GIS输出

**优先级**：中
**依赖**：models.py、semantic_mapper输出
**目标**：输出双层结构GeoJSON/GPKG/SHP

**具体子任务**：

| # | 函数 | 功能 | 参照标准 | 预计行数 |
|---|------|------|---------|---------|
| 6.1 | `build_gis_feature(prim, sem_result)` | CADPrimitive+SemanticResult→GISFeature | [STD-18] | ~30 |
| 6.2 | `write_geojson(features, output_path)` | GeoJSON输出（固定字段+JSON兜底） | [STD-10][STD-18] | ~40 |
| 6.3 | `write_gpkg(features, output_path)` | GeoPackage输出 | [STD-18] | ~30 |
| 6.4 | `write_output(features, output_path, format)` | 主入口：按格式分发 | — | ~15 |

### 任务7：topology_builder.py — 拓扑构建

**优先级**：中低
**依赖**：models.py
**目标**：从线要素构建网络拓扑（节点+边）

**具体子任务**：

| # | 函数 | 功能 | 参照标准 | 预计行数 |
|---|------|------|---------|---------|
| 7.1 | `extract_endpoints(lines)` | 提取所有线端点 | [STD-20] | ~20 |
| 7.2 | `_cluster_points(points, tolerance)` | 基于距离的聚类去重 | [STD-20] | ~40 |
| 7.3 | `build_topology(lines, tolerance)` | 4步法主入口 | [STD-20] | ~50 |

### 任务8：design_checker.py — 设计合理性检查

**优先级**：中低
**依赖**：models.py
**目标**：输出设计合理性检查报告

**具体子任务**：

| # | 函数 | 功能 | 参照标准 | 预计行数 |
|---|------|------|---------|---------|
| 8.1 | `check_completeness(semantic_results, required_types)` | 编码完整性检查 | [STD-19] | ~25 |
| 8.2 | `check_topology(gis_features)` | 自相交/空几何/重叠检测 | [STD-19] | ~30 |
| 8.3 | `check_conflicts(gis_features)` | 同位置多设备冲突 | [STD-19] | ~25 |
| 8.4 | `compare_precheck(precheck, post_fix)` | 预检vs修复后对比 | [STD-16] | ~20 |
| 8.5 | `generate_report(prims, results, precheck)` | 综合报告主入口 | [STD-19][STD-22] | ~40 |

### 任务9：pipeline.py — 总调度器

**优先级**：高（串联全流程的里程碑）
**依赖**：上述所有模块
**目标**：`python -m cad2gis.pipeline --input xx.dxf --output xx.geojson` 可运行

**具体子任务**：

| # | 函数 | 功能 | 预计行数 |
|---|------|------|---------|
| 9.1 | `run(input_path, output_path, config)` | 串联6层流水线 | ~60 |
| 9.2 | `__main__.py` | 命令行入口 | ~30 |

### 任务10：active_learning.py — 主动学习

**优先级**：低（产品化阶段）
**依赖**：pipeline.py、前端界面

**具体子任务**：

| # | 函数 | 功能 | 预计行数 |
|---|------|------|---------|
| 10.1 | `select_active_samples(results, threshold)` | 低置信度样本筛选 | ~15 |
| 10.2 | `apply_human_feedback(sample_id, correct_type, config)` | 人工确认回写映射表 | ~30 |
| 10.3 | `update_rules(feedback, config)` | 规则库增量更新 | ~25 |

---

## 二、🔴 阻塞任务（需要外部输入）

| 阻塞项 | 需要什么 | 解锁哪些任务 | 提供方式 |
|--------|---------|-------------|---------|
| **样本DXF文件** | 2-3个实际通信工程CAD图纸 | input_parser真实数据调试、全流程端到端验证 | 放入 `data/cad_input/` |
| **图层名清单** | 样本DXF中实际使用的图层名列表 | layer_mapping.csv补全、rule_engine测试 | 文本/截图 |
| **标准编码体系** | 通信设施完整编码+名称对照表 | LLM Prompt上下文、编码完整性检查、standard_code值域 | CSV/Excel |
| **CASS XData样例** | 含XData的实际DXF | XData解析逻辑验证、encoding_mapping.csv补全 | DXF文件 |
| **人工标注数据** | 300+样本的Ground Truth | kappa系数计算、误差分析、消融实验 | GeoJSON/CSV |

---

## 三、开发顺序建议（务实版）

```
现在就能做：
  任务1 (preprocessor) ──── 约330行，2-3天
  任务2 (rule_engine)  ──── 约285行，2-3天
  任务3 (annotation_processor) ── 约85行，0.5天
  任务4 (llm_engine)   ──── 约110行，1-2天
  任务5 (semantic_mapper) ─── 约165行，1-2天

拿到样本数据后：
  任务6 (output_writer)  ── 约115行，1天
  任务7 (topology_builder) ─ 约110行，1天
  任务8 (design_checker)  ── 约140行，1天
  任务9 (pipeline)       ─── 约90行，0.5天

产品化阶段：
  任务10 (active_learning)
  qgis_plugin/ + services/ + scripts/
```

**关键路径**：preprocessor → rule_engine → semantic_mapper → output_writer → pipeline

**建议**：任务1和任务2可以并行开发（无互相依赖），任务3和任务4也可以并行。
