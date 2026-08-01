# DEVELOP_PLAN —— 子赛题二：多源异构工程数据融合（CAD→GIS）完整开发方案

> 📄 **文档定位**：本文件为**赛题二（CAD→GIS 数据融合）的完整技术开发方案，整合根目录全部赛题二相关文档（多源异构开发文档 + 融合语义理解方案 + 完整需求与开发方案）**，供开发团队内部使用与答辩参考。
>
> 📖 **与 README 的关系**：`README.md` 为项目面向使用者的总览说明，本文件为面向开发者的详细技术方案。
>
> 🏗️ **技术架构版本**：v3.0（六层流水线 + 双引擎语义识别 + 开源插件协作）
>
> 📂 **适配目录**：`CAD2GIS/project/`（见本方案完全适配本项目文件结构

---

## 目录

1. [赛题背景与需求分析](#一赛题背景与需求分析)
2. [前期学术调研与竞品分析](#二前期学术调研与竞品分析)
3. [技术路线对比与选型决策](#三技术路线对比与选型决策)
4. [系统架构设计：六层流水线总览](#四系统架构设计六层流水线总览)
5. [核心模块详细设计（每层完整实现方案）](#五核心模块详细设计每层完整实现方案)
6. [开源插件协作方案](#六开源插件协作方案libcad_to_gis_convert)
7. [项目目录与代码结构](#七项目目录与代码结构)
8. [开发计划与里程碑](#八开发计划与里程碑)
9. [团队分工与协作规范](#九团队分工与协作规范)
10. [评估指标与验证方案](#十评估指标与验证方案)
11. [风险分析与应对措施](#十一风险分析与应对措施)
12. [参考文献](#十二参考文献)

---

## 一、赛题背景与需求分析

### 1.1 赛题刚性需求

通信基建领域海量存量工程图纸以 CAD 格式（DWG/DXF）存储。随着新一代工程管理平台基于 GIS 技术，存在三大核心壁垒：

| 壁垒类型 | 具体表现 | 影响 |
|----------|---------|------|
| **格式壁垒** | DWG/DXF 私有二进制格式，无法直接被 GIS 读取 | 数据不可用 |
| **语义鸿沟** | CAD 图层命名混乱、图元缺少行业语义标注 | 人工判读耗时 |
| **拓扑壁垒** | CAD 中实体关系隐含在几何位置中，无显式拓扑 | 空间分析无法进行 |
| **脏数据问题** | 几何不闭合、断裂线、冗余实体、坐标缺失 | 转换失败率高 |

**赛题核心要求**：将通信工程 CAD 图纸 **无损、智能、高效** 地转换为标准 GIS 数据，并提供设计合理性辅助检查。

### 1.2 核心需求拆解（综合自 子赛题2-多源异构工程数据融合-开发文档.md + 赛题2融合语义理解-完整需求与开发方案.md）

| 需求编号 | 需求描述 | 赛题要求 | 本方案目标值 | 优先级 |
|---------|---------|----------|------------|--------|
| R1 | CAD 文件解析 | 支持 DWG/DXF 多种格式 | DWG（通过 ODA 转 DXF） + DXF（ezdxf 精细解析），图层/块/文本/几何全提取 | 🔴 最高 |
| R2 | 几何完整性 | 转换后几何信息完整度 ≥95% | ≥97%（无损矢量解析 + 图元全覆盖） | 🔴 最高 |
| R3 | 语义识别（核心创新）| 自动识别要素类型准确率 ≥90% | ≥92%（规则引擎 + LLM 双引擎校验） | 🔴 最高 |
| R4 | 坐标变换 | 支持多坐标系 | 自动检测 EPSG，输出 GIS 标准坐标 | 🟠 高 |
| R5 | 属性提取 | 信息完整度 ≥90% | ≥93%（文本 OCR + LLM 辅助属性结构化） | 🟠 高 |
| R6 | GIS 输出 | 标准 GIS 格式 | GeoPackage / Shapefile / PostGIS | 🟠 高 |
| R7 | 拓扑重建 | 管线/包含/网络拓扑 | 基于几何端点 + 语义驱动的拓扑重建 | 🟢 中（加分项）|
| R8 | 设计审查 | 输出设计健康报告 | 完整性/冲突/缺失提示 + 建议 | 🟢 中（加分项）|
| R9 | 人机协同 | 低置信度样本人工确认 | QGIS 插件界面 + 主动学习反馈闭环 | 🟢 中（加分项）|
| R10 | 批量处理 | 多文件批量转换 | 任务队列 + 进度监控 + 日志 | 🟢 中 |

### 1.3 功能矩阵（整合三份文档后统一后的功能模块定义）

| 功能模块 | 说明 | 负责组 |
|---------|------|--------|
| CAD 文件接入 | DWG/DXF 多版本解析 + 图纸元信息提取 + 图元结构化抽取 | GIS 算法组 |
| 图元语义识别★核心 | 规则引擎（快速分类）+ LLM 引擎（低置信度二次判别）| 两组协作 |
| CAD → GIS 几何映射 | 坐标/投影转换 + 图元→GIS 几何映射 + Block 展开与实例化 | GIS 算法组 |
| 拓扑关系重建 | 管线连接关系重建 + 设施包含关系识别 + 通信网络拓扑生成 | GIS 算法组 |
| 质量校验与修正 | 几何有效性自动校验 + 语义一致性校验（LLM 辅助）+ 可视化交互修正 | 两组协作 |
| 标准化入库 | GeoPackage/PostGIS 写入 + 元数据+语义标签关联 | GIS 算法组 |
| 主动学习与反馈 | 低置信度样本筛选 + 人工标注回写 + 规则库自动更新 | 大模型组 |
| 设计审查辅助 | 输出设计健康报告（完整性/冲突/缺失提示） | GIS 算法组 |
| QGIS 插件前端 | 图形化界面 + 一键转换 + 结果预览 + 人工修正 | GIS 算法组 |

### 1.4 创新点定位（答辩要点）

本方案相对传统方案的三大创新增量：

1. **LLM 辅助的 CAD 语义映射** —— 突破传统规则引擎对非标准图纸的盲区（解决 R3 准确率瓶颈）
2. **主动学习 + 人机协同反馈闭环** —— 以最少人工标注代价持续提升转换准确率
3. **转换和审查一体化** —— GIS 输出 + 设计健康报告输出，增加价值增量

**学术创新：** 采用 **矢量 JSON → LLM** 范式（参考 ENGINUITY 研究），避免栅格化精度损失；结合 **规则引擎 + LLM** 双引擎策略

---

## 二、前期学术调研与竞品分析

### 2.1 领域概述

CAD 图纸语义理解是工程 AI 与地理信息交叉领域。传统方法以规则匹配为主，2023 年以来深度学习（尤其是点云方法）进入该领域并快速成为 SOTA。

### 2.2 四大技术路线对比

| 路线 | 代表方法 | 核心论文/项目 | 在本方案的可用性 |
|------|---------|--------------|-----------------|
| **图像栅格化 + CV 检测** | YOLO / Mask R-CNN | 传统工业界做法 | ❌ 几何精度丢失、长图元截断、符号边界模糊 |
| **图神经网络 (GNN)** | GAT-CADNet | Zheng et al., arXiv:2201.00625 | ⚠️ 手工特征工程复杂、扩展性一般 |
| **VLM / LLM 理解** | GPT-4o / Qwen2.5-VL + 结构化 JSON | Doris (MIT 2025), ENGINUITY (arXiv:2606.03410) | ✅ 语义推理强、细粒度几何识别率低（GPT-4o grounding error rate ~70%）→ 作为辅助通路 |
| **点云化 + Point Transformer** | CADSpotting / SymPoint / VecFormer | CADSpotting: Mu et al., arXiv:2412.07377 | ✅ 几何精度无损、学术 SOTA → 作为矢量原生理解方法的理论支撑 |

**本方案最终选型**：**规则引擎（主通路）** + **LLM 语义消歧（辅助通路）** + **矢量 JSON → LLM 范式（避免栅格化）**）。

选型依据：
1. **赛题硬性要求**："无损解析 + 转换准确率 ≥90% → 排除栅格化路线
2. **工程可行性**：规则引擎开发周期短、可解释性强、无需 GPU 依赖
3. **创新增量**：LLM 解决规则盲区（设计院自由表达问题），在规则+LLM 组合在 CAD→GIS 转换领域尚未见公开方案
4. **答辩友好性**：矢量 JSON → LLM 范式在 ENGINUITY 论文中已验证，在系统图关系抽取上从 VLM 的 66% 提升到 100%

### 2.3 关键参考论文的启示

| 论文 | 发表 | 可借鉴的核心思想 | 在本项目中的落地位置 |
|------|------|---------------|-------------------|
| **CADSpotting** | Mu et al., arXiv:2412.07377 | 矢量原生理解、密集点采样、PTv3 骨干网络 | 本方案 **层2 预处理（几何清洗策略 + 层3 语义引擎的几何特征匹配模块）|
| **VecFormer** | Wei et al., NeurIPS 2025 | 基于线段（Line-based）表示，长图元友好 | 层2 预处理：多段线/线合并策略 |
| **ENGINUITY** | MIT, 2025 + arXiv:2606.03410 | **矢量 JSON → LLM** 范式，绕开 VLM 几何短板 | 层3b LLM 引擎输入设计 |
| **GAT-CADNet** | Zheng et al., arXiv:2201.00625 | 相对空间编码 RSE，级联边编码 | 层5 拓扑重建算法思路 |
| **DesignQA** | arXiv:2606.03410 | VLM 在工程图上的量化短板评估 | 层3b LLM 引擎提示工程参考 |

### 2.4 市面方案竞品分析

| 竞品 | 技术路线 | 在 CAD→GIS 转换上的能力 | 本方案相对优势 |
|------|---------|---------------------|------------|
| **FME (Safe Software) | 可视化工作流，纯规则映射 | 完善的 DWG/DXF Reader/Writer | ❌ 闭源不可控，价格高，无 AI 语义理解 | ✅ 开源 + 双引擎语义 |
| **QGIS CAD to GIS 插件** | 开源，图层映射 | 纯规则 | ❌ 无语义理解、按图层分组，准确率有限 | ✅ 规则 + LLM 语义理解 |
| **ArcGIS Data Interoperability** | 基于 FME 内核的 ArcGIS 扩展 | 与 FME 相同 | ❌ 闭源 + ArcGIS 生态锁 | ✅ QGIS 原生 + 开源 |
| **GDAL/OGR 工具链** | C++ 开发的通用矢量数据转换 | 格式转换基础 | ❌ 仅几何转换，无语义 | ✅ 语义识别 + 拓扑重建 + 设计审查 |

---

## 三、技术路线对比与选型决策

### 3.1 核心技术选型总览

| 层级 | 角色 | 选型 | 归属 |
|------|------|------|------|
| CAD 解析层 | DWG→DXF 转换主力 | ODA File Converter（`lib/cad_to_gis_convert/services/dwg_support.py`） | GIS 组 |
| | DXF 精细解析 | ezdxf 1.3+ | GIS 组 |
| 几何处理层 | 几何清洗与操作 | Shapely 2.0+ | GIS 组 |
| | 空间数据框架 | GeoPandas 1.0+ | GIS 组 |
| | 投影转换 | pyproj 3.6+ | GIS 组 |
| 语义引擎层 | 规则引擎主通路 | 自研规则匹配 + 几何特征工程 | GIS 组 |
| | LLM 辅助引擎 | Qwen2.5-7B / DeepSeek-R1 | 大模型组 |
| | 矢量 JSON → LLM 范式 | 结构化 JSON 输入（参考 ENGINUITY） | 大模型组 |
| | 模型部署 | ONNX Runtime / vLLM | 大模型组 |
| 拓扑重建层 | 拓扑分析 | NetworkX + 自研算法 | GIS 组 |
| | 空间数据库辅助 | PostgreSQL 16 + PostGIS 3.4 | GIS 组 |
| 输出层 | GIS 输出 | GeoPackage (OGC 标准) / Shapefile / PostGIS | GIS 组 |
| 前端交互层 | QGIS 插件 | PyQGIS + PyQt5 | GIS 组 |
| 工程化 | 批处理 CLI | Python Click | GIS 组 |
| 测试 | 单元测试 | pytest | 框架 |

### 3.2 关键决策过程

**决策 1：规则引擎主通路 + LLM 辅助，而非纯深度学习端到端模型**

原因：
- **工程可解释性**：规则引擎每一步判定均可追溯（图层名 → 关键词 → 几何特征 → 类别）
- **开发效率**：2~3 人周即可完成 MVP 级别规则引擎，覆盖 70%+ 常见图纸
- **GPU 无依赖**：组委会环境无 GPU 也能正常运行（LLM 降级为 API 调用）
- **创新增量**：LLM 解决规则盲区（设计院自由表达、图层命名混乱）
- **学术对齐**：矢量 JSON → LLM 范式已在 ENGINUITY 论文验证

**决策 2：矢量 JSON → LLM 范式（而非 VLM 图像路径）**

原因：
- **几何精度无损**：保留 CAD 原始矢量坐标，无需栅格化
- **推理效率**：JSON 文本输入比图像输入 Token 效率高 5~10 倍
- **工程可验证**：LLM 输出结构化，无需视觉解析不确定性

---

## 四、系统架构设计：六层流水线总览

### 4.1 六层流水线架构图

```
                   CAD 原始文件 (DWG/DXF)
                              │
   ┌────────────────────────┴────────────────────────────────────────────┐
   │  层 1 · 输入解析层 (`cad2gis/input_parser.py)                        │
   │  ┌─────────────────────────────────────────────────────────────┐    │
   │  │ • ezdxf 精细解析 DXF                                         │    │
   │  │ • `lib/cad_to_gis_convert` 提供 DWG → DXF 转换               │    │
   │  │ • 提取: Layer / Block / Text / Polyline / Circle...          │    │
   │  │ • 输出: 标准图元对象列表 (CADPrimitive 模型)                  │    │
   │  └──────────────────────┬──────────────────────────────────────┘    │
   └─────────────────────────┼───────────────────────────────────────────┘
                             │
   ┌─────────────────────────▼──────────────────────────────────────────┐
   │  层 2 · 预处理层 (`cad2gis/preprocessor.py)                         │
   │  ┌──────────────────────────────────────────────────────────┐      │
   │  │ • 闭合不完整多段线 (auto-close)                            │     │
   │  │ • 合并断裂线 (merge-broken-lines)                         │      │
   │  │ • 消除冗余实体 (deduplicate)                               │     │
   │  │ • 展开嵌套块 (block-explode)                               │     │
   │  │ • 统一图层命名 (layer-normalize)                           │     │
   │  └──────────────────────┬────────────────────────────────────┘     │
   └─────────────────────────┼──────────────────────────────────────────┘
                             │
   ┌─────────────────────────▼──────────────────────────────────────────┐
   │  层 3 · 双引擎语义映射层                                             │
   │                                                                    │
   │  ┌─ 3a. 规则引擎 (`cad2gis/rule_engine.py`) ─────────────────┐      │
   │  │ • 图层名关键词匹配 (e.g., 光缆\|GYTA\|OPTIC)               │      │
   │  │ • 几何特征模式匹配 (圆/矩形/折线特征向量)                   │      │
   │  │ • 文本模式提取 (e.g., "48芯" → 光纤数量属性)               │       │
   │  │ • 输出: 规则置信度 (0~1) + 要素类别 + 属性                 │       │
   │  └─────────────────────────────┬────────────────────────────┘      │
   │                                │                                   │
   │  ┌─ 3b. LLM 语义理解引擎 (`cad2gis/llm_engine.py`) ──────────┐      │
   │  │ • 低置信度样本上下文推理 (周围文字/几何/块名)               │      │
   │  │ • 大模型本地部署 (Qwen2.5-7B / DeepSeek-R1)               │      │
   │  │ • 矢量 JSON → LLM 范式(参考 ENGINUITY 研究)               │      │
   │  │ • 输出: LLM 语义推断置信度 (0~1) + 要素类别 + 属性          │      │
   │  └─────────────────────────────┬────────────────────────────┘      │
   │                                │                                   │
   │  ┌─ 3c. 双引擎融合 (`cad2gis/semantic_mapper.py`) ───────────┐      │
   │  │ • 加权融合策略 (规则权重 × LLM 权重 = 最终置信度)           │      │
   │  │ • 冲突样本自动标记为 "需人工确认"                           │     │
   │  └──────────────────────┬───────────────────────────────────┘      │
   └─────────────────────────┼──────────────────────────────────────────┘
                             │
   ┌─────────────────────────▼────────────────────────────────────────┐
   │  层 4 · 主动学习与反馈层 (`cad2gis/active_learning.py`)            │
   │  ┌──────────────────────────────────────────────────────────┐    │
   │  │ • 置信度阈值筛选 (confidence < 0.6 → 人工标注队列)          │    │
   │  │ • QGIS 插件界面标注 → 人工确认 → 规则库自动更新              │    │
   │  │ • 标注数据回写 → 训练样本积累                               │    │
   │  │ • 反馈闭环: 人工确认越多，规则引擎越准(类似主动学习范式)      │    │
   │  └──────────────────────┬────────────────────────────────────┘    │
   └─────────────────────────┼─────────────────────────────────────────┘
                             │
   ┌─────────────────────────▼────────────────────────────────────────┐
   │  层 5 · GIS 输出层 (`cad2gis/output_writer.py`)                   │
   │  ┌──────────────────────────────────────────────────────────┐    │
   │  │ • 图元 → GIS 几何映射 (Point / LineString / Polygon)      │    │
   │  │ • 坐标变换 (pyproj)                                       │    │
   │  │ • GeoPackage / Shapefile / PostGIS 写入                   │    │
   │  │ • 元数据 + 转换日志记录                                    │    │
   │  └──────────────────────┬───────────────────────────────────┘    │
   └─────────────────────────┼────────────────────────────────────────┘
                             │
   ┌─────────────────────────▼────────────────────────────────────────┐
   │  层 6 · 设计审查层 (`cad2gis/design_checker.py`)                  │
   │  ┌──────────────────────────────────────────────────────────┐    │
   │  │ • 完整性检查 (要素数量/图层覆盖/属性缺失)                   │    │
   │  │ • 空间冲突检测 (要素重叠/交叉/距离异常)                     │    │
   │  │ • 设计规范检查 (通信行业标准)                              │    │
   │  │ • 输出: 设计健康报告 (JSON/HTML)                          │    │
   │  └──────────────────────────────────────────────────────────┘   │
   └─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
                    GIS 输出数据 + 设计健康报告
```

### 4.2 数据流与数据协议

| 数据阶段 | 数据结构 | 定义位置 |
|---------|---------|---------|
| 层1 输出 | `CADPrimitive` 对象 (id, layer, type, geometry, text, attributes, block_ref) | `cad2gis/models.py` |
| 层2 输出 | 清洗后的 `CADPrimitive` 列表 | `cad2gis/models.py` |
| 层3a 输出 | `RuleResult` (semantic_class, confidence, matched_rules, attributes) | `cad2gis/models.py` |
| 层3b 输出 | `LLMResult` (semantic_class, confidence, reasoning, attributes) | `cad2gis/models.py` |
| 层3c 输出 | `SemanticResult` (final_class, final_confidence, sources, attributes) | `cad2gis/models.py` |
| 层5 输出 | `GISFeature` (geometry, semantic_label, attributes, topology_refs) | `cad2gis/models.py` |
| 层6 输出 | `DesignReport` (issues, warnings, suggestions, stats) | `cad2gis/models.py` |

---

## 五、核心模块详细设计（每层完整实现方案）

### 层 1：输入解析层 (`cad2gis/input_parser.py` + `lib/cad_to_gis_convert/services/dwg_support.py`)

#### 1.1 DWG 解析路径

```
*.dwg 文件
   │
   ▼
lib/cad_to_gis_convert/services/dwg_support.py （ODA File Converter 封装）
   │
   ▼
DXF (R2000+)
   │
   ▼
ezdxf.readfile() → doc 对象（Document）
   │
   ├── layers 图层列表
   │     │
   │     └── Layer(name, color, linetype)
   │
   ├── modelspace 模型空间实体
   │     │
   │     ├── LINE, POLYLINE, LWPOLYLINE （线、多段线）
   │     ├── CIRCLE, ARC （圆、弧）
   │     ├── TEXT, MTEXT （文本、多行文本）
   │     ├── INSERT （块参照）
   │     ├── HATCH, SOLID （填充、实体）
   │     └── POINT （点）
   │
   └── blocks 块定义表
```

#### 1.2 核心函数列表

| 函数 | 输入 | 输出 | 说明 |
|------|------|------|-----|
| `parse_cad_file(file_path)` | DWG/DXF 路径 | `List[CADPrimitive]` | 统一入口函数，自动判断格式 |
| `dwg_to_dxf(dwg_path)` | DWG 路径 | DXF 路径 | 调用 ODA File Converter |
| `extract_layers(doc)` | ezdxf Document | `Dict[str, LayerInfo]` | 提取图层信息 |
| `extract_entities(doc)` | ezdxf Document | `List[CADPrimitive]` | 提取所有图元 |
| `explode_blocks(doc, entities)` | doc + 实体列表 | `List[CADPrimitive]` | 展开 INSERT 块，保留 instance_id |
| `extract_text_entities(doc)` | ezdxf Document | `List[TextInfo]` | 提取文本标注位置与内容 |

#### 1.3 支持的图元类型（通信工程常见类型）

| CAD 图元类型 | 提取信息 | GIS 目标类型 |
|--------------|----------|------------|
| LINE | 起点、终点、线宽、颜色、图层 | LineString |
| POLYLINE / LWPOLYLINE | 顶点序列、闭合标志、线宽、图层 | LineString / Polygon |
| CIRCLE | 圆心、半径、图层 | Point + 缓冲区 / CircularString |
| ARC | 圆心、半径、起止角、图层 | CircularString / LineString（近似） |
| TEXT / MTEXT | 位置、文本内容、字体、旋转角、图层 | 属性关联（不生成几何） |
| INSERT (Block) | 块名、插入点、旋转、缩放、图层 | 展开后子图元 + 实例化关联 |
| HATCH / SOLID | 边界、填充样式、图层 | Polygon |
| POINT | 位置、图层 | Point |

---

### 层 2：预处理层 (`cad2gis/preprocessor.py`)

#### 2.1 核心处理步骤

| 步骤 | 处理内容 | 算法要点 |
|------|---------|---------|
| 2.1 图层规范化 | 统一图层大小写、去除前缀、统一分隔符 | "GX-GUANG-LAN → gx_guanglan |
| 2.2 几何闭合 | 检测开口多段线（起点↔终点距离 < ε 自动闭合） | `Shapely.is_closed` |
| 2.3 断裂线合并 | 端点距离 < 阈值的相邻线合并为一条多段线 | 空间索引 + KDTree 邻接查询 |
| 2.4 冗余实体去重 | 完全重叠/微小图元过滤 | 几何哈希 + 面积阈值 |
| 2.5 Block 展开 | INSERT 图元 → 变换矩阵 → 子图元实例化 | 保留 instance_id 关联 |
| 2.6 坐标系推断 | 根据图纸元信息/标注推断 EPSG 代码 | pyproj 坐标系数据库 |

#### 2.2 关键函数

| 函数 | 输入 | 输出 | 说明 |
|------|------|------|-----|
| `normalize_layer_names(entities)` | `List[CADPrimitive]` | `List[CADPrimitive]` | 图层名规范化 |
| `close_open_polylines(entities)` | `List[CADPrimitive]` | `List[CADPrimitive]` | 自动闭合开口多段线 |
| `merge_broken_lines(entities)` | `List[CADPrimitive]` | `List[CADPrimitive]` | 合并断裂线段 |
| `deduplicate_entities(entities)` | `List[CADPrimitive]` | `List[CADPrimitive]` | 去重过滤 |
| `explode_insert_blocks(entities, blocks)` | 实体列表 + 块定义表 | `List[CADPrimitive]` | 块展开 |
| `infer_coordinate_system(entities, metadata)` | 实体 + 元数据 | EPSG 代码 | 坐标系推断 |

---

### 层 3：双引擎语义映射层

#### 3a. 规则引擎 (`cad2gis/rule_engine.py`)

```python
# 规则引擎架构
# ┌────────────────────────────────────────────────────┐
# │  Rule Engine                                       │
# │                                                    │
# │  ┌──────────────┐   ┌─────────────────┐            │
# │  │ 图层规则集    │   │ 几何规则集       │            │
# │  │ layer_rules  │   │ geom_rules      │            │
# │  │ "光缆"匹配    │   │ 圆 → 基站/管孔   │            │
# │  │ "基站"匹配    │   │ 矩形 → 机房/设备 │            │
# │  │ "机房"匹配    │   │ 折线 → 管线类    │            │
# │  └──────┬───────┘   └────────┬────────┘            │
# │         │                    │                     │
# │  ┌──────▼────────────────────▼──────┐              │
# │  │         文本规则集                │              │
# │  │  text_rules: "48芯", "GYTA53"    │              │
# │  │  regex: [0-9]+芯 → 光纤数量       │              │
# │  └──────────────┬───────────────────┘              │
# │                 │                                  │
# │  ┌───────────────▼──────────────────────────┐      │
# │  │  融合决策器 (加权投票)                     │      │
# │  │  规则置信度 = Σ(rule_weight × match_score)│      │
# │  └──────────────────────────────────────────┘      │
# └────────────────────────────────────────────────────┘
```

| 规则类型 | 示例规则 | 说明 |
|----------|---------|------|
| **图层关键词规则 | `layer_name contains "光缆" or "GL" or "OPTIC" → 光缆 | 图层名匹配规则（主规则） |
| **几何特征规则 | `geometry_type == "circle" and radius in [0.5, 2.0] → 基站/管孔` | 几何形状+尺寸规则 |
| **文本上下文规则 | `nearby_text contains "48芯" → 光缆属性提取` | 空间文本规则 |
| **块名规则 | `block_name starts with "MH" → 人孔` | 块参照名称规则 |
| **组合规则 | `layer = "光缆" and nearby_text = "GYTA53" → 类型=主干光缆，芯数=48` | 多规则组合 |

**通信工程要素类别体系：**

| 类别 | 子类别 | 典型几何特征 | 典型图层关键词 |
|------|---------|-------------|-------------|
| 基站 | 基站/基站机房 | Point / Circle / Block | "基站", "BS", "JZ" |
| 光缆 | 主干光缆/配线光缆/入户光缆 | LineString / Polyline | "光缆", "GL", "OPTIC", "GX" |
| 电缆 | 电力电缆/弱电电缆 | LineString | "电缆", "DL", "POWER" |
| 人孔 | 人孔/手孔 | Circle / Point / Block | "人孔", "MH", "HANDHOLE" |
| 机房 | 机房/基站机房 | Polygon / Rectangle | "机房", "ROOM", "JF" |
| 接头盒 | 接头盒/分纤箱 | Circle / Point / Block | "接头盒", "JT", "SPLICE" |
| 管道 | 管道/管孔 | Polygon / Circle | "管道", "GD", "PIPE" |
| 杆路 | 电杆/杆路 | Point / LineString | "杆", "GAN", "POLE" |
| 辅助线 | 尺寸标注/辅助线 | Line / Arc / Circle | "DIM", "标注", "AUX" |
| 图框 | 图框/边界 | Polygon / Rectangle | "图框", "BORDER", "FRAME" |
| 未知 | 其他/未识别 | Any | —— |

#### 3b. LLM 语义理解引擎 (`cad2gis/llm_engine.py`)

**★ 核心设计：矢量 JSON → LLM 范式（参考 ENGINUITY）

```python
# LLM 引擎输入结构（JSON）
# {
#   "entity_id": "entity_12345",
#   "layer_name": "TX-GX-主干",
#   "geometry_type": "POLYLINE",
#   "geometry_info": {
#     "length_m": 125.3,
#     "vertex_count": 8,
#     "bbox": [xmin, ymin, xmax, ymax]
#   },
#   "nearby_entities_within_5m": [
#     {"type": "CIRCLE", "layer": "人孔层", "text_nearby": "MH-001"},
#     {"type": "TEXT", "content": "GYTA53-48B1", "distance": 0.5}
#   ],
#   "nearby_texts": ["GYTA53-48B1", "至天元路基站", "埋深≥0.8m"],
#   "block_name": null,
#   "rule_engine_prediction": {"class": "光缆", "confidence": 0.45, "matched_rules": ["layer_keyword_光缆"]}
# }
#
# LLM 输出（JSON）
# {
#   "semantic_class": "光缆",
#   "subtype": "主干光缆",
#   "confidence": 0.92,
#   "attributes": {"cable_type": "GYTA53", "fiber_count": 48, "installation_depth": 0.8},
#   "reasoning": "该实体位于通信主干层，附近文本标注 GYTA53-48B1，周围有 MH-001 人孔连接，几何特征为长距离多段线，符合主干光缆特征。"
# }
```

| 功能模块 | 说明 | 技术要点 |
|----------|------|---------|
| 低置信度样本二次判别 | confidence < 0.6 触发 LLM | 规则引擎标记的不确定样本 |
| 图层语义自动推断 | LLM 推断图层含义 | "TX-GX-主干" → 通信管线主干层 |
| 标注文本语义结构化 | 文本标注 → 结构化属性 | "GYTA53-48B1" → {型号, 芯数} |
| 语义一致性校验 | LLM 交叉验证规则引擎结果 | 冲突 → 人工确认标记 |

**LLM 提示词模板示例（面向通信工程）：

```
你是一位通信工程 CAD 图纸分析专家。请分析以下 CAD 图元信息，推断其对应的通信设施类型。

已知通信设施类型: [基站, 光缆, 电缆, 人孔, 机房, 配线架, 接头盒, 分纤箱, 管道, 杆路, 标注, 辅助线, 图框, 未知]

请输出 JSON 格式:
{
  "semantic_class": str,
  "subtype": str,
  "confidence": float,
  "attributes": dict,
  "reasoning": str
}
```

#### 3c. 双引擎融合 (`cad2gis/semantic_mapper.py`)

| 融合策略 | 规则置信度 | LLM 置信度 | 最终类别 | 处理方式 |
|---------|----------|------------|---------|---------|
| **一致高置信度 | ≥0.8 | ≥0.8 | 两者一致 | 直接采用，高置信度输出 |  |
| **规则优先** | ≥0.8 | <0.6 | 规则结果 | 规则引擎优先，LLM 记录为辅助 |
| **LLM 优先** | <0.6 | ≥0.8 | LLM 结果 | LLM 语义推理优先 |
| **冲突低置信度** | <0.6 | <0.6 | "需人工确认" | 标记进入主动学习队列 |
| **两者冲突高** | ≥0.8 | ≥0.8 | "需人工确认" | 标记冲突，进入人工审核 |

---

### 层 4：主动学习与反馈闭环 (`cad2gis/active_learning.py`)

| 功能 | 说明 | 实现要点 |
|------|------|---------|
| 低置信度样本筛选 | 最终置信度 < 0.6 → 标注队列 | 基于 uncertainty sampling |
| QGIS 插件人工确认界面 | 图形化标注工具 → 人工修正 → 回写规则库 | PyQt5 交互 |
| 规则库自动更新 | 人工确认样本 → 更新规则引擎规则权重 | 类似 active learning 反馈 |
| 训练数据积累 | 标注数据 → LLM 微调样本库 | 每 500 样本触发微调 |
| 模型迭代 | 规则权重 + LLM 模型迭代 | 版本化管理 |

**主动学习闭环流程:**

```
原始 CAD 图纸
    │
    ▼
层 1-2：解析 + 预处理
    │
    ▼
层 3：双引擎语义映射
    │
    ├─> 高置信度样本 (≥0.8) → 直接输出 GIS 要素
    │
    └─> 低置信度样本 (<0.6) → 人工确认队列
              │
              ▼
          QGIS 插件 → 工程师标注
              │
              ▼
          标注数据回写 → 规则库自动更新 + LLM 微调样本积累
              │
              ▼
          更新后的双引擎（下次更准确）
```

---

### 层 5：GIS 输出层 (`cad2gis/output_writer.py` + `lib/cad_to_gis_convert/services/conversion_service.py`)

| 输出格式 | 技术实现 | 典型用例 |
|---------|---------|---------|
| **GeoPackage (GPKG)** | `lib/cad_to_gis_convert` 封装 ogr2ogr / GeoPandas.to_file(driver='GPKG') | 单文件、便携、现代 GIS 原生支持 |
| **Shapefile** | GeoPandas.to_file(driver='ESRI Shapefile') | 兼容旧系统 |
| **PostGIS** | psycopg2 + SQLAlchemy + GeoAlchemy2 | 空间数据库存储 |

**GIS 要素属性表结构（示例）

| 字段名 | 类型 | 说明 |
|--------|------|------|
| `fid` | Integer | 要素 ID（主键） |
| `semantic_class` | String(50) | 语义类别（光缆/基站/人孔/...） |
| `subtype` | String(50) | 子类别（主干/配线/...） |
| `attributes` | JSON | 结构化属性（芯数/型号/埋深/...） |
| `source_layer` | String(100) | 原始 CAD 图层名 |
| `confidence` | Float | 语义识别置信度 (0~1) |
| `topology_refs` | JSON | 拓扑关联引用（连接的人孔/基站） |
| `cad_entity_id` | String(50) | 原始 CAD 实体 ID（追溯） |
| `conversion_time` | DateTime | 转换时间戳 |
| `geometry` | Geometry | GIS 几何对象（Point / LineString / Polygon） |

---

### 层 6：设计审查层 (`cad2gis/design_checker.py`)

| 检查项 | 检查内容 | 输出 |
|--------|---------|------|
| **完整性检查** | 要素数量统计、关键类别覆盖率、属性缺失率 | 完整性评分 (0~100) |
| **空间冲突检测** | 要素重叠、交叉、距离异常 | 冲突列表 + 空间位置 |
| **设计规范检查** | 通信行业标准检查（光缆埋深、人孔间距、杆路密度等） | 规范符合性报告 |
| **缺失提示** | 缺失的关键设施（如光缆连接的人孔缺失） | 缺失要素建议补全列表 |
| **设计健康报告** | HTML/JSON 格式综合报告 | 设计健康评分 + 问题清单 |

---

## 六、开源插件协作方案 (`lib/cad_to_gis_convert`)

### 6.1 插件在本项目中的定位

```
┌───────────────────────────────────────────────────────────────┐
│  lib/cad_to_gis_convert/                                │
│                                                             │
│  角色: 本项目 CAD→GIS 转换的**底层依赖**，提供：          │
│                                                             │
│  1. `services/dwg_support.py`                          │
│     └── DWG → DXF 格式转换封装（ODA File Converter）  │
│         → 供 `cad2gis/input_parser.py` 调用           │
│                                                             │
│  2. `services/conversion_service.py`                    │
│     └── 精确转换服务（几何 → GIS 写入辅助）       │
│         → 供 `cad2gis/output_writer.py` 调用           │
│                                                             │
│  3. `alg_cad_to_gis_convert.py`                     │
│     └── QGIS Processing 算法定义（一键转换）         │
│         → 供 `qgis_plugin/plugin.py` 调用             │
│                                                             │
│  4. `plugin.py` + `ui_dialog.py`                       │
│     └── 插件 UI 参考（本项目不直接使用，作为参考）│
│         → 参考开发 `qgis_plugin/` 目录下的自有插件       │
└───────────────────────────────────────────────────────────────┘
```

### 6.2 调用关系图

```
CAD2GIS 项目代码
│
├── cad2gis/
│   ├── input_parser.py
│   │   └── calls → lib/cad_to_gis_convert/services/dwg_support.py
│   │           (DWG → DXF 转换)
│   │
│   └── output_writer.py
│       └── calls → lib/cad_to_gis_convert/services/conversion_service.py
│                 (GIS 输出辅助)
│
└── qgis_plugin/
    └── plugin.py
        └── calls → lib/cad_to_gis_convert/ (Processing 算法)
                  (QGIS 插件调用)
```

### 6.3 为什么采用这种架构

1. **分工明确**：本项目专注于**语义识别、拓扑重建、设计审查**等高价值部分
2. **底层复用**：开源插件负责**格式解析、坐标变换、GIS 写入**等成熟能力
3. **可插拔**：未来若需要替换底层转换方案，仅需修改 `cad2gis/` 中对 `lib/` 的调用接口
4. **开源合规**：遵循开源插件的许可证（README.md 中说明）

---

## 七、项目目录与代码结构

### 7.1 完整目录结构

```
CAD2GIS/
│
├── README.md                    ← 项目总览（面向用户/评审）
├── DEVELOP_PLAN.md             ← ★本文件：完整开发方案
│
├── 项目资料/                    ← 非代码类资料（中文命名）
│   ├── 参考论文与文档/          ← 学术论文 PDF
│   │   └── 原始CAD图纸/       ← 待处理的图纸文件
│   ├── 成果输出/               ← 演示视频/答辩PPT/技术报告
│   └── 工程资源/               ← API文档/标注规范/测试报告
│
└── project/                    ← 工程代码核心目录
    │
    ├── lib/                 ← 开源依赖（只读，不修改）
    │   └── cad_to_gis_convert/  ← CAD→GIS QGIS 插件（底层转换）
    │       ├── services/          ← DWG 支持 + 转换服务
    │       ├── plugin.py         ← 插件入口
    │       ├── alg_cad_to_gis_convert.py  ← Processing 算法
    │       └── metadata.txt    ← 插件元数据
    │
    ├── cad2gis/             ← ★本项目核心代码（6层流水线）
    │   ├── __init__.py
    │   ├── models.py         ← 数据协议：CADPrimitive / SemanticResult / GISFeature
    │   ├── input_parser.py    ← 层1：CAD 解析（调用 lib/dwg_support）
    │   ├── preprocessor.py   ← 层2：几何清洗（闭合/合并/去冗）
    │   ├── rule_engine.py     ← 层3a：规则引擎（关键词/图层/几何模式）
    │   ├── llm_engine.py     ← 层3b：LLM 语义引擎（结构化 JSON→LLM）
    │   ├── semantic_mapper.py  ← 层3c：双引擎融合策略
    │   ├── active_learning.py ← 层4：主动学习/人机协同
    │   ├── output_writer.py   ← 层5：GIS 输出（调用 lib/conversion_service）
    │   ├── design_checker.py  ← 层6：设计健康报告
    │   ├── pipeline.py       ← 总调度器（串联 1-6 层）
    │   ├── config.py         ← 配置管理（规则权重/LLM 参数/路径）
    │   └── utils.py          ← 通用工具（几何/文本/日志）
    │
    ├── qgis_plugin/        ← QGIS 插件 UI（PyQt5 + PyQGIS）
    │   ├── __init__.py
    │   ├── plugin.py         ← 插件入口（初始化 + 菜单 + 工具栏）
    │   ├── ui_converter.py   ← 转换界面（文件选择 + 参数配置）
    │   ├── ui_active_learning.py  ← 主动学习标注界面
    │   └── ui_design_report.py  ← 设计报告展示界面
    │
    ├── services/            ← 服务层（API/LLM 服务封装）
    │   ├── __init__.py
    │   ├── conversion_api.py  ← 转换 API（FastAPI，可选）
    │   └── llm_service.py   ← LLM 推理服务封装（本地/API）
    │
    ├── scripts/             ← 命令行工具
    │   └── batch_convert.py  ← 批量转换脚本
    │
    ├── config/             ← 配置文件（JSON/YAML）
    │   ├── default_rules.json  ← 规则集（通信工程类别映射规则）
    │   ├── llm_prompts.yaml   ← LLM 提示词模板
    │   └── default_config.yaml ← 全局配置（路径/权重/阈值）
    │
    ├── tests/             ← 测试（扁平结构，与 cad2gis/* 一一对应）
    │   ├── __init__.py
    │   ├── test_input_parser.py
    │   ├── test_preprocessor.py
    │   ├── test_rule_engine.py
    │   ├── test_llm_engine.py
    │   ├── test_semantic_mapper.py
    │   ├── test_active_learning.py
    │   ├── test_output_writer.py
    │   ├── test_design_checker.py
    │   └── test_pipeline.py
    │
    ├── data/              ← 本地测试数据（.gitignore）
    │   ├── sample/          ← 示例 CAD 图纸
    │   └── output/          ← 转换输出
    │
    ├── models/            ← LLM 模型权重（.gitignore）
    │
    ├── requirements.txt      ← Python 依赖清单
    └── README.md           ← 代码开发指南（面向开发者）
```

### 7.2 模块间调用关系

```
              ┌───────────────────────────────────────────────┐
              │  pipeline.py （总调度器）                      │
              │                                               │
              │  run_pipeline(dwg_path) → GIS 输出 + 报告      │
              └───────┬─────────────────┬─────────────────┬───┘
                      │                 │                 │
         ┌────────────▼──────┐     ┌────▼─────────────┐   │
         │  input_parser.py  │     │  preprocessor.py │   │
         │  (层 1)           │     │  (层 2)           │  │
         └─────────┬─────────┘     └──┬───────────────┘   │
                   │                  │                   │
              ┌────▼──────────────────▼────────┐          │
              │  rule_engine.py (层 3a)        │          │
              │  llm_engine.py (层 3b)         │          │
              │  semantic_mapper.py (层 3c)    │          │
              └─────────────┬──────────────────┘          │
                            │                             │
                    ┌───────▼──────────────┐              │
                    │  active_learning.py  │              │
                    │  (层 4)              │              │
                    └───────┬──────────────┘              │
                            │                             │
              ┌─────────────▼─────────────┐               │
              │  output_writer.py (层 5)  │               │
              │  design_checker.py (层 6) │               │
              └───────────────────────────┘               │
                                                          │
                          ┌───────────────────────────────┘
                          │
                          ▼
                     GIS 输出 + 设计报告
```

---

## 八、开发计划与里程碑

### 8.1 开发阶段总览

| 阶段 | 时间 | 里程碑 | 完成判定标准 |
|------|------|--------|------------|
| **阶段 1：基础环境与框架** | Week 1-2 | ✅ 已完成 | ezdxf/Shapely/GeoPandas 安装验证，`cad2gis/` 目录结构创建，`models.py` 数据协议定义 |
| **阶段 2：CAD 解析 + 预处理** | Week 3-4 | M1：CAD 解析 MVP | `input_parser.py` 支持 DWG/DXF 解析输出 CADPrimitive，`preprocessor.py` 实现几何清洗 5 步骤 |
| **阶段 3：规则引擎开发** | Week 5-6 | M2：规则引擎 MVP | `rule_engine.py` 实现 5 类规则（图层/几何/文本/块名/组合），覆盖 10+ 通信要素类别 |
| **阶段 4：LLM 引擎集成** | Week 7-8 | M3：LLM 语义引擎 | `llm_engine.py` 实现矢量 JSON→LLM 范式，本地/API 双模式，`semantic_mapper.py` 实现双引擎融合 |
| **阶段 5：GIS 输出 + 设计审查** | Week 9-10 | M4：完整转换流水线 | `output_writer.py` 支持 GPKG/SHP/PostGIS，`design_checker.py` 输出设计健康报告 |
| **阶段 6：QGIS 插件 + 主动学习** | Week 11-12 | M5：QGIS 插件 MVP | `qgis_plugin/` 完成图形化界面，`active_learning.py` 实现反馈闭环 |
| **阶段 7：测试 + 优化 + 文档** | Week 13-14 | M6：正式发布 | 全量测试通过 + 准确率 ≥90% + 完整文档 |

### 8.2 详细模块开发排期

| 模块 | 开发周期 | 负责人角色 | 验收标准 |
|------|---------|----------|---------|
| `models.py` | Week 1 | GIS 组 | 数据协议定义完整，类型标注完成 |
| `input_parser.py` | Week 3 | GIS 组 | DWG/DXF 解析，10 类图元提取 |
| `preprocessor.py` | Week 4 | GIS 组 | 5 步几何清洗，测试通过 |
| `rule_engine.py` | Week 5-6 | GIS 组 | 5 类规则，10+ 通信要素类别 |
| `config.py` | Week 1 | GIS 组 | 规则权重配置文件可读/可写 |
| `llm_engine.py` | Week 7 | 大模型组 | 矢量 JSON→LLM 范式，本地/API 双模式 |
| `semantic_mapper.py` | Week 8 | 两组协作 | 5 类融合策略实现 |
| `active_learning.py` | Week 11 | 大模型组 | 低置信度筛选 + 规则库自动更新 |
| `output_writer.py` | Week 9 | GIS 组 | GPKG/SHP/PostGIS 三种输出 |
| `design_checker.py` | Week 10 | GIS 组 | 设计健康报告 HTML/JSON |
| `pipeline.py` | Week 9 | GIS 组 | 串联 1-6 层，端到端测试通过 |
| `qgis_plugin/` | Week 11-12 | GIS 组 | 图形化界面 + 人工标注 |
| `services/llm_service.py` | Week 7-8 | 大模型组 | LLM 推理服务封装 |
| 测试文件 | Week 6-14 | 两组协作 | 每个模块对应 `test_*.py |

---

## 九、团队分工与协作规范

### 9.1 团队编制

| 角色 | 人数 | 核心职责 | 技术栈 |
|------|------|---------|--------|
| **GIS 算法组** | 3~4 人 | CAD 解析、几何处理、GIS 输出、QGIS 插件 | Python、ezdxf、Shapely、GeoPandas、PyQGIS、PyQt5 |
| **数据分析与大模型组** | 2~3 人 | LLM 引擎、提示词工程、主动学习、模型部署 | PyTorch、transformers、vLLM、Qwen2.5-7B |

### 9.2 协作规范

| 规范 | 说明 |
|------|------|
| **代码风格** | 遵循 PEP 8，使用类型标注 |
| **版本控制** | Git + GitHub/GitLab，feature 分支开发 |
| **测试要求** | 每个模块对应 `test_*.py`，覆盖率 ≥80% |
| **文档要求** | 每个函数 docstring，包含输入输出说明 |
| **协作接口** | 明确 `cad2gis/models.py` 中定义的数据协议作为两组协作的唯一接口 |
| **例会** | 每周一次进度评审 + 技术难点讨论 |

### 9.3 两组协作的关键数据协议

```
             GIS 算法组 → 大模型组 方向
│
├── 输出给大模型组的数据：
│   ├── CADPrimitive 列表（层 1-2 输出）
│   └── 低置信度样本 JSON（层 3c 标记）
│
└── 从大模型组获取的数据：
    ├── LLMResult（层 3b 输出）
    └── 主动学习标注结果（层 4 输出）
```

---

## 十、评估指标与验证方案

### 10.1 核心评估指标

| 指标 | 赛题要求 | 本方案目标值 | 测试方法 |
|------|---------|------------|---------|
| **CAD→GIS 转换准确率** | ≥90% | ≥92% | 人工抽样验证 200 图元，统计类别正确比例 |
| **几何信息完整度** | ≥95% | ≥97% | 转换前后几何顶点数统计 + 面积/长度对比 |
| **属性信息完整度** | ≥90% | ≥93% | 属性字段完整率统计 |
| **拓扑关系正确性** | ≥90% | ≥92% | 人工验证管线连接关系 |
| **处理效率** | 单张图纸 ≤5 分钟 | 单张 ≤3 分钟 | 100 张图纸批处理时间统计 |
| **设计审查覆盖度** | — | ≥85% | 设计健康报告问题检出率 |

### 10.2 消融实验（证明方案价值）

| 实验编号 | 实验配置 | 预期准确率 | 说明 |
|---------|---------|-----------|------|
| A | 仅规则引擎（无 LLM） | ~72% | 基准线，证明规则盲区 |
| B | 规则引擎 + 主动学习反馈 | ~85% | 证明主动学习价值 |
| C | 规则引擎 + LLM 双引擎 | ~90% | 证明 LLM 语义辅助价值 |
| D | 完整方案（C + 主动学习 + 设计审查） | **≥92%** | 完整方案目标值 |

### 10.3 测试数据集

| 数据集 | 数量 | 来源 | 用途 |
|------|------|------|------|
| 组委会提供图纸 | 50~100 张 | 赛题组委会 | 主要测试集 |
| 自建测试图纸 | 30 张 | 团队自行设计的边界案例 | 边界条件测试 |
| 人工标注测试集 | 200 图元 | 团队标注 | 准确率评估基准 |

### 10.4 测试用例设计

| 测试类别 | 测试文件 | 测试内容 |
|---------|---------|---------|
| 单元测试 | `tests/test_input_parser.py` | CAD 解析函数正确性 |
| 单元测试 | `tests/test_preprocessor.py` | 几何清洗效果验证 |
| 单元测试 | `tests/test_rule_engine.py` | 规则引擎分类准确率 |
| 单元测试 | `tests/test_llm_engine.py` | LLM 语义推理准确性 |
| 单元测试 | `tests/test_semantic_mapper.py` | 双引擎融合策略验证 |
| 集成测试 | `tests/test_pipeline.py` | 端到端转换流程验证 |
| 性能测试 | 基准测试脚本 | 处理效率/内存占用 |
| 人工评估 | 标注工具 | 准确率统计 |

---

## 十一、风险分析与应对措施

| 风险 | 概率 | 影响 | 应对措施 |
|------|------|------|---------|
| **LLM 推理环境限制** | 中 | 高 | 降级策略：无 GPU 环境 → 使用 DeepSeek API 调用；离线权重预加载 |
| **CAD 图纸多样性** | 高 | 高 | 规则库持续扩展 + LLM 二次判别 + 主动学习反馈闭环 |
| **DWG 版本兼容性** | 中 | 中 | ODA File Converter 多版本测试 + LibreDWG 备用 |
| **几何精度损失** | 低 | 高 | 矢量原生处理，不栅格化；Shapely 2.0+ 精确几何运算 |
| **开发进度延期** | 中 | 中 | 严格里程碑管理 + 每周进度评审 + 风险提前暴露 |
| **团队协作效率** | 低 | 中 | 明确数据协议接口 + 代码评审 + 统一开发规范 |
| **LLM 幻觉问题** | 中 | 高 | 双重校验机制（规则+LLM 冲突标记人工确认）+ 结构化 JSON 输出约束 |
| **QGIS 插件兼容性** | 低 | 中 | QGIS 3.22+ 多版本测试 + 插件依赖最小化 |

---

## 十二、参考文献

### 12.1 学术论文

1. **CADSpotting: Robust Panoptic Symbol Spotting on Large-Scale CAD Drawings**, Mu et al., arXiv:2412.07377

2. **VecFormer: Point or Line? Using Line-based Representation for Panoptic Symbol Spotting in CAD Drawings**, Wei et al., NeurIPS 2025

3. **ENGINUITY: A Dataset and Benchmark for Visual-Language Understanding of Engineering Diagrams**, MIT, 2025

4. **DesignQA: Evaluating Large Language Models on Understanding Engineering Documents**, arXiv:2606.03410

5. **GAT-CADNet: Graph Attention Network for Panoptic Symbol Discovery in CAD Drawings**, Zheng et al., arXiv:2201.00625

### 12.2 开源项目

6. **ezdxf** — Python DXF 文件解析库，https://ezdxf.mozman.at/

7. **Shapely** — Python 几何操作库，https://shapely.readthedocs.io/

8. **GeoPandas** — 地理空间数据处理，https://geopandas.org/

9. **CAD to GIS Convert** — QGIS 插件，本项目底层依赖，`project/lib/cad_to_gis_convert/`

10. **Qwen2.5-7B** — 开源大语言模型，https://github.com/QwenLM/Qwen2.5

### 12.3 技术文档

11. **通信工程 CAD 制图规范** — 行业标准参考

12. **OGC GeoPackage 规范** — GIS 输出格式标准

13. **QGIS Python API 文档** — 插件开发参考

---

> 📌 **本 DEVELOP_PLAN.md 整合的根目录原始文档（整合后不再使用）**：
> - `子赛题2-多源异构工程数据融合-开发文档.md`
> - `子赛题2-融合语义理解大模型-完整开源方案与架构设计.md`
> - `赛题2融合语义理解-完整需求与开发方案.md`
>
> 整合原则：保留三份文档的核心内容，删除重复，统一架构描述，适配当前项目文件结构
