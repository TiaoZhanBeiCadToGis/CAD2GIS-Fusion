# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> 本文件是开发速查。完整说明见 `README.md`(使用者总览)、`docs/赛题定位与指标.md`(赛题边界+指标现状)、`docs/architecture/development-standards.md`(26 条 [STD-XX] 权威标准)、`docs/progress/HANDOFF.md`(当前状态)、`docs/progress/ISSUES.md`(卡点/待办/方案)。

## 是什么

电信工程 CAD(DWG/DXF)→ 标准 GIS 要素的智能转换,面向 FTTH 光纤到户,挑战杯赛题2。6 层流水线 + 规则/LLM 双引擎 + 置信度框架。Python 3.12。

## 环境与命令

```bash
# ⚠️ PATH 上的 python 是 Anaconda base,缺 ezdxf/shapely/pytest,naive `python -m pytest` 会 ImportError。
#    用本项目自有 venv(project/.venv,Python 3.12.4,ezdxf 1.4.4 / shapely 2.1.2 / pytest 9.1.1):
PY=/d/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe   # 本项目 .venv;PowerShell $PROFILE 已设 $PY/$env:ODA_CONVERTER
# venv 不在则建: /d/code.app/Anaconda/python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt
"$PY" -m pip install -r requirements.txt                       # 装依赖到该 venv
"$PY" -m cad2gis -i <input.dxf|dwg> -o <out> -f gpkg           # 单文件
"$PY" -m cad2gis -i <dir> -o data/output --batch              # 批量(目录)
"$PY" -m cad2gis -i x.dwg -o x.gpkg -f gpkg --enable-llm      # 启用 LLM(低置信度触发)
"$PY" -m cad2gis ... --source-epsg 4547 --target-epsg 4326    # 显式重投影(默认 null 透传)
"$PY" -m cad2gis ... -v                                        # 详细日志
```

CLI flags:`-i/--input`(文件或目录)、`-o/--output`、`-f/--format {geojson,gpkg,shapefile}`、`--enable-llm`、`--config-dir`、`--batch`、`--source/--target-epsg`、`-v`。默认格式 config 里是 `geojson`,CLI 未指定时 fallback `gpkg`。

**DWG 必需 ODA File Converter**:`dwg_converter.find_oda()` 查 `ODA_CONVERTER` 环境变量 → PATH → Windows 默认路径。DXF 无外部依赖。ODA 环境变量已写注册表(用户级),但新会话可能继承不到——`--input *.dwg` 报错时临时 `ODA_CONVERTER=... python ...` 注入,或重启会话。

**LLM(可选,默认关)**:仅低置信度样本触发。在项目根建 `.env`(已 gitignore):`OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL`。不启用时纯规则运行,测试用 `_FakeLLM` mock。LLM 结果按 `(model, prompt)` sha256 缓存到 `config/llm_cache.json`(内存+磁盘,省 token)。

