# 图例感知 + 大模型增强开发方案

> 2026-08-08 | 分支：`develop/legend-recognition`（已同步 0-basic-environment 的 5fe0109）
> 依据：`plans/图框图例过滤与视觉指纹方案.md`（问题诊断）+ `根目录 AICV论文分析.txt`（符号识别 SOTA）+ 网络调研（VecFormer / 工程图 VLM 基准）
> 目标：把图纸图例当作**重要信源**，结合大模型，提高**未知图纸**（未见过的新工程/新图层命名）的识别准确率

---

## 0. 现状确认（已完成的合并）

- `develop/0-basic-environment` 与 `origin/develop/0-basic-environment` 均停在 `5fe0109`（图例符号过滤 + BOEDER 正则修复 + 干净抽检 CSV）。
- `develop/legend-recognition` 已合并 `5fe0109`（merge 提交 `4e92739`/`2e688c7`），HEAD=`7b49a8e`，工作区干净，原分支未动。
- 分支上已落地（来自 5fe0109）：
  - `preprocessor.py` 的 `_filter_legend_elements()`：硬编码 AGA bbox `(617888,3706850)-(617906,3706910)` + 长度阈值 `2.0m` 过滤图例区短线/点符号。
  - `rule_engine.py` 的 `_is_ignored()` 正则修复（BOEDER/COMPASS 漏网）。
  - `CADPrimitive.color` / `linetype` 已由 `input_parser.py` 从 DXF 实体直接填充，`ConfidenceFramework.compute_n1` 已使用。

---

## 1. 三个信源的综合结论

### 1.1 图例方案的硬结论（关键约束）

- **图例是手绘的线型样本 + 点符号 + BOM 表**，画在业务图层上（`MICRO CABLE 48FO`、`GC EXISTING`…），所以按图层名的 `ignored_name_patterns` 拦不住，必须靠**空间位置 + 几何长度**。
- **图例线恰好 1.41m**（CAD 1×1 方格斜边），真实缆段中位数 18.7m、P10=2.3m → 2m 阈值有安全边际（但需在印尼 APD 复核入户短线）。
- **循环论证警告**：图例与 pipeline 读的是**同一个信号源（图层名）**——用图例验证 pipeline = 循环论证。图例的**真正增量**是：
  1. 空间排除（bbox 内过滤）——高价值；
  2. **视觉指纹**（color/linetype，独立于图层名的第二信号）——中价值，可分类 0 层炸散线；
  3. 图层名语义确认——中价值，但**不能作独立验证**。

### 1.2 AICV 论文分析的结论（符号识别 SOTA 演进）

- 图像检测（Faster R-CNN/YOLO/FCOS）在 CAD 上不是最优（栅格化丢失矢量几何精度，AP50 0.65~0.69）。
- 图/点云方法（GAT-CADNet、SymPoint、CADSpotting）逐步保留矢量精度但复杂。
- **VecFormer（当前 SOTA，NeurIPS 2025）**：线基表示（line-based representation）+ Point Transformer V3 + 双分支解码 + Branch Fusion Refinement。类型无关、泛化强、不依赖先验信息。官方开源 `github.com/WesKwong/VecFormer`。
- **工程图 VLM 调研**（MechVQA/MechVL、AECV-Bench、DrawingVQA）：通用多模态 LLM 在工程图上**脆弱**（高标注密度、符号杂乱、空间关系推理弱），需要领域微调或**结构化输入**；说明「把整张图丢给 LLM 赌它全懂」不可行。

### 1.3 综合后的设计取向

> **不要**端到端训练 VecFormer 或微调大 VLM（算力/标注成本高，脱离赛题）。
> **要**把 VecFormer 的「线基 + 不依赖先验 + 图例作锚」思想，用**轻量几何特征 + 规则 + LLM 少样本**在现有六层流水线中落地。

图例本身就是一张**「图层名 → 类型」的 ground-truth 字典**，且带独立 TEXT 标注（设计师意图）。对未知图纸，这是**零标注可获得的先验**——比全局映射表更贴合单张图纸。

---

## 2. 方案总览（适配现有六层流水线）

新增一个**「图例感知」层**（层2.5，位于层2 预处理之后、层3 语义映射之前），产出三样东西注入下游：

```
层1 输入解析 ──► 层2 预处理(含现有硬编码图例过滤) ──► 层2.5 图例感知(新增) ──► 层3 语义映射(规则+LLM)
      ▲                                        │                        │
      │                                        └─► legend_regions(bbox) ─┘
      │                                            legend_dictionary(图层→类型 + 视觉指纹)
      │                                            legend_text(图例TEXT，作LLM少样本)
```

