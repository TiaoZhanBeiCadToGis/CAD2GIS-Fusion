# CAD2GIS — 电信工程 CAD 智能转 GIS

> **作品全称**：智绘融通——面向通信基建的 CAD 到 GIS 智能语义转换与轻量审查系统
>
> 通信工程 CAD 图纸（DWG/DXF）→ 标准 GIS 要素的智能转换，面向 FTTH 光纤到户网络。
> 挑战杯竞赛项目。六层流水线 + 规则主链/可插拔 LLM 增强 + 置信度框架 + 人机协同主动学习。当前两份示例结果主要由确定性规则、版面过滤和证据保留链产生，不能表述为 LLM 已经完成全量分类。

---

## 2026-08-16 当前交付状态

本轮已把“几何转换”升级为可重复的通信 CAD 语义流水线，并形成两套固定成品：

- 摩洛哥：`project/data/output/final/Morocco/Shape/AGA_Morocco.qgz`
- 印尼：`project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz`

每套成品严格包含 `SITE / BOITE / PTECH / IMB / CABLE / INFRASTRUCTURE / ZPM / ZNRO` 八个业务图层的 Shapefile 文件族、QML、QMD、GeoPackage、审计报告和 QGIS 工程。图例、材料表、标题栏和原理图区仅作为语义/拓扑证据，不进入最终业务图层。

本轮关键改进：

- 五区空间分区已接入主流水线，非物理区不再生成业务几何。
- 图层名、块属性、邻近文字、图例、材料表和原理图证据可联合回填编号、类型和芯数。
- BOITE/PBO/PTECH 的确定性小间隙拓扑修复已接入；摩洛哥 FDT/Rack 保留原始矩形轮廓与全部源端口，避免把平行出缆错误收束到单点。
- QGIS 标签改为字段驱动、地图单位无关的样式；远程底图与标签计算解耦。
- 输出目录固定为 `Morocco` 和 `Indonesia`，不再产生 `v3/v4/V7` 等历史目录。
- 完整测试为 **452 passed**。

当前不足必须如实保留：

- 两国结果尚未由 GIS 组冻结为 ground truth；“自动接受”不等于“真实正确率”。
- 印尼源图没有可靠显式 CRS，当前底图定位不能冒充已验证配准。
- ZPM/ZNRO 只能在源边界或可靠业务证据存在时生成，不能按 IMM 格子或外框臆造。
- 远程 OSM/Google 瓦片仍受网络、服务端限流和 QGIS 缓存影响。
- 大型印尼 DWG 的转换、解析和空间分区可能持续数分钟；现在会实时打印阶段和耗时，但中间结果缓存与增量重跑尚未实现。

详细发布说明见 `project/docs/progress/RELEASE_NOTES_20260816.md`，当前问题见 `project/docs/progress/ISSUES.md`，会话交接见 `handoff.md`。

### 团队共享 Skill

项目内置 `skills/cad2gis-semantic-enrichment/`。CAD 语义、空间分区、拓扑修复、模板输出或 QGIS 交付相关任务必须先阅读该 Skill；`AGENTS.md` 已把这一要求接入项目级开发约束。新成员在仓库根执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\project\scripts\install_codex_skill.ps1
```

安装后重新打开 Codex 任务，即可用 `$cad2gis-semantic-enrichment` 明确调用。Skill 的仓库版本是团队真源，不要只修改某一位成员的 `%USERPROFILE%\.codex\skills` 副本。

---

## 一、项目定位与赛题对照

**主攻子赛题 2**（CAD→GIS 数据贯通），轻量融入赛题 1（智能设计对接能力）与赛题 3（设计智能审查）。

| 赛题 | 指标要求 | 当前状态 |
|------|---------|---------|
| 赛题 2（核心） | 自动转换准确率 ≥90% | 当前仅确认业务候选自动接受率：AGA 173/173、Gorontalo 253/253；全量真实正确率仍待 ground truth 验证 |
| 赛题 3（融入） | 审查覆盖率 ≥80%；关键风险准确率 ≥95% | `design_checker` 7 类校验已实现，指标待量化 |
| 赛题 1（融入） | 效率 +30% 或手动绘图 -50% | `services/` FastAPI 薄壳已落地；`qgis_plugin/` 待开发 |

> 数字口径与最新进展详见 `project/docs/progress/HANDOFF.md`；卡点与待办详见 `project/docs/progress/ISSUES.md`。

---

## 二、目录结构

```
CAD2GIS/
├── README.md                    # 本文件（唯一项目入口文档）
├── .gitignore
└── project/                     # 工程根目录
    ├── cad2gis/                 # ★ 核心代码（28 个模块，按流水线分层）
    ├── services/                # 服务层（FastAPI 薄壳，封装 cad2gis 核心）
    ├── scripts/                 # 可复用 CLI 工具（构建、校验、Skill 安装）
    ├── lib/                     # 开源参考实现（只读，不 import）
    ├── config/                  # 配置文件（映射表/规则/值域/提示词）
    ├── tests/                   # 单元/回归测试（当前 452 passed）
    ├── data/                    # 数据（.gitignore 忽略，不入库）
    ├── tools/                   # 团队共享转换器可执行文件（.gitignore 忽略 exe）
    ├── docs/                    # 文档
    │   ├── 团队配置与协作分工.md #   ★ 9 人现行团队结构与协作责任链
    │   ├── architecture/        #   development-standards.md（编码规范权威依据）
    │   ├── progress/            #   HANDOFF.md / ISSUES.md / CHANGELOG.md（活的状态）
    │   ├── references/          #   只读参考分析
    │   └── archive/             #   已归档文档（不作开发依据）
    ├── requirements.txt
    ├── pytest.ini
    └── .gitignore
