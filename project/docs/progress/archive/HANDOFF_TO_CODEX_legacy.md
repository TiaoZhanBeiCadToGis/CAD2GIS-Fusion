# 接手文档（喂给 Codex / 新 AI 协作者）

> 本文件是**一次性自包含接手上下文**。读完这一份就能动手。要查细节再按「权威文档地图」去读对应文件。生成日期 2026-08-16，当前 git 分支 `develop/0-basic-environment`。

> **合并后状态说明（2026-08-16）：** 本文记录的是远程提交 `ad353c6` 之前的接手基线，现已降为历史接手快照，不再单独作为当前开发依据。最新方法论先读仓库根 `AGENTS.md` 与 `skills/cad2gis-semantic-enrichment/SKILL.md`；最新数字看 `HANDOFF.md`，发布结果看 `RELEASE_NOTES_20260816.md`。本文中的435测试、旧 `final/AGA`/`final/Gorontalo` 路径以及旧抽检脚本命令均已被新版本替代。

---

## 1. 这是什么项目

**CAD2GIS**：电信工程 CAD（DWG/DXF）→ 标准 GIS 要素的智能转换，面向 FTTH 光纤到户网络。挑战杯竞赛作品，全称「智绘融通——面向通信基建的 CAD 到 GIS 智能语义转换与轻量审查系统」。

- 主攻**赛题 2**（CAD→GIS 数据贯通），轻量融入赛题 1（智能设计对接）、赛题 3（设计智能审查）。
- 语言 **Python 3.12**（用 PEP 604 联合注解，3.9 不可用）。
- 架构：**规则主链 + 可插拔 LLM 增强** + 置信度框架 + 人机协同主动学习。
- 两份示例结果主要靠**确定性规则、版面过滤、证据保留链**产生，**不能**表述为「LLM 已完成全量分类」。

## 2. 环境就绪（PowerShell，先 `cd project`）

```powershell
$PY = ".venv\Scripts\python.exe"   # 项目自有 venv，Python 3.12.4；PATH 上的 python 缺 ezdxf/shapely

# 测试（提交前必须全绿，远程发布基线 452 passed）
& $PY -m pytest tests/ -q
& $PY -m pytest tests/test_layer3_rule_engine.py -v

# 静态检查
& $PY -m ruff check cad2gis/ services/ tests/

# 跑流水线
& $PY -m cad2gis -i <input.dxf|dwg> -o <out> -f gpkg          # 单文件
& $PY -m cad2gis -i <dir> -o data/output --batch               # 批量
& $PY -m cad2gis -i x.dwg -o x.gpkg -f gpkg --enable-llm       # 启用 LLM

# 交付验证
& $PY scripts/validate_current_deliveries.py

# 抽检闭环
# 旧 sample_for_inspection.py / close_inspection_loop.py 已删除；
# 新的固定样本导出与指标计算入口仍待补齐，见 docs/progress/ISSUES.md。
```

**关键依赖与外部工具：**

- 解析 DXF 用 `ezdxf`，**无外部依赖**；解析 DWG 需先转 DXF，转换器按优先级 `AutoCAD accoreconsole → ODA File Converter → LibreDWG`，ODA 路径读环境变量 `ODA_CONVERTER`（已写入本机 `$PROFILE`）。
- 测试**零依赖**：`conftest.py` 工厂造内存 CADPrimitive，不依赖外部数据；LLM 用 `_FakeLLM` mock；DWG 转换用 `unittest.mock` 模拟，没有 AutoCAD/ODA 也能跑。
- LLM 可选，默认关闭。启用需在 `project/` 建 `.env`（`OPENAI_API_KEY` / `OPENAI_BASE_URL`，兼容 OpenAI 协议任意服务）。`.env` 已 gitignore，含真实 key，**push 前确认**。
- `import` 必须全路径：`cad2gis/__init__.py` 无导出，须写 `from cad2gis.models import ...`。

## 3. 权威文档地图（信息只从这些地方来，别自由发挥）