- **层2.5 输出 A：`legend_regions`**（自动识别图例区 bbox，替代硬编码 bbox）→ 驱动过滤。
- **层2.5 输出 B：`legend_dictionary`**（图例区「短线/点 + 相邻 TEXT → 类型 + 视觉指纹」）→ 作为规则引擎的**本地补充映射源** + 0 层线视觉匹配的指纹库。
- **层2.5 输出 C：`legend_text`**（图例 TEXT 标注）→ 注入 LLM prompt 作**少样本/意图证据**。

关键原则：**视觉指纹是独立信号**（color/linetype 在实体/图层表上，与图层名字符串解耦），用它分类 0 层线才能避开循环论证；图层名维度的图例字典只作**本地补充/兜底**，不覆盖全局映射表。

---

## 3. 分阶段实施

### Phase 0：数据&特征验证（不改逻辑，先取证）

- [ ] 用 ODA/accoreconsole 转一份带 LAYER 表的 DXF，dump 各业务图层的 `color`/`linetype` 实际值，确认**图层级视觉特征是否有区分度**（光缆=Continous? 管道=Dashed?）。
- [ ] 确认 `input_parser.py` 是否读取了 **LAYER table**（实体 `color=0/ByLayer` 时真正颜色在图层表上）。当前只读实体 `entity.dxf.color/linetype`，**ByLayer 实体会拿到 0/ByLayer**，指纹需从图层表解析。
- [ ] 印尼 APD 数据复核：是否有 `<2m` 的真实 FTTH 缆段（评估 2m 阈值误杀风险，必要时按图层/是否带 TEXT 折中）。

**产出**：一份 `documents/图例视觉指纹取证.md`，决定指纹用实体 vs 图层表、阈值是否可移植。

### Phase 1：图例区自动识别（替代硬编码 bbox，解决「未知图纸」泛化）

新增模块 `cad2gis/legend_recognizer.py`（层2.5a）。

**方法**（轻量，复用 VecFormer「线基 + 不依赖先验」思想的最小实现）：
1. 收集「短线」（length < `legend_shorts_max`，复用 2m 阈值）与所有 Point 的质心坐标。
2. 用 **DBSCAN**（eps≈图例格距，min_samples≈图例条目数下界）或网格密度统计聚类，得到候选图例区。
3. 校验候选区：区内**图层名种类数 ≥ 阈值**（图例一个小区块含 10+ 不同图层名）+ 伴随 TEXT 标注 → 判定为图例区。
4. 返回 `legend_regions: List[bbox]`。

**适配**：`preprocessor._filter_legend_elements` 从「手量 `_AGA_LEGEND_BBOX`」改为「接收 `legend_regions` 列表」；`keep_legend` 开关保留。

**配置**：`config/default_rules.json` 新增 `legend` 段（`dbscan_eps`、`min_samples`、`min_layer_diversity`、`shorts_max_length`）。

### Phase 2：图例「图层名→类型 + 视觉指纹」字典构建（层2.5b）

在 `legend_recognizer.py` 内新增 `build_legend_dictionary(prims, legend_regions, standard_schema)`：

1. 对每个图例区，取区内短线/点，配合近邻 TEXT（复用 `annotation_processor` 的距离关联逻辑）解析出「`图层名 → 类型名`」条目（如 `MICRO CABLE 48FO → CABLE`，`GC EXISTING → INFRASTRUCTURE`）。
2. 对每条记录提取视觉指纹：`{layer_color, linetype, geom_type, 长度特征}`。
3. 输出 `LegendDictionary`：
   - `layer_to_code: Dict[str, str]`（本地映射，供规则引擎兜底）；
   - `fingerprint_signatures: List[{fingerprint, code}]`（供 0 层线最近邻匹配）；
   - `designer_labels: List[{layer, text, code}]`（供 LLM 少样本）。

**数据类**：`models.py` 新增 `LegendRegion`、`LegendEntry`、`LegendDictionary`（dataclass，含 at 视觉指纹）。

### Phase 3：两级消费

#### 3a. 规则引擎本地补充映射（`rule_engine.py`）
- `RuleEngine` 增加可选 `legend_dict` 参数；`match_by_layer` 在全局 `layer_index` 未命中时，回退查 `legend_dict.layer_to_code`，命中标记 `match_type="legend_local"`（R≈0.7，**必须进 review**，因为图例是设计师手绘、可能跨工程不可靠）。
- 绝不把 `legend_local` 加入 `SEMANTIC_HIT_MATCH_TYPES`（保持「图例只能补充、不能自动接受」的保守口径）。

#### 3b. 0 层线视觉指纹匹配（`semantic_mapper.py` / 新 `visual_matcher.py`）
- 对 `layer=="0"` 且规则未命中的线，提取其已解析的 `{color, linetype}` 指纹，与 `legend_dict.fingerprint_signatures` 做最近邻（颜色距离 + 线型硬匹配 + 几何类型一致），输出带置信度的候选。
- 置信度 < `visual_match_threshold` → 交 LLM/人工。