```

---

## 三、快速开始

### 依赖安装

```bash
# 虚拟环境（Python 3.10+，项目用 PEP 604 联合注解，3.9 不可用）
python -m venv .venv
.venv\Scripts\activate              # Windows
# source .venv/bin/activate         # Linux/Mac

pip install -r requirements.txt
```

### DWG→DXF 转换器（解析 DWG 必需）

ezdxf 只能读 DXF，DWG 需先转换为 DXF。`dwg_converter.py` 按优先级自动检测三种转换器：

| 优先级 | 转换器 | 配置方式 |
|--------|--------|---------|
| 1 | AutoCAD accoreconsole（质量最高） | 设环境变量 `ACCORECONSOLE`，或放入 PATH，或放入 `tools/` |
| 2 | ODA File Converter | 设环境变量 `ODA_CONVERTER`，或放入 PATH |
| 3 | LibreDWG（实验性 fallback） | `dwg2dxf` 放入 PATH |

转换器 exe 也可放入 `project/tools/` 目录（团队共享，`.gitignore` 忽略 exe）。

### LLM 配置（可选，默认关闭）

LLM 仅对低置信度样本触发。启用需在 `project/` 根目录建 `.env`：

```
OPENAI_API_KEY=sk-xxx
OPENAI_BASE_URL=https://your-endpoint/v1   # 兼容 OpenAI 协议的任意服务
```

`.env` 已在 `.gitignore` 中。不启用时流水线纯规则运行（测试用 `_FakeLLM` mock）。

### 一条命令跑通

```bash
cd project
python -m cad2gis -i "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \
                  -o data/output/morocco.gpkg -f gpkg
```

输出 GPKG + 转换摘要（要素数 / 映射率 / 健康评分 / 设计检查错误数）。

---

## 四、六层流水线架构（宏观思路）

```
DWG/DXF
  │
  ├─[层1] input_parser        解析图元 → CADPrimitive + annotations
  ├─[层2] preprocessor        几何清洗（闭合修复/合并断线/去重/重投影）
  ├─[层2c] object_assembler   INSERT 符号组件标注（object_id/object_role）
  ├─[层2b] link_codes         TEXT CODE 预关联 → prim.instance_code
  ├─[层3] semantic_mapper     规则 + LLM 融合 → SemanticResult（置信度）
  ├─[层3c] context_inference  对象级上下文候选推断（几何/空间/拓扑）
  ├─[层5a] build_gis_feature  几何 + 语义 → GISFeature（Handle 拼合）
  ├─[层3b] annotation         标注空间关联 → fixed_props（CAPACITE 等）
  ├─[层5c] topology           节点/边 + 端点→设备 CODE（ORIGINE/EXTREMITE）
  ├─[层4] reproject           坐标转换（默认透传 null 不转换）
  ├─[层5b] output_writer      写 GeoJSON / GPKG / Shapefile
  ├─[层6] design_checker      7 类校验 → 健康评分
  └─[层7] report_writer       生成 HTML/JSON 报告
