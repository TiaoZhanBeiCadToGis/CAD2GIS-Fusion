# CAD2GIS project —— 工程代码开发指南

> 本目录包含 CAD2GIS 项目的全部工程代码，采用**单层扁平 + 按功能分目录**的结构，便于 GIS 组与大模型组并行开发、清晰协作。

---

## 目录速览

```
project/
├── lib/                     # 只读：开源 CAD-to-GIS 转换插件
│   └── cad_to_gis_convert/  #   提供 DWG/DXF 解析 + 坐标变换 + GPKG/SHP 输出
│
├── cad2gis/                 # ★ 核心代码（按6层流水线一个文件）
│   ├── __init__.py
│   ├── input_parser.py      # 层1：CAD 输入解析
│   ├── preprocessor.py      # 层2：预处理（几何清洗）
│   ├── rule_engine.py       # 层3a：规则引擎（关键词/图层/几何模式）
│   ├── llm_engine.py        # 层3b：LLM 语义理解引擎
│   ├── semantic_mapper.py   # 层3c：双引擎融合 + 置信度计算
│   ├── active_learning.py   # 层4：主动学习与人机协同
│   ├── output_writer.py     # 层5：GIS 输出（调用 lib 的输出能力）
│   ├── design_checker.py    # 层6：设计合理性检查
│   ├── pipeline.py          # 总调度器（Pipeline Orchestrator）
│   ├── models.py            # 数据模型（Pydantic / dataclass）
│   ├── config.py            # 配置管理
│   ├── utils.py             # 通用工具函数
|   ├── exceptions.py        # 自定义异常类（统一错误处理）
|   └── context.py           # ★ 流水线上下文（跨模块状态传递）
│   
|
├── qgis_plugin/             # QGIS 插件（图形化界面）
│   ├── __init__.py
│   ├── plugin.py            # 插件主入口（register/unregister）
│   ├── ui_converter.py      # 转换主界面（选文件→设置→运行）
│   ├── ui_active_learning.py # 主动学习交互（低置信度样本确认/修正）
│   └── ui_design_report.py  # 设计健康报告展示界面
│
├── services/                # 服务层（对外 API / 调用封装）
│   ├── __init__.py
│   ├── conversion_api.py    # 转换服务 API（FastAPI，可选 Web 部署）
│   └── llm_service.py       # LLM 推理服务封装（统一的 LLM 调用接口）
│
├── scripts/                 # 命令行工具
│   ├── __init__.py
│   └── batch_convert.py     # 批量转换脚本（无需 QGIS 即可运行）
│
├── config/                  # 配置文件（JSON / YAML）
│   ├── default_rules.json   # 默认规则集（图层→要素、关键词、几何模式）
│   ├── llm_prompts.yaml     # LLM 提示词模板（结构化 JSON 输入）
│   └── default_config.yaml  # 全局配置（路径、模型、默认参数）
│
├── tests/                   # 测试（扁平，文件名对应被测模块）
│   ├── test_input_parser.py
│   ├── test_preprocessor.py
│   ├── test_rule_engine.py
│   ├── test_llm_engine.py
│   ├── test_semantic_mapper.py
│   ├── test_output_writer.py
│   ├── test_design_checker.py
│   ├── test_pipeline.py     # 集成测试：完整 1→6 流水线
│   └── testdata/            # 测试输入文件（小型 DXF，便于快速测试）
│
├── data/                    # 本地测试数据（需 .gitignore）
│   ├── sample/              # 用户测试用的 CAD 图纸
│   ├── output/              # 临时输出目录
|   ├── ground_truth/        # 人工标注验证集（用于评估）
│   └── logs/                # 运行日志
|   
├── models/                  # 模型权重（需 .gitignore）
│
├── requirements.txt         # Python 依赖清单
├── .gitignore               # 忽略 data/、models/、__pycache__/ 等
└── README.md                # 本文件（代码开发指南）
```

---

## 开发规范与协作流程

### 1. 模块职责边界（避免跨职责修改）