### Phase 4：LLM 少样本增强（`llm_engine.py`）

按 `llm_engine.py` 现有 `build_llm_prompt` 扩展（不破坏现有签名）：
1. **视觉特征入 prompt**：`color`、`linetype`（含 `ByLayer` 回退说明）加入 `tmpl.format(...)`。
2. **图例少样本**：新增可选参数 `legend_context`，把 `legend_dict.designer_labels` 渲染成「图纸自家图例示例」拼进 user 消息，让 LLM 先学再看低置信度图元。
3. **图例 TEXT 作意图证据**：同区 TEXT 标注一并给出，降低 LLM 从零猜谜的幻觉率（对应 MechVQA/DrawingVQA「通用 MLLM 在工程图上脆弱」的结论——用结构化文本+图例锚点替代裸图）。

只在 `_stage3d_llm_candidates`（LLM 候选，不覆盖规则）与 `SemanticMapper.apply_llm_if_needed` 触发，保持「LLM 永不直接晋级自动集」现状。

---

## 4. 流水线改造点（最小侵入）

| 文件 | 改动 |
|---|---|
| `cad2gis/legend_recognizer.py`（新增） | 图例区自动识别 + 字典+指纹构建 |
| `cad2gis/preprocessor.py` | `_filter_legend_elements` 改收 `legend_regions`；新增 `legend_recognize` 调用点 |
| `cad2gis/rule_engine.py` | `RuleEngine` 增 `legend_dict`；`match_by_layer` 加 `legend_local` 回退 |
| `cad2gis/semantic_mapper.py` | 0 层线视觉指纹匹配；`apply_llm_if_needed` 传 `legend_context` |
| `cad2gis/llm_engine.py` | `build_llm_prompt` 加 `color/linetype/legend_context` |
| `cad2gis/models.py` | 新增 `LegendRegion/LegendEntry/LegendDictionary` |
| `cad2gis/pipeline.py` | 层2.5 `legend_recognize` 步骤；`legend_dict` 透传层3 |
| `config/default_rules.json` | 新增 `legend` 段配置 |
| `cad2gis/__main__.py` | 新增 `--no-legend-auto` 调试开关（默认开） |

**回归红线**：基线 407 passed（1 skipped）不得下降；新增测试 `test_legend_recognizer.py`、`test_visual_matcher.py`、`test_llm_legend_context.py`。

---

## 5. 验证策略（避开循环论证）

- **图例过滤**：对比过滤前后 GPKG 输出，CABLE/INFRASTRUCTURE/SITE 误判图例条目数下降（沿用 5fe0109 的干净抽检 CSV 口径）。
- **视觉指纹（独立信号）**：用 0 层炸散线做**留一验证**——从图例字典剔除目标类型后回归，看能否凭 color/linetype 恢复分类；这是唯一能证明「独立于图层名」的测试。
- **LLM 少样本**：固定低置信度样本集，A/B 对比「无图例上下文 vs 有图例上下文」的准确率差；用 `review_required` 命中率与 `llm_abstained`（拒答）率衡量。
- **未知图纸泛化**：挑 1~2 张**不在训练映射表覆盖**的印尼/摩洛哥新图纸，验证图例自动识别 + 本地字典确实能补上全局表缺失的图层（真·「未知图纸」场景）。

---

## 6. 风险与取舍

| 风险 | 缓解 |
|---|---|
| 图例图层名与全局映射表信号同源（循环论证） | 视觉指纹作独立信号；`legend_local` 强制 review；图例字典只兜底不自动接受 |
| 2m 阈值误杀入户短线 | Phase 0 印尼复核；必要时按图层/带 TEXT 折中 |
| 图例自动识别误判（DBSCAN 聚错） | 图层多样性 + 伴随 TEXT 双重校验；`--no-legend-auto` 回退硬编码 bbox |
| ByLayer 实体拿不到真颜色 | Phase 0 验证；从 LAYER table 解析 `ByLayer` 色 |
| LLM 成本/幻觉 | 复用现有缓存 + 仅低置信度触发 + 图例少样本降幻觉；不直接晋级自动集 |

---

## 7. 建议推进顺序

1. **Phase 0**（取证，1 项调研）→ 2. **Phase 1**（图例自动识别，替代硬编码 bbox）→ 3. **Phase 2+3a**（图例字典 + 规则回退）→ 4. **Phase 3b**（0 层视觉指纹，独立信号验证）→ 5. **Phase 4**（LLM 少样本增强）。

优先级：Phase 1（泛化刚需）> Phase 3b（独立信号，价值最高）> Phase 2/3a（本地字典补充）> Phase 4（LLM 增强，成本最高放最后）。