```

**核心纽带——Handle [STD-01]**：每个 CAD 图元有唯一 Handle，贯穿六层（CADPrimitive → SemanticResult → GISFeature），是几何数据与语义数据拼合的唯一键。

**双引擎语义映射**：
- **规则引擎**：6 路匹配（exact_layer / code_prefix / layer_keyword / xdata / geometry / text），短路返回首个命中，R 值供置信度计算。
- **LLM 引擎**：仅对置信度 < 0.6 的低置信样本触发 [STD-15]，控制成本、保留规则确定性。

**置信度框架 [STD-14]**：`Confidence = (N₁ × 0.5 + N₂ × 0.3) × R`
- N₁（直接观测）：图层名 / 几何 / 实体类型 / 颜色 / 线型
- N₂（上下文隐含）：XData / 文字 / 图块属性 / 邻近实体
- R（规则匹配度）：精确匹配 0.95 → LLM 推理（自带置信度）→ 无匹配 0.0

---

## 五、核心数据模型与依赖链

### 数据模型（`models.py` — 全项目数据契约）

| 类 | 流水线位置 | 关键字段 |
|---|---|---|
| `CADPrimitive` | 层 1-2 输出，原始图元 | handle / entity_type / layer / geometry / text_content / block_attrs / instance_code |
| `SemanticResult` | 层 3 输出，语义映射 | handle / feature_type / standard_code / confidence / review_required |
| `GISFeature` | 层 5 输出，双层结构 | handle / standard_code / instance_id / geometry / fixed_props / source_crs |
| `NetworkNode` / `NetworkEdge` | 层 5c 拓扑产物 | id / geometry / us_node_id / ds_node_id |
| `ConfidenceFramework` | 层 3 置信度计算 | N₁ / N₂ / R / 综合置信度 |

### 模块依赖链

```
models.py（数据契约，被几乎所有模块依赖）
exceptions.py（异常层次，被多模块依赖）
config.py（配置加载，被 rule_engine / active_learning 依赖）
utils.py（工具函数，被 input_parser / semantic_mapper 等依赖）
    │
pipeline.py（总调度器，串联下列各层）
├── dwg_converter.py   ──→ exceptions              （DWG→DXF，独立工具）
├── input_parser.py    ──→ utils, models, exceptions, dwg_converter
├── preprocessor.py    ──→ models, exceptions
├── object_assembler.py──→ models                  （层 2c）
├── annotation_processor.py ──→ models, utils      （层 2b/3b）
├── rule_engine.py     ──→ models, config          （层 3a）
├── llm_engine.py      ──→ models, exceptions, config （层 3b）
├── semantic_mapper.py ──→ models, rule_engine, llm_engine, exceptions
├── context_inference.py──→ models                 （层 3c）
├── auto_rate_metrics.py──→ config                 （层 3c 指标）
├── topology_builder.py──→ models, utils           （层 5c）
├── output_writer.py   ──→ models, exceptions, utils
├── design_checker.py  ──→ models                  （层 6）
├── report_writer.py   ──→ models                  （层 7）
├── context.py         ──→ models                  （流水线上下文）
└── __main__.py        ──→ pipeline, config        （CLI 入口）

离线工具（不进 pipeline.run() 主路径）：
  active_learning.py ──→ models, config
  metrics.py         ──→ models

服务层：
  services/conversion_api.py ──→ pipeline          （FastAPI 薄壳）