**services(FastAPI 薄壳,#50 接口契约锁定)**:
```bash
uvicorn services.conversion_api:app --reload --port 8000   # 或 python -m services.conversion_api
```
`GET /health`、`POST /convert`(上传或 `input_path`)、`GET /files/{job_id}/{filename}` 下载。响应只吐 `ctx.summary()`+`health_report`+`stats` 聚合,不暴露 `gis_features` 原始对象——加字段往 `summary()` 加 key,HTTP 天然向后兼容。

**抽检闭环(#52,最新)**:`python scripts/sample_for_inspection.py`(跑 pipeline→分层抽样→导待标注 CSV)、`python scripts/close_inspection_loop.py {accuracy|apply|curve|heuristic-label}`(算正确率/回写规则/提升曲线/启发式代理标签)。详情见 HANDOFF。

## 测试

```bash
"$PY" -m pytest tests/ -v                                   # 全量(389 passed,计数会变,以 HANDOFF 为准)
"$PY" -m pytest tests/test_layer3_rule_engine.py -v         # 单文件
"$PY" -m pytest tests/test_layer3_rule_engine.py::test_xxx -v   # 单用例
```
`$PY` 见上节(venv python)。

`pytest.ini` 已设 `pythonpath = .`、`testpaths = tests`。`cad2gis/__init__.py` 无导出,测试须写全路径 `from cad2gis.models import ...`。

`tests/conftest.py` 提供 `make_point/line/polygon/text` 工厂(造内存 CADPrimitive,绕开 DXF)+ `small_dxf`(ezdxf 动态生成小 DXF 到 `tmp_path`)+ `app_config`(真加载 config/)。**测试不依赖外部数据**,可复现;坐标用 50万/300万 量级模拟投影米。无 linter 配置。

## 架构(读多个文件才明白的部分)

### pipeline 实际执行顺序 ≠ "6 层"编号

层号是逻辑分层,`pipeline.py` 实际串联顺序如下(README §4 的图也是这个顺序,不是 1→2→3→4→5→6):

```
input_parser(1) → preprocessor(2) → link_codes(2b) → semantic_mapper(3)
  → build_gis_feature(5a) → annotation(3b) → topology(5c)
  → reproject(4) → output_writer(5b) → design_checker(6)
```

关键:语义映射(3)在 GIS 要素构建(5a)之前;标注空间关联(3b)和拓扑构建(5c)夹在要素构建之后、reproject 之前;坐标转换(4,默认 null 透传)在输出前才做。改 pipeline 顺序前先读 `pipeline.py` + README §4。

### 数据契约 = `cad2gis/models.py`

全项目共享数据模型,两组协作的唯一接口。改字段前确认下游兼容。

| 类 | 角色 | 关键 |
|---|---|---|
| `CADPrimitive` | 层1输出,原始图元 | `handle`(全文件唯一键 [STD-01]) / entity_type / layer / geometry / text_content / block_attrs / instance_code / source_file |
| `SemanticResult` | 层3输出 | handle / feature_type / standard_code / confidence / review_required |
| `GISFeature` | 层5输出,双层结构 | handle / standard_code / instance_id / geometry / fixed_props / source_crs |
| `NetworkNode/Edge` | 层5c拓扑 | id / geometry / us_node_id / ds_node_id |

`handle` 是图元唯一标识,串起 XData/标注/块属性,不可用自增索引替代 [STD-01]。`source_file` 全链路传递不得清除 [STD-04]。

### 规则引擎 6 路匹配(优先级降序,短路返回首个命中)

`exact_layer`(0.95)→ `code_prefix`(0.85)→ `layer_keyword`(0.80)→ `xdata`(0.80)→ `geometry`(0.70)→ `text`(0.65)。R 值供置信度综合。映射逻辑由两张 CSV 驱动(`config/layer_mapping.csv` + `encoding_mapping.csv`),不硬编码 [STD-12]。

### 双引擎 + 置信度

综合置信度 `Confidence = (N₁×0.5 + N₂×0.3) × R` [STD-14]。但**自动接受口径(#51)**:语义命中(exact_layer/code_prefix/layer_keyword/xdata/text)且无冲突 = 自动;几何兜底/未命中/冲突 = review。confidence 降级为排序用(旧公式 N₂≈0 数学封顶,曾致自动率 0)。LLM 仅对低置信度触发(`confidence_threshold` 默认 0.6)[STD-15]。

### 模块职责边界(易踩,完整表见 README §12)

- `input_parser`:ezdxf 解析,**先按几何类型 4 路分流再按图层** [STD-05];INSERT 只取插入点不展开 [STD-06];闭合多段线存 LineString+is_closed,不直接转面 [STD-07]
- `semantic_mapper`:只做图元→类型+属性,**不做拓扑和坐标** [STD-11]
- `topology_builder`:4 步法(提取端点→聚类去重→编号→分配上下游)[STD-20]
- `output_writer`:GeoPandas 直写,双层结构,CRS 透传
- `design_checker`:只输出警告建议,不做合格判定 [STD-19]
- `pipeline`:只串联调度,不实现算法
- `active_learning`/`metrics`:离线工具,不进 `pipeline.run()` 主路径
- UI/服务层只调 `cad2gis/*`,不实现算法

## 配置(`config/`)

| 文件 | 作用 |
|---|---|
| `default_config.yaml` | source/target_epsg(默认 null 透传)、tolerance、`confidence_threshold=0.6`、`endpoint_link_tolerance=1.0`、LLM 缓存、`output_format` |
| `default_rules.json` | 6 路匹配规则 |
| `layer_mapping.csv` | 原始 CAD 图层 → 标准 8 层(IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM)+ YSDM 编码 |
| `encoding_mapping.csv` | 编码转换映射 |
| `layer_fields.json` | 8 图层字段定义(源自赛方 xlsx) |
| `value_domains/` | 13 个值域码表(枚举校验) |
| `llm_prompts.yaml` | LLM 提示词模板 |

加载优先级:yaml → 环境变量 → 命令行参数。编码体系:STANDARD_CODE(YSDM 7 位,41/42/43 前缀 Point/Line/Polygon)+ INSTANCE_CODE(法国 FTTH 实例编号)双字段并存。**几何类型以 `ext_code` 独立字段为权威,不依赖编码末位** [STD-02]。

## 关键约束(别踩)

- **坐标系透传**:`source_epsg`/`target_epsg` 默认 null 不重投影,沿用输入原坐标系。赛方成品实测全 EPSG:4326。`SOURCE_CRS` 元字段双层记录。
- **要素级真精度不可得**:赛方只给"相似 GIS 参考"非配对真值,precision/recall/kappa 永久做不了(赛题约束非能力缺陷)。转 schema 一致性 + 分布对照 + 设计检查间接佐证。别再列"向赛方索要配对数据"。
- **`.env` 含真实 API key**(`.gitignore` 已忽略),push 前确认没提交。
- **`data/` 已纳入版本控制**(含 `cad_input/`+`reference/`+`output/` 等,含 .dwg/.shp/.gpkg 等二进制,见 `.gitignore` §4)。其中 `data/cad_input/` + `data/reference/` 含真实摩洛哥运营商(UNIFIBER/INWI)网络数据——**仓库公开前必须脱敏,或仓库设为 private**;push 前确认这一条。
- **融合方式**:直接改我们 `cad2gis/*` 代码,不 import 队友代码。`alt_impl/` 已删除。`docs/references/` 只读参考,不调用。
- **`feature_type` 口径**:中文细类型名(光缆/机房/箱体...)+ IGNORED_LAYER/未分类点线,非 8 标准层名;抽检正确率排除 IGNORED_LAYER。
- **output_writer 遗留 bug**:按"层"写 shp 时线/面几何混入同一文件会报错(non-polygon to POLYGON),批量/演示产物前要查。
- **编码规范**:用 `logging` 不用 `print`(CLI 摘要除外)[STD-23];业务错误用 `exceptions.py` 自定义异常不裸抛 [STD-24];长耗时操作给 `on_progress` callback [STD-25];配置文件 UTF-8 [STD-26]。

## Git / 协作

- 当前分支 `develop/0-basic-environment`(我们的开发分支)。`main` 跟踪队友的 CAD2GIS-Fusion。
- **不要批量合并队友分支**,选择性移植。移植清单见 `memory/branch-fusion-topology.md`。
- commit message 中文,摘要写在首行。`__main__.py` 已做 UTF-8 stdio 兜底(Windows 控制台 cp1252/gbk 打中文会崩)。

## 去哪看

- 赛题定位与指标:`docs/赛题定位与指标.md`(主攻赛题2,指标现状,开工前先看)
- 文档地图:`docs/README.md`(找文档先看这个)
- 当前进度/卡点/下一步:`docs/progress/HANDOFF.md`(开场先读)→ `docs/progress/ISSUES.md`(卡点+方案)→ `CHANGELOG.md`(#1-#62)
- 架构与数据流:`docs/architecture/architecture.md`、`docs/architecture/pipeline-dataflow.md`
- 26 条开发标准:`docs/architecture/development-standards.md`
- 赛方成品解读(评估基准来源):`docs/references/reference_output_analysis.md`
- 项目全景导览:`docs/architecture/项目全景导览.md`
- 协作开发指南:`docs/协作开发指南.md`(队友上手+AI协作规则)
- 待执行方案:`docs/plans/`(自动率提升/通用引擎重构/印尼策略)