| 文档 | 角色 | 什么时候读 |
|---|---|---|
| `README.md`（在仓库根 `CAD2GIS/`，不在 project/） | 唯一入口：宏观思路 + 25 模块函数列表 + 测试对照 + 配置说明 | 定位功能归属时 |
| `docs/progress/HANDOFF.md` | **唯一数字权威**：自动率/正确率/测试数/下一步 | 每次开工第一件事 |
| `docs/progress/ISSUES.md` | **唯一任务权威**：卡点/待办/优先级(P0→P3) + 验收标准 | 领任务、报问题 |
| `docs/progress/CHANGELOG.md` | 变更历史 #1-#77+（**只追加不修旧条目**） | 完成任务后记录 |
| `docs/architecture/development-standards.md` | 26 条编码规范 [STD-XX] | 写代码前查相关条目 |
| `docs/references/` | 只读参考（赛方成品解读） | 背景调研，**永不修改** |
| `docs/archive/` | 已归档旧文档 | **不作开发依据**，仅追溯历史 |

> ⚠️ 旧文档（CLAUDE.md、协作开发指南、赛题定位等）已归档到 `docs/archive/`。路径以 README.md + 本表为准。核心原则：**每个事实只有一个权威来源**——数字→HANDOFF，任务→ISSUES，历史→CHANGELOG，函数归属→README §六，编码规则→development-standards。

## 4. 当前状态（数字快照，权威在 HANDOFF.md）

| 指标 | 值 |
|---|---|
| 测试 | **435 passed**（31 warnings），基线只能多不能少 |
| 摩洛哥 AGA | 1046 CAD entities；173 个确认业务对象；**173/173 自动接受**；健康 0.750；验证错误 3078 |
| 印尼 Gorontalo v6 | 6940 CAD entities；253 个确认业务对象；**253/253 自动接受**；健康 0.730；验证错误 3835 |
| 人工正确率 | 校对4.0.1 复核完成 **46/46 = 100%**（59 条=46 定论全对 + 13 不确定 + 0 错；95% CI 92.3%~100%） |
| 拓扑端点引用 | AGA 84/358（179 线，23.5%）；Gorontalo 0/13282（6641 线） |
| 权威输出 | `data/output/final/AGA/` 与 `data/output/final/Gorontalo/`（GPKG + 审计 JSON） |
| services | FastAPI 已落地（`services/conversion_api.py`），真实 DWG 全链路**未测** |
| qgis_plugin | **未开发** |

> ⚠️ **口径红线**：`173/173`、`253/253` 是「已确认业务对象的自动接受率」，**不是**整张 CAD 的正确率/召回率/人工准确率。当前报告仍分别记录 3078、3835 个验证错误（主要是源 CAD 缺业务字段）。真实正确率必须靠冻结样本 + 人工 ground truth。

## 5. 架构速查

### 5.1 Pipeline 实际执行顺序（11 阶段）

```
parse(1) → preprocess(2) → object_assembly(2c) → link_codes(2b) → semantic_map(3)
  → build_features(5a) → annotation(3b) → topology(5c) → context_refine(3c)
  → llm_candidates(3d) → reproject(4) → write(5b) → design_check(6) → audit_report(7)
```

### 5.2 数据契约 = `cad2gis/models.py`

| 类 | 角色 | 关键 |
|---|---|---|
| `CADPrimitive` | 层 1 输出 | `handle`(全文件唯一键 [STD-01])/ entity_type / layer / geometry / block_name / block_attrs / instance_code / source_file |
| `SemanticResult` | 层 3 输出 | handle / feature_type / standard_code / confidence / review_required / attributes(candidates) |
| `GISFeature` | 层 5 输出 | handle / standard_code / instance_id / geometry / fixed_props / source_crs |
| `NetworkNode`/`NetworkEdge` | 层 5c 拓扑 | id / geometry / us_node_id / ds_node_id |

### 5.3 模块边界红线（违反即返工）