```

---

## 六、函数功能列表与单元测试对照

> 按六层流水线组织。每个模块标注对应的单元测试文件。
> 全量测试当前为 **452 passed、63 warnings**；使用 `conftest.py` 工厂 fixture 动态生成 DXF，不依赖外部数据。测试通过不等于两份真实图纸已经达到 100% 正确率。

### 层 0：基础设施

| 模块 | 关键 API | 功能 | 单元测试 |
|------|---------|------|---------|
| `models.py` | `CADPrimitive` / `SemanticResult` / `GISFeature` / `NetworkNode` / `NetworkEdge` / `ConfidenceFramework` / `ExtCode` | 全项目共享数据模型（数据契约），定义所有数据类与枚举 | `test_models.py` |
| `exceptions.py` | `CAD2GISError` / `ParseError` / `DWGConvertError` / `MappingError` / `LLMError` / `OutputError` / `ConfigError` | 自定义异常层次 [STD-24]，pipeline 按类型捕获 | （被 `test_dwg_converter` / `test_layer5_output_writer` 间接覆盖） |
| `config.py` | `AppConfig` / `load_yaml` / `load_json` / `load_layer_mapping` / `load_encoding_mapping` | 配置加载（YAML/JSON/CSV），定位 config 目录 | （被 `test_active_learning` 间接覆盖） |
| `utils.py` | `extract_instance_code` / `cad_angle_to_gis_orientation` / `parse_xdata` / `detect_crs` / `sanitize_layer_name` / `group_by_layer` / `dump_json` | 通用工具：CODE 提取、角度转换 [STD-08]、XData 解析 [STD-09]、CRS 检测、图层名清洗 | `test_crs_detection.py` |
| `context.py` | `PipelineContext` | 流水线上下文容器，贯穿各层传递中间产物 | （被 `test_pipeline_e2e` 间接覆盖） |

### 层 1：输入解析（`input_parser.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `route_by_geometry(entity)` | 按几何类型 4 路路由 [STD-05]（POINT/LINE/POLYGON/ANNOTATION） | `test_layer1_input_parser.py` |
| `parse_dxf(dxf_path, ...)` | 用 ezdxf 读取 DXF，提取图元为 CADPrimitive + annotations | 同上 |
| `parse_cad(cad_path, ...)` | 统一入口：DWG 先转 DXF 再解析；DXF 直接解析 | 同上 |

### 层 2：预处理（`preprocessor.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `precheck_quality(primitives)` | 源数据质量预检 [STD-16]，输出 PrecheckReport | `test_layer2_preprocessor.py` |
| `fix_geometries(primitives)` | 几何修复（闭合补全 / 自相交消除） | 同上 |
| `fix_closed_polyline(...)` | 闭合多段线保守处理 [STD-07]，标记不转面 | 同上 |
| `merge_broken_lines(...)` | 断线合并 | 同上 |
| `remove_duplicates(primitives)` | 重复实体去重 | 同上 |
| `reproject_geometries(...)` | 坐标重投影（默认透传） | 同上 |
| `preprocess(...)` | 预处理总入口，串联上述步骤 | 同上 |

### 层 2c：对象组装（`object_assembler.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `assemble_objects(primitives)` | 为 INSERT 符号组件标注稳定 object_id / object_role / source_handles [STD-06]，不删除源图元 | `test_auto_rate_improvement.py` |

### 层 2b/3b：标注处理（`annotation_processor.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `classify_annotation(text)` | 文字标注分类，提取结构化属性 | `test_layer3b_annotation.py` |
| `spatial_join(...)` | 标注空间近邻关联到几何图元 | 同上 |
| `link_codes_to_primitives(...)` | TEXT CODE 预关联 → prim.instance_code（按前缀选目标几何类型） | 同上 |
| `apply_to_features(...)` | 将关联属性写入 GISFeature.fixed_props | 同上 |

### 层 3a：规则引擎（`rule_engine.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `load_mapping_tables(config)` | 加载 layer_mapping.csv + encoding_mapping.csv [STD-12] | `test_layer3_rule_engine.py` |
| `match_by_layer` / `match_by_xdata` / `match_by_text` / `match_by_code_prefix` / `match_by_layer_keyword` / `match_by_geometry` | 6 路匹配 [STD-13]，短路返回首个命中 | 同上 |
| `evaluate_filter(prim, condition)` | 1:n 映射的 filter_condition 求值（面积/文字过滤） | 同上 |
| `resolve_one_to_many(...)` | 1:n 映射冲突解决 | 同上 |
| `RuleEngine.match(prim, config)` | 规则引擎入口，返回 RuleMatch | 同上 |

### 层 3b：LLM 引擎（`llm_engine.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `build_llm_prompt(...)` | 构建分类提示词（含标准分类体系上下文） | `test_layer3b_llm_cache.py` |
| `call_llm(prompt, ...)` | 调用 OpenAI 兼容 API，带签名缓存 | 同上 |
| `parse_llm_response(response_text)` | 解析 LLM 响应为结构化结果 | 同上 |
| `LLMEngine` | LLM 引擎封装，含缓存与重试 | 同上 |

### 层 3c：语义映射融合（`semantic_mapper.py` + `context_inference.py` + `auto_rate_metrics.py`）