| 模块 | 负责组 | 应做什么 | 不应做什么 |
|------|--------|---------|-----------|
| `cad2gis/input_parser.py` | GIS | 调用 lib 的 DWG/DXF 解析、提取图元、构建 CADPrimitive 对象 | 不做语义推断、不做坐标变换 |
| `cad2gis/preprocessor.py` | GIS | 几何清洗（闭合、合并、去冗）、块展开、图层规范 | 不做语义推断 |
| `cad2gis/rule_engine.py` | GIS | 关键词匹配、图层映射规则、几何模式识别 | 不调用 LLM、不做机器学习 |
| `cad2gis/llm_engine.py` | 大模型 | 封装 LLM 调用、提示词构建、响应解析 | 不做几何操作、不写 GIS 输出 |
| `cad2gis/semantic_mapper.py` | 两组协作 | 融合规则与 LLM 结果、计算置信度 | 不修改几何数据 |
| `cad2gis/active_learning.py` | 两组协作 | 不确定样本筛选、标注回写、规则库/模型更新接口 | 不做 UI 逻辑 |
| `cad2gis/output_writer.py` | GIS | GIS 格式输出（调用 lib）、属性表写入、坐标变换 | 不做语义识别 |
| `cad2gis/design_checker.py` | GIS | 设计合理性检查、健康报告生成 | 不修改输出数据 |
| `cad2gis/pipeline.py` | 两组协作 | 串联1-6层、进度上报、错误处理 | 不实现具体算法逻辑（只调用其他模块） |
| `cad2gis/models.py` | 两组协作 | 定义数据模型（CADPrimitive、GISFeature、Rule...） | 不做数据处理逻辑 |
| `cad2gis/config.py` | 两组协作 | 加载配置、提供默认值 | 不做业务逻辑 |
| `qgis_plugin/*` | GIS | 插件 UI、事件绑定 | 不实现核心算法（调用 cad2gis/*） |
| `services/*` | 两组协作 | API 封装、服务化部署 | 不修改核心逻辑 |

### 2. 数据协议（模块间通信规范）

> 以下模型在 `cad2gis/models.py` 中统一定义，为全项目共享的"数据契约"。

```python
# ── 层1 输出 ─────────────────────────────────────────
@dataclass
class CADPrimitive:
    entity_id: str           # 全局唯一图元 ID
    cad_type: str           # "LINE" / "POLYLINE" / "CIRCLE" / "TEXT" / "BLOCK" / ...
    layer: str              # 原始图层名
    geometry: Geometry       # Shapely 几何对象（2D 本地坐标）
    text_content: str | None  # TEXT/MTEXT 的文字内容
    block_name: str | None    # BLOCK 的块名
    attributes: dict          # 其他原始属性（颜色、线宽等）

# ── 层2 输出 ─────────────────────────────────────────
class CleanedPrimitive(CADPrimitive):
    is_merged: bool = False  # 是否经过合并
    is_closed: bool = False  # 是否闭合（针对 Polygon 类）
    dedup_signature: str      # 去重指纹

# ── 层3a/b 输出 ───────────────────────────────────────
@dataclass
class SemanticResult:
    entity_id: str           # 与 CADPrimitive 对齐
    feature_type: str        # "光缆" / "基站" / "管孔" / "机房" / "接头盒" / "未知"
    confidence: float        # 0~1
    attributes: dict          # {"芯数": 48, "材质": "GYTA", "井号": "MH-003"}
    source: str              # "RULE" / "LLM" / "CONSENSUS" / "REVIEW"

# ── 层3c 输出 ─────────────────────────────────────────
@dataclass
class FinalSemanticResult(SemanticResult):
    review_required: bool    # 是否需要人工审核
    llm_hint: str | None       # LLM 解释性说明，供参考

# ── 层5 输出 ─────────────────────────────────────────
@dataclass
class GISFeature:
    entity_id: str           # 溯源到 CADPrimitive
    feature_type: str        # 语义类别
    geometry: Geometry       # 已变换到目标 EPSG
    attributes: dict          # 语义属性 + 原始属性
    meta: dict              # 转换元数据（置信度、来源等）

# ── 层6 输出 ─────────────────────────────────────────
@dataclass
class DesignHealthReport:
    feature_coverage: dict     # 每个要素类型的检出数量
    conflicts: list           # 检测到的冲突 [(geom_a, geom_b, reason)]
    missing_hints: list         # 疑似缺失的要素
    suggestions: list          # 改进建议
    score: float              # 综合健康评分 (0~1)
```

### 3. 开发顺序建议

为降低集成难度，建议按以下顺序开发（自顶向下依赖清晰）：

1. **阶段 0（两组协作）**：完成 `cad2gis/models.py` 定义（数据协议定稿）
2. **阶段 1（GIS 组）**：`input_parser.py` + `preprocessor.py` + `output_writer.py` → 基础转换可用
3. **阶段 2（GIS 组）**：`rule_engine.py` → 规则驱动的语义识别可用
4. **阶段 3（大模型组）**：`llm_engine.py` + `services/llm_service.py` → LLM 推理可用
5. **阶段 4（两组协作）**：`semantic_mapper.py` + `pipeline.py` → 完整流水线
6. **阶段 5（GIS 组）**：`active_learning.py` + `design_checker.py` + `qgis_plugin/*` → 产品化完善

### 4. 测试规范

- 每个 `cad2gis/*.py` 对应 `tests/test_*.py`
- 测试使用 `pytest`，遵循 AAA（Arrange → Act → Assert）模式
- 测试数据放在 `tests/testdata/`，使用小型、构造的 DXF，确保可快速通过
- `test_pipeline.py` 为端到端集成测试，确保 1→6 层完整流程

### 5. 与 `lib/` 的调用关系

```
本项目代码                            开源插件代码
────────────────────                ─────────────────────

cad2gis/input_parser.py  ────────► lib/cad_to_gis_convert/services/
                                 │   precise_convert()
                                 │   dwg_to_temp_dxf_auto()
                                 │
cad2gis/output_writer.py ───────►│   write_outputs()
                                 │
(其他模块不直接调用 lib)          │
```

**关键原则**：`lib/` 目录为**只读**。本项目不修改开源插件的代码，只通过 Python import 调用其公开接口。如需扩展功能，在 `cad2gis/*` 中实现。

---

## 安装与运行

### 依赖安装

```bash
# 创建虚拟环境（推荐使用 conda 以避免 GDAL 编译问题）
conda create -n cad2gis python=3.11
conda activate cad2gis

# 安装项目依赖
pip install -r requirements.txt
```

### 依赖清单（requirements.txt）

```
# ── CAD 解析 ─────────────────────
ezdxf>=1.3.1            # DXF 精细解析
# ODA File Converter:   # 需单独安装（非 Python 包）
# LibreDWG:             # 可选（dwgread 命令行工具）

# ── GIS 处理 ─────────────────────
shapely>=2.0            # 几何对象操作
geopandas>=1.0          # 空间 DataFrame
pyproj>=3.6             # 坐标变换
rtree>=1.2              # 空间索引

# ── LLM 推理（可选，但核心功能需要）──
torch>=2.0              # PyTorch（transformers 需要）
transformers>=4.40      # Hugging Face 模型加载
sentence-transformers>=2.0 # 文本语义嵌入
# llama-cpp-python>=0.2.90  # 若使用 GGUF 本地推理

# ── 数据模型与配置 ─────────────────
pydantic>=2.0           # 数据模型与校验
pyyaml>=6.0             # YAML 配置文件

# ── 服务层（可选）─────────────────
fastapi>=0.110          # 服务化部署
uvicorn>=0.27           # ASGI 服务器

# ── 代码质量与测试 ─────────────────
pytest>=7.0             # 测试框架
ruff>=0.3               # 格式化 + lint
mypy>=1.9               # 类型检查

# ── QGIS 插件运行时（在 QGIS 中内置，开发时不需安装）──
# PyQt5（QGIS 自带）
# qgis.PyQt（QGIS 自带）
```

### 运行测试

```bash
cd project
pytest tests/ -v
```

### 命令行批处理（待代码完成后）

```bash
python scripts/batch_convert.py \
    --input ./data/sample/ \
    --output ./data/output/ \
    --source-epsg 4547 \
    --target-epsg 4326 \
    --output-format gpkg \
    --enable-llm
```

### QGIS 插件安装（待代码完成后）

1. 打包 `qgis_plugin/` 为 ZIP（或直接复制整个目录）
2. QGIS → Plugins → Manage and Install Plugins → Install from ZIP
3. 启用 "CAD2GIS Converter" 插件
4. 同时确保 `lib/cad_to_gis_convert/` 也已安装为 QGIS 插件（作为核心依赖）

---

## 下一步工作清单

| # | 模块 | 优先级 | 说明 |
|---|------|--------|------|
| 1 | `cad2gis/models.py` | 🔴 最高 | 先定义数据协议（所有模块的基础）|
| 2 | `cad2gis/config.py` | 🔴 高 | 配置加载逻辑（读取 config/*.yaml/json） |
| 3 | `config/default_rules.json` | 🔴 高 | 通信工程要素的规则定义 |
| 4 | `cad2gis/input_parser.py` | 🔴 高 | CAD 解析入口（调用 lib） |
| 5 | `cad2gis/preprocessor.py` | 🟠 中高 | 几何清洗（让后续步骤更准） |
| 6 | `cad2gis/rule_engine.py` | 🟠 中 | 规则匹配逻辑（Baseline 语义识别） |
| 7 | `cad2gis/semantic_mapper.py` | 🟠 中 | 融合 + 置信度（RULE + LLM 基础） |
| 8 | `cad2gis/output_writer.py` | 🟠 中 | GIS 输出（完整链路打通的标志） |
| 9 | `services/llm_service.py` | 🟠 中 | LLM 调用封装（与模型组对接） |
| 10 | `cad2gis/llm_engine.py` | 🟡 中 | LLM 提示词构建 + 响应解析 |
| 11 | `cad2gis/pipeline.py` | 🟡 中 | 串联1→6层（里程碑：首个完整 Demo） |
| 12 | `cad2gis/design_checker.py` | 🟢 中低 | 设计健康报告（创新点加分项） |
| 13 | `cad2gis/active_learning.py` | 🟢 中低 | 主动学习闭环（准确率提升关键） |
| 14 | `qgis_plugin/*` | 🟢 中低 | 图形化界面（演示与交付使用） |
| 15 | `tests/test_*.py` | 🔴 高 | 每个模块完成后同步写对应测试 |

> 建议并行开发：GIS 组负责 1-6、8、11-14，大模型组负责 7、9-10，测试由两组协作推进。

---

## 文件约定

- **配置文件**：`config/*.json` 和 `config/*.yaml` 中使用 UTF-8 编码，支持中文注释
- **日志**：使用 Python 标准 `logging` 模块，不使用 `print`
- **错误处理**：自定义异常类（在 `utils.py` 定义），不裸抛 Exception
- **进度上报**：长耗时操作（批处理/LLM 推理）需提供 progress callback

---

## 关键设计决策记录

| 决策 | 选择 | 理由 |
|------|------|------|
| 目录结构 | 单层扁平（最多两层） | 小组协作，减少"查找文件"认知成本 |
| 模块间通信 | Pydantic/dataclass 数据模型 | 类型安全、易于调试、与 JSON/GeoJSON 双向转换 |
| lib 策略 | 只读、通过 import 调用 | 开源插件更新无需合并冲突 |
| LLM 策略 | 仅对低置信度样本触发 | 控制成本与推理时间，保留规则引擎的确定性 |
| QGIS 插件 | 轻量 UI + 调用 cad2gis 核心 | UI 与核心逻辑解耦，便于命令行也可用 |
| 测试策略 | 每个模块对应一个 test_*.py | 模块化开发 → 模块化测试 → 快速定位问题 |

---

> 开发中遇到问题：先看本 README 的模块职责边界；如涉及数据结构调整，需在 `cad2gis/models.py` 讨论并更新，不要在各模块中"各自为政"定义数据结构。