- `input_parser`：只解析；INSERT 只取插入点不展开 [STD-06]；闭合多段线存 LineString+is_closed [STD-07]
- `semantic_mapper`：只做图元→类型+属性，**不做拓扑和坐标** [STD-11]
- `object_assembler`：只标注 object_id/object_role/source_handles，**不删除图元**
- `context_inference`：只产 candidate（`promotion_enabled=False`），**不覆盖确定性规则**
- `topology_builder`：真实端点候选召回+评分排名，拒判平行线/中部设备/低分
- `design_checker`：只输出警告建议，不做合格判定 [STD-19]
- `pipeline`：只串联调度，不实现算法
- `active_learning`/`metrics`/`inspection`：离线工具，不进 `pipeline.run()` 主路径
- `services/*`：只调 `cad2gis/*`，不实现算法

### 5.4 双引擎 + 自动接受口径

规则 **6 路匹配**（优先级降序，短路返回首个命中）：

```
exact_layer(0.95) → code_prefix(0.85) → layer_keyword(0.80) → xdata(0.80) → geometry(0.70) → text(0.65)
```

映射由 `layer_mapping.csv` + `encoding_mapping.csv` 驱动 [STD-12]。

**自动接受**：语义命中（exact_layer/code_prefix/layer_keyword/xdata/text）且无冲突 = auto；几何兜底/未命中/冲突 = review。LLM 仅处理 none/geometry_pattern，**不可覆盖语义规则**。

**置信度公式 [STD-14]**：`Confidence = (N₁ × 0.5 + N₂ × 0.3) × R`，其中 N₁=直接观测（图层名/几何/实体类型/颜色/线型）、N₂=上下文隐含（XData/文字/块属性/邻近）、R=规则匹配度。

## 6. 配置（`config/`）

| 文件 | 作用 |
|---|---|
| `default_config.yaml` | source/target_epsg、tolerance、confidence_threshold、auto_rate 开关 |
| `default_rules.json` | 6 路匹配规则 |
| `layer_mapping.csv` | CAD 图层 → 标准 8 层 + YSDM 编码 |
| `encoding_mapping.csv` | 编码转换映射 |
| `layer_fields.json` | 8 图层字段定义（源自赛方 xlsx） |
| `value_domains/` | 13 个值域码表 |
| `llm_prompts.yaml` | LLM 提示词模板 |

标准 8 层：**IMB / SITE / BOITE / CABLE / PTECH / INFRASTRUCTURE / ZNRO / ZPM**，另有证据层 `CAD_TEXT`、`CAD_LAYOUT`、`SCHEMATIC_LINK` 保留非业务数据。

## 7. 编码规范（权威依据 development-standards.md，26 条 [STD-XX]）

关键几条（写代码前查完整 26 条）：

- [STD-01] Handle 作为图元唯一标识，贯穿各层
- [STD-02] 几何类型以 `ext_code` 为权威，**不依赖编码末位**
- [STD-11] semantic_mapper 不做拓扑和坐标
- [STD-18] 双层结构输出（固定字段 + JSON 兜底）
- [STD-19] design_checker 只警告不做合格判定
- [STD-23] 日志用 `logging`，不用 `print`
- [STD-24] 自定义异常不裸抛 Exception
- [STD-25] 长耗时给 `on_progress`
- [STD-26] 配置文件 UTF-8

注释风格：模块头 `# -*- coding: utf-8 -*-` + 中文 docstring（模块名 + 流水线层级 + 功能 + 参照标准 + 依赖）；公开函数中文 docstring；行内注释解释「为什么」非「做什么」。测试用 AAA 模式。

## 8. 当前任务优先级（权威在 ISSUES.md「优先级排期」）

**已完成 P0**：BOM 修正 curve 验证（86.8%→100%）、文档数字同步、健康评分 README 加粗警告、图例符号过滤、AGA 正确率基线（46/46=100%）。

**P1（显著改善答辩数字）**

1. 印尼抽检 50 条 → AI 预标 + 人工复核（1 天）【H2】
2. ~~AGA 正确率基线~~ ✅ 已完成

**P2（加分项）**

3. qgis_plugin adapter + 骨架（不依赖 QGIS 的 adapter + pytest，1-2 天）【A7】
4. services 真实 DWG 全链路 → curl 上传 .dwg → 转换 → 下载（0.5 天）【H6】
5. 摩洛哥规则验证 + 属性字典 + 颜色/线型指纹（1-2 天）【A8】——图例=局部真值，填 `CABLE.MODE_POSE`/`INFRASTRUCTURE.TYPE` 字段，提 CODE 提取率