| 模块 | 关键 API | 功能 | 单元测试 |
|------|---------|------|---------|
| `semantic_mapper.py` | `apply_rule_engine` / `apply_llm_if_needed` / `fuse_results` / `SemanticMapper.map_all` | 双引擎融合 + 置信度计算 [STD-14] [STD-15] | `test_layer3_semantic_mapper.py` |
| `context_inference.py` | `detect_profile` / `ContextInferenceEngine.run` | 对象级上下文候选推断（几何/空间/拓扑三路由）[STD-11] | `test_auto_rate_improvement.py` |
| `auto_rate_metrics.py` | `unclassified_codes` / `compute_auto_rate_metrics` | 可审计自动接受率与候选路由统计 | `test_auto_rate_improvement.py` |

### 层 4：坐标转换

由 `preprocessor.reproject_geometries` 实现，默认透传（source/target_epsg = null）。赛方成品实测全 EPSG:4326。

### 层 5：GIS 输出（`output_writer.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `build_gis_feature(...)` | 几何 + 语义 → GISFeature（Handle 拼合）[STD-18] | `test_layer5_output_writer.py` |
| `write_geojson` / `write_gpkg` / `write_gpkg_by_layer` | 单文件/多图层 GPKG 输出 | 同上 |
| `write_shapefile_by_layer` / `write_output_by_layer` | 按 8 标准层分文件 Shapefile 输出（混合几何自动拆分 `_point/_line/_polygon`） | 同上 |

### 层 5c：拓扑构建（`topology_builder.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `extract_endpoints(features)` | 提取线要素端点 [STD-20] | `test_layer5c_topology.py` |
| `link_endpoints_to_devices(...)` | 端点→设备 CODE 引用（线 buffer 25m 搜索，填 ORIGINE/EXTREMITE） | 同上 |
| `build_topology(features)` | 拓扑 4 步法：端点→聚类去重→编号→分配上下游 | 同上 |

### 层 6：设计检查（`design_checker.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `DesignChecker` | 7 类校验：①文件完整性 ②坐标系一致性 ③空图层 ④字段检查 ⑤孤立性（4 组双向）⑥几何检测（重叠/包含/端点/自环）⑦数据逻辑（容量校验） | `test_layer6_design_checker.py` |

> [STD-19] 只输出警告建议，不做合格/不合格判定。

### 层 7：报告生成（`report_writer.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `ReportWriter` | 生成 HTML/JSON 转换报告（摘要 + 健康评分 + 设计检查） | `test_report_writer.py` |

### 总调度（`pipeline.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `Pipeline.run(input_path, ...)` | 串联六层流水线，进度上报，错误处理 | `test_pipeline_e2e.py` |
| `Pipeline.run_batch(input_dir, ...)` | 批量处理目录下所有 CAD 文件 | 同上 |

### CLI 入口（`__main__.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `main(argv)` | 命令行入口：`python -m cad2gis -i ... -o ... -f ...` | （被 `test_pipeline_e2e` 间接覆盖） |

### DWG 转换器（`dwg_converter.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| `find_accoreconsole` / `find_oda` / `find_libredwg` | 三种转换器检测（环境变量→PATH→注册表→COM CLSID→全盘扫描→tools/） | `test_dwg_converter.py` |
| `detect_dwg_converter()` | 检测可用转换器，返回优先级最高者 | 同上 |
| `convert_with_accoreconsole` / `convert_with_oda` / `convert_with_libredwg` | 各转换器执行转换 | 同上 |
| `dwg_to_dxf(dwg_path, prefer, dxf_version)` | 统一转换入口，auto 模式按优先级降级 | 同上 |

### 离线工具（不进 pipeline 主路径）

| 模块 | 关键 API | 功能 | 单元测试 |
|------|---------|------|---------|
| `active_learning.py` | `select_active_samples` / `apply_human_feedback` / `update_rules` / `ActiveLearner` | 低置信样本筛选→人工确认→规则回写（闭环学习） | `test_active_learning.py` |
| `metrics.py` | `precision_recall_f1` / `cohen_kappa` / `evaluate_schema` / `evaluate_distribution` / `evaluate_accuracy` | 评估指标 [STD-21] [STD-22]（schema/分布/精度） | `test_metrics.py` |

### 服务层（`services/conversion_api.py`）

| 关键 API | 功能 | 单元测试 |
|---------|------|---------|
| FastAPI `app` | `POST /convert`（上传/路径转换）+ `GET /files/{job_id}/{filename}`（下载）+ `GET /health` | `test_services_api.py` |

> 原则：UI/服务层只调用 `cad2gis/*` 核心逻辑，不实现算法——保证命令行与图形界面行为一致。

---

## 七、系统测试方法

### 单元测试（不依赖外部数据）

```bash
cd project
pytest tests/ -v                # 全量：当前 452 passed
pytest tests/test_layer1_input_parser.py -v   # 单层测试
pytest tests/ -k "topology" -v  # 按关键词筛选
```

测试用 `conftest.py` 工厂 fixture（`make_point` / `make_line` / `make_polygon` / `make_text`）+ `small_dxf`（ezdxf 动态生成 DXF）造输入，**可复现、不联网**。LLM 用 `_FakeLLM` mock，DWG 转换用 `unittest.mock` 模拟，无 AutoCAD/ODA 也能跑。

### 端到端测试

```bash
cd project
python -m cad2gis -i "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \
                  -o data/output/morocco.gpkg -f gpkg
```

验证：输出 GPKG 文件 + 转换摘要（要素数 / 映射率 / 健康评分 / 设计检查错误数）。

### 服务层测试

```bash
cd project
uvicorn services.conversion_api:app --reload --port 8000
# 浏览器开 http://127.0.0.1:8000/ 上传 DXF/DWG 转换
# 或 curl: curl -F "file=@xx.dxf" http://127.0.0.1:8000/convert
```

### GIS 组外部复核

本仓库只生成图纸、八层数据、属性与审计报告，不内置抽检文件生成器。GIS 组使用固定样本进行外部复核，其 GT 、签字和裁决文件由 GIS 组独立保管，不随项目发布。

---

## 八、配置文件说明

| 文件 | 作用 |
|------|------|
| `config/default_config.yaml` | source/target_epsg（默认 null 透传）、tolerance、置信度阈值、endpoint_link_tolerance |
| `config/default_rules.json` | 6 路匹配规则（精确层/前缀/关键词/几何/文字/xdata） |
| `config/layer_mapping.csv` | 原始 CAD 图层 → 标准 8 层（IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM）+ YSDM 编码 |
| `config/encoding_mapping.csv` | 编码转换映射（source_code → target_code + ext_code） |
| `config/layer_fields.json` | 8 图层 124 字段定义（必填/类型/长度，源自赛方 xlsx） |
| `config/field_truncation_aliases.json` | shp 10 字符截断名 ↔ 全名（schema 评估用） |
| `config/value_domains/` | 13 个值域码表（TYPE_CABLE / FIBRE_TYPE 等，枚举校验） |
| `config/llm_prompts.yaml` | LLM 提示词模板 |

---

## 九、编码规范

代码编写的权威依据为 `project/docs/architecture/development-standards.md`（26 条 [STD-XX] 标准 + [WHY-XX] 理由）。核心规范摘要：

| 编号 | 规范 |
|------|------|
| [STD-01] | Handle 作为图元唯一标识，贯穿六层 |
| [STD-04] | source_file 全链路溯源，不得清除 |
| [STD-05] | 几何类型 4 路路由优先于图层路由 |
| [STD-06] | INSERT 采用位置重采集，不展开内部图元 |
| [STD-07] | 闭合多段线保守处理（标记不转面） |
| [STD-14] | 置信度公式 `Confidence = (N₁×0.5 + N₂×0.3) × R` |
| [STD-15] | LLM 仅对置信度 < 0.6 的低置信样本触发 |
| [STD-18] | 双层结构输出（固定字段 + JSON 兜底） |
| [STD-23] | 日志使用 `logging` 模块，不用 `print` |
| [STD-24] | 错误处理使用自定义异常，不裸抛 Exception |
| [STD-25] | 长耗时操作提供 progress callback |

### 代码注释风格（全项目统一）

- 每个模块文件头：`# -*- coding: utf-8 -*-` + 中文 docstring（模块名 + 流水线层级 + 功能概述 + 参照标准 + 依赖）
- 每个公开函数/类：中文 docstring 说明功能
- 行内注释：解释「为什么」而非「做什么」

---

## 十、关键设计决策