**P3（加分）**：扩抽检样本到 150-200 收窄 CI。

**当前开发入口（2026-08-09 起）**：执行顺序、权威输出路径、验收标准以 `OUTPUT_CLEANUP_20260809.md` 与 `DEVELOPER_NEXT_STEPS_20260809.md` 为准。

## 9. 关键约束与红线（踩了返工或答辩穿帮）

1. **坐标系透传**：`source_epsg`/`target_epsg` 默认 null 不重投影；`SOURCE_CRS` 双层记录。赛方成品实测全 EPSG:4326，但 CAD 输入是 UTM 投影米（疑似 32629）——**不重投影是用户明确口径，别当 bug 改**。
2. **编码体系**：`STANDARD_CODE`（YSDM 7 位）+ `INSTANCE_CODE` 双字段并存；几何类型以 `ext_code` 为权威。
3. **规则和数据分离**：加图层映射只改 CSV/JSON 配置，不碰 Python；改匹配逻辑才改 `rule_engine.py`。
4. **ODF ≠ 箱体**：ODF=光配线架，standard_code `4303013`（机房/配线架），不是 `4103011`（箱体）。#76 刚修过这个 bug，别再加回去。
5. **`.env` 含真实 API key**，gitignore 已忽略，push 前确认。
6. **数据脱敏**：`data/cad_input/` + `data/reference/` 含摩洛哥运营商数据，公开仓库前脱敏。
7. **alt_impl/ 已删除**：融合 = 直接改 `cad2gis/*`，不 import 队友代码。`main` 分支是队友版本，`develop/0-basic-environment` 是我们主线，**不批量合并 main、不主动 push**。
8. **feature_type 口径**：中文细类型名（光缆/机房/箱体…），非 8 标准层名。

## 10. 提交门槛（DoD，缺一不可）

- [ ] `pytest tests/ -q` 全绿零回归（基线 435，只能多不能少）
- [ ] `ruff check` 不引入新错误
- [ ] 改 pipeline 行为 → 附真实数据重跑结果对比
- [ ] 改数字 → 同步更新 HANDOFF.md 数字表
- [ ] `git diff --stat` 确认改动范围符合预期，无顺手修改
- [ ] 未提交：`.env`、`__pycache__/`、`*.pyc`、`data/output/` 临时产物、`.pytest_cache/`
- [ ] 不改的文件没动：`docs/archive/`、`docs/references/`、`data/cad_input/`、`data/reference/`
- [ ] 任务完成 → ISSUES 对应条目标 ✅（附验证日期）+ CHANGELOG 末尾追加 `## #<编号> 标题(yyyy-mm-dd)`（编号=当前最大+1=**#78** 起，只追加不改旧条目）
- [ ] commit message 中文、首行摘要（`feat(#78): xxx` / `fix: xxx` / `docs: xxx`），结尾附 `Co-Authored-By: Claude <noreply@anthropic.com>`

## 11. 答辩口径红线（写文档/报告别踩）

1. **自动率 ≠ 正确率**：自动率是「不用人工看」的比例，不等于分对了。
2. **无配对真值**：赛方只给相似参考，要素级 precision/recall 永久做不了（赛题约束非能力缺陷），转抽检正确率 + 分布对照 + 设计检查间接佐证。
3. **摩洛哥/印尼分开讲**：自动率差 33pp 是数据质量差异，不是算法不稳定。
4. **健康分不可跨国比**：印尼 0.93 > 摩洛哥 0.75 是评分偏倚（泛名层沉默不报错），健康 ≠ 分类质量。
5. **诚实区分数据约束 vs 能力缺陷**：CAD 没有的字段不算准确率分母；泛名层无解是输入数据质量。

## 12. 上手三步（建议 Codex 先做这些）

1. `cd project` → `& $PY -m pytest tests/ -q` 确认 435 passed 绿基线。
2. 读 `cad2gis/pipeline.py` + `cad2gis/models.py`，对照上文 11 阶段顺序建立心智模型。
3. 挑一个 P1/P2 任务（见 §8），先读 ISSUES 对应条目 + 目标模块头 docstring，再动手。