| 决策 | 选择 | 理由 |
|------|------|------|
| 坐标系 | 透传不重投影 | 赛方成品实测全 EPSG:4326，沿用输入原坐标系，SOURCE_CRS 元字段双层记录 |
| CODE 体系 | STANDARD_CODE + INSTANCE_CODE 双字段 | 中国 YSDM 分类码与法国 FTTH 实例编号是不同维度，并存 |
| DWG 转换 | accoreconsole 优先 → ODA → LibreDWG 降级 | 质量优先 + 可用性兜底 |
| 规则匹配 | 短路优先（非 R 最高） | 几何兜底放最后，避免压过精确匹配 |
| LLM | 仅低置信度触发 | 控制成本，保留规则引擎确定性 |
| 上下文推断 | 候选优先，不直接改写 | 防止 UNCLASSIFIED 非标注下降被误报为准确率提升 |
| 拓扑引用 | 线 buffer 25m 搜索 | 解决 CAD 制图误差（端点距设备中位 22m）致旧端点搜索填表率 0 |

---

## 十一、当前进度与协作

### 最新数字（详见 `docs/progress/HANDOFF.md`）

| 指标 | 值 |
|------|---|
| 测试 | 452 passed、63 warnings |
| 摩洛哥 AGA | 1046 CAD entities；173 个已确认业务对象；173/173 自动接受；健康 0.750 |
| 印尼 Gorontalo | 6940 CAD entities；253 个已确认业务对象；253/253 自动接受；健康 0.730 |
| 证据保留 | AGA `CAD_TEXT=506`、总输出 932；印尼 `CAD_TEXT=1364`、总输出 8268 |
| 验证错误 | AGA 3078；印尼 3835，主要是源 CAD 缺少 GIS 业务属性或仍有未支持实体 |

> ⚠️ `173/173` 和 `253/253` 是“已确认业务对象的自动接受率”，不是整张 CAD 的正确率、召回率或人工准确率。真实正确率必须通过冻结样本和人工 ground truth 建立。

当前权威输出位于 `project/data/output/final/Morocco/` 和 `project/data/output/final/Indonesia/`；旧 `AGA/Gorontalo` 目录与历史验证运行不作为指标来源。目录、口径和下一步计划见 `project/docs/progress/RELEASE_NOTES_20260816.md` 与 `project/docs/progress/ISSUES.md`。

### 团队配置（2026-08-15）

当前团队共 **9 人**，采用 **1 + 1 + 2 + 3 + 2** 配置：

| 角色 | 人数 | 主要职责 |
|---|---:|---|
| 队长 | 1 | 统筹、优先级、资源协调、最终验收与答辩口径 |
| 技术负责人 | 1 | 架构、任务拆解、代码审核、集成与质量门禁 |
| 算法与开发组 | 2 | 算法、规则引擎、流水线、服务和自动化测试 |
| GIS 与数据组 | 3 | 数据治理、业务语义、QGIS 核验、标注和质量评估 |
| 移动人员 | 2 | 根据阶段瓶颈支援开发、数据、测试、文档或演示 |

详细职责边界、决策链、标准协作流程和移动人员调度规则见 `project/docs/团队配置与协作分工.md`。归档文档中的早期“6人3组”方案已失效，不作为当前任务分配依据。

### 协作约定

- **数据契约**：`cad2gis/models.py` 是全项目共享数据模型，修改前确认下游兼容
- **测试**：每个 `cad2gis/*.py` 对应 `tests/test_*.py`，AAA 模式，工厂 fixture 造输入
- **进度上报**：长耗时操作提供 progress callback [STD-25]
- **分支**：`develop/0-basic-environment` 为开发主线，`main` 为稳定发布
- **活的状态文档**：`docs/progress/HANDOFF.md`（数字）/ `ISSUES.md`（卡点）/ `CHANGELOG.md`（历史）
- **团队分工**：`docs/团队配置与协作分工.md` 是团队结构、职责边界和责任链的权威来源

---

## 十二、与开源参考实现的关系

```
本项目代码                            开源插件代码（参考，不调用）
─────────────────────                ─────────────────────
cad2gis/input_parser.py  ─────────► lib/cad_to_gis_convert/
cad2gis/dwg_converter.py ─────────►   dwg_support.py 逻辑（已独立复写）
cad2gis/output_writer.py ─────────►   write_outputs() 逻辑（已用 GeoPandas 直写）
```

`lib/cad_to_gis_convert/` 为**只读参考**，本项目不调用其代码，只作算法对比和设计参考。所有核心逻辑在 `cad2gis/*` 独立实现。关键差异：本项目 INSERT 采用位置重采集 [STD-06]，不展开内部图元——这是与开源插件 `precise_convert()` 的根本设计差异。
