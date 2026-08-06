# CAD2GIS — 电信工程 CAD 智能转 GIS

> 通信工程 CAD 图纸(DWG/DXF)→ 标准 GIS 要素的智能转换,面向 FTTH 光纤到户网络。
> 挑战杯竞赛项目。6 层流水线,规则引擎 + LLM 双引擎融合 + 置信度框架。

---

## 1. 项目简介

把电信工程的 CAD 图纸(光缆、箱体、技术点、机房等)自动转换为带语义分类和标准编码的 GIS 要素,输出 GeoJSON / GeoPackage / Shapefile。核心思路:

- **6 层流水线**:解析 → 预处理 → 语义映射 → 标注/拓扑 → 输出 → 设计检查
- **双引擎融合**:规则引擎(确定性,6 路匹配)+ LLM(低置信度样本触发)
- **置信度框架**:N₁(几何观测)∧ N₂(语义上下文)× R(规则)→ 综合置信度,低于阈值转人工复核
- **CODE 双字段**:STANDARD_CODE(中国 YSDM 7 位分类码)+ INSTANCE_CODE(法国 FTTH 实例编号),两套维度并存
- **设计合理性检查**:7 大类校验(字段/孤立性/几何/数据逻辑),输出健康评分

---

## 2. 目录结构

```
project/
├── cad2gis/                  # ★ 核心代码(19 个模块,按流水线分层)
│   ├── input_parser.py       #   层1: CAD 解析(DXF via ezdxf,DWG via ODA 转 DXF)
│   ├── preprocessor.py       #   层2: 几何清洗(闭合转面/合并断线/去重/reproject)
│   ├── annotation_processor.py #  层2b/3b: TEXT CODE 预关联 + 标注空间关联
│   ├── rule_engine.py        #   层3a: 规则引擎(6 路匹配:exact_layer/code_prefix/...)
│   ├── llm_engine.py         #   层3b: LLM 语义引擎(OpenAI 兼容 API)
│   ├── semantic_mapper.py    #   层3c: 双引擎融合 + 置信度计算
│   ├── topology_builder.py   #   层5c: 网络拓扑(节点/边)+ 端点→设备 CODE 引用
│   ├── output_writer.py      #   层5: GIS 输出(GeoJSON/GPKG/Shapefile)
│   ├── design_checker.py     #   层6: 设计合理性检查(7 类校验)
│   ├── active_learning.py    #   主动学习闭环(低置信样本筛选→人工确认→回写规则)
│   ├── metrics.py            #   评估指标(precision/recall/F1/kappa + 对齐)
│   ├── dwg_converter.py      #   DWG→DXF(调用 ODA File Converter / LibreDWG)
│   ├── pipeline.py           #   ★ 总调度器(串联 6 层)
│   ├── __main__.py           #   命令行入口
│   ├── models.py             #   数据模型(数据契约)
│   ├── config.py / context.py #  配置加载 / 流水线上下文
│   ├── exceptions.py / utils.py
│
├── config/                   # 配置文件
│   ├── default_config.yaml   #   全局参数(坐标系/tolerance/置信度阈值)
│   ├── default_rules.json    #   规则集(6 路匹配规则)
│   ├── layer_mapping.csv     #   原始图层 → 标准 GIS 图层 + 编码
│   ├── encoding_mapping.csv  #   编码转换映射
│   ├── layer_fields.json     #   8 图层 124 字段定义(源自赛方 xlsx)
│   ├── field_truncation_aliases.json  # shp 10 字符截断名 → 全名
│   ├── value_domains/        #   13 个值域码表(枚举校验)
│   └── llm_prompts.yaml      #   LLM 提示词模板
│
├── tests/                    # 测试(15 文件,405 passed)
│   ├── conftest.py           #   工厂 fixture(动态生成 DXF,不依赖外部数据)
│   └── test_layer*.py        #   每层 golden 样例
│
├── data/                     # 数据(.gitignore 忽略,不入库)
│   ├── cad_input/            #   赛方 CAD 输入(2 份 DWG:印尼/摩洛哥)
│   ├── reference/            #   赛方参考数据(评估基准)
│   │   ├── golden/           #     4 份成品 GIS(标准答案,8 层 shp)
│   │   └── field_specs/      #     字段说明 xlsx
│   ├── output/               #   流水线输出产物
│   ├── ground_truth/         #   人工标注验证集(后续评估用,预留)
│   └── logs/                 #   运行日志(预留)
│
├── qgis_plugin/              # QGIS 插件(待创建,预留目录)
├── scripts/                  # 命令行工具(批量转换等,预留)
├── services/                 # 服务层(FastAPI/LLM 服务封装,预留)
├── models/                   # 模型权重(预留,.gitignore 忽略)
│
├── docs/                     # 文档(入口:docs/README.md 文档地图)
│   ├── README.md             #   ★ 文档地图(找文档先看这个)
│   ├── 赛题定位与指标.md      #   ★ 赛题1-3 定位与指标对照(开工前先看)
│   ├── 协作开发指南.md        #   协作规则 + AI 用法 + 文档更新规则
│   ├── 环境配置文档.md
│   ├── progress/             #   活的状态(权威来源):HANDOFF.md(数字)/ISSUES.md(卡点)/CHANGELOG.md(历史)
│   │   └── archive/          #     progress 旧文档(只读)
│   ├── architecture/         #   架构参考:architecture/pipeline-dataflow/development-standards/项目全景导览
│   ├── plans/                #   待执行方案:auto_rate_improvement_plan/通用引擎重构方案/印尼图纸处理策略
│   ├── inspection/           #   抽检闭环:标注指南/判断规则/样本分析
│   ├── references/           #   只读参考:赛方成品解读/xlsx分析/图层映射推断(含 cad_to_gis_convert 开源参考)
│   └── archive/              #   已归档过时文档(⚠️ 不作开发依据,每篇有归档头注)
│
├── requirements.txt
└── README.md                 # 本文件
```

> `qgis_plugin/`、`scripts/`、`services/`、`models/` 为产品化与模型权重预留目录。`qgis_plugin/` 待创建(见 ISSUES #A7)，`services/` 已落地(见 §11)。

---

## 3. 快速开始

### 依赖安装

```bash
# 虚拟环境(Python 3.12)
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux/Mac

pip install -r requirements.txt
# 注:当前开发机 venv 在同级 cadTogis/.venv(未随仓库迁入 project/),
#     可直接用 ../../cadTogis/.venv/Scripts/python.exe 代替 python。
```

### ODA File Converter(DWG 解析必需)

ezdxf 只能读 DXF,DWG 需先用 [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter) 转 DXF。安装后设环境变量:

```powershell
# Windows(用户级持久)
[Environment]::SetEnvironmentVariable("ODA_CONVERTER", "D:\Tools\ODAFileConverter\ODAFileConverter.exe", "User")
```

`dwg_converter.find_oda()` 会依次查:环境变量 `ODA_CONVERTER` → PATH → Windows 默认安装路径。

### LLM 配置(可选)

LLM 仅对低置信度样本触发(默认关闭)。启用需在项目根目录建 `.env`:

```
OPENAI_API_KEY=sk-xxx
OPENAI_BASE_URL=https://your-endpoint/v1   # 兼容 OpenAI 协议的任意服务
```

`.env` 已在 `.gitignore` 中,不入库。不启用 LLM 时流水线纯规则运行(测试用 `_FakeLLM` mock)。

### 一条命令跑通

```bash
python -m cad2gis -i "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \
                  -o data/output/morocco.gpkg -f gpkg
```

输出 GPKG + 转换摘要(要素数/映射率/健康评分/设计检查错误数)。

---

## 4. 6 层流水线

```
DWG/DXF
  │
  ├─[层1] input_parser       解析图元 → CADPrimitive + annotations
  ├─[层2] preprocessor       几何清洗(源投影坐标系,do_reproject=False)
  ├─[层2b] link_codes        TEXT CODE 预关联 → prim.instance_code
  ├─[层3] semantic_mapper    规则+LLM 融合 → SemanticResult(置信度)
  ├─[层5a] build_gis_feature 几何+语义 → GISFeature
  ├─[层3b] annotation        标注空间关联 → fixed_props(CAPACITE 等)
  ├─[层5c] topology          节点/边 + 端点→设备 CODE(ORIGINE/EXTREMITE)
  ├─[层4] reproject          坐标转换(默认透传 null 不转换)
  ├─[层5b] output_writer     写 GeoJSON/GPKG/Shapefile
  └─[层6] design_checker     7 类校验 → 健康评分
```

### 核心数据模型(`cad2gis/models.py`)

| 类 | 角色 | 关键字段 |
|---|---|---|
| `CADPrimitive` | 层1 输出,原始图元 | handle / entity_type / layer / geometry / text_content / block_attrs / instance_code |
| `SemanticResult` | 层3 输出,语义映射 | handle / feature_type / standard_code / confidence / review_required |
| `GISFeature` | 层5 输出,双层结构 | handle / standard_code / instance_id / geometry / fixed_props / source_crs |
| `NetworkNode/Edge` | 层5c 拓扑产物 | id / geometry / us_node_id / ds_node_id |

### 规则引擎 6 路匹配(优先级降序)

| 匹配类型 | R 值 | 依据 |
|---|---|---|
| exact_layer | 0.95 | 图层名精确匹配 layer_mapping |
| code_prefix | 0.85 | INSTANCE_CODE 前缀(BAT→IMB / CDI→CABLE 等) |
| layer_keyword | 0.80 | 图层名含关键词(CABLE/POLE/PIPE) |
| xdata | 0.80 | XData 应用名匹配 |
| geometry | 0.70 | 几何模式(面积/闭合性)兜底 |
| text | 0.65 | 文字模式匹配 |

短路返回首个命中,R 值供置信度综合 `(N₁×0.5 + N₂×0.3) × R`。

---

## 5. 数据说明

| 目录 | 内容 | 角色 |
|---|---|---|
| `data/cad_input/` | 2 份赛方 DWG:印尼 Gorontalo + 摩洛哥 AGA | 流水线**输入** |
| `data/reference/golden/` | 4 份摩洛哥成品 GIS(每份 8 层 shp):EJA01/EJA02-MRJ02/HCA02/HCA03 | **相似 GIS 参考**(非配对真值;官方口径摩洛哥 CAD 有"相似的GIS工程文件对应") |
| `data/reference/field_specs/` | 字段说明 + 校验规则 xlsx | layer_fields.json 依据 |
| `data/output/` | 流水线产物 | 可重新生成 |

### 输出格式

默认 `-f gpkg`(或 `-f shapefile`)按**标准 8 层分文件**输出,贴近赛方 golden 的 `Shape/` 组织:

```
data/output/<工程名>/
├── shapefile/          # 每层一组 .shp(.shp/.shx/.dbf/.prj/.cpg)
│   ├── IMB.shp
│   ├── BOITE.shp
│   └── ...(8 层)
└── gpkg/               # 多图层单文件
    └── <工程名>.gpkg    # 8 层作 8 张表
```

Shapefile + GeoPackage 双格式并存(后期团队内部再取舍)。手写 `.cpg`(UTF-8)避免中/法文字段值乱码。`-f geojson` 走单文件(无图层概念)。

> ⚠️ **当前限制**:输出的图层名取决于 `_layer_to_gis` 映射(`layer_mapping.csv`)。赛方 DWG 图层名(BOM/Slimbox/FDT)不在映射表里时(图层名失配),会 fallback 到原始 CAD 层名,产出几十个乱名 shp 而非标准 8 层。这是图层名失配根问题(见第8节),非输出逻辑 bug。待以相似成品 schema 对照补全映射规则后,输出即对齐标准 8 层。
>
> `.qml`/`.qgz` 样式文件需在 QGIS 里手动配后导出,非代码生成。

> ⚠️ **要素级真精度不可得(官方口径已厘清)**:4 份摩洛哥成品是**相似 GIS 参考非配对真值**,官方不会给配对数据。要素级 precision/recall/kappa 永久做不了——这是赛题约束非能力缺陷。转以 schema 一致性 + 分布对照 + 设计检查覆盖率间接佐证(均不依赖配对)。详见 `docs/progress/ISSUES.md` §已厘清。

---

## 6. 配置文件

| 文件 | 作用 |
|---|---|
| `default_config.yaml` | source/target_epsg(默认 null 透传)、tolerance、置信度阈值、endpoint_link_tolerance |
| `default_rules.json` | 6 路匹配规则(精确层/前缀/关键词/几何/文字/xdata) |
| `layer_mapping.csv` | 原始 CAD 图层 → 标准 8 层(IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM)+ YSDM 编码 |
| `layer_fields.json` | 8 图层 124 字段定义(必填/类型/长度,源自赛方 xlsx) |
| `value_domains/` | 13 个值域码表(TYPE_CABLE/FIBRE_TYPE 等,枚举校验) |
| `field_truncation_aliases.json` | shp 10 字符截断名 ↔ 全名(metrics schema 评估用) |

---

## 7. 测试

```bash
pytest tests/ -v          # 405 passed,15 文件,每层 golden 样例
```

测试用 `conftest.py` 的工厂 fixture(`make_point/line/polygon/text`)+ `small_dxf`(ezdxf 动态生成 DXF)**不依赖外部数据**,可复现。LLM 用 `_FakeLLM` mock 不联网。

---

## 8. 当前状态与已知问题

**已跑通**:端到端流水线,印尼 DWG(10175 要素)/ 摩洛哥 DWG(739 要素)均能输出 GIS 文件 + 健康评分。

**自动转换率**(#51 口径改动后,语义命中即自动接受):

| 数据 | 自动率 | 复核 | 健康评分 |
|---|---|---|---|
| 摩洛哥 AGA | 91.53%(486/531) | 45(43 个"0"层 + 11 零碎制图) | 0.75 |
| 印尼 Gorontalo | 58.6%(4064/6938) | 2874(Line/Core 泛名层无语义线索) | 0.93 |

> ⚠️ **健康评分不等于分类质量**：印尼 0.93 > 摩洛哥 0.75 是评分偏倚——印尼泛名层(N≫1000)沉默不报错拉高均分,摩洛哥严格检查(N=531)分数诚实。跨数据集不可直接比健康分,PPT/答辩需加粗说明。(见 ISSUES #H5)

**能力诊断**(跨数据集差异,见 ISSUES #H10):
- 摩洛哥有 xlsx 规则→自动率 91.53%,展示规则引擎上限
- 印尼无规则→自动率 58.6%,暴露对 CAD 标注密度的依赖
- 33pp 差异是数据质量差,非算法不稳定;两层机制(规则覆盖+LLM 兜底)均工作但无法弥补输入信号缺失

口径:语义命中(exact_layer/code_prefix/layer_keyword/xdata/text)且无冲突=自动;几何兜底/未命中/冲突=复核。confidence 降级为排序用(旧公式 N₂≈0 数学封顶,<0.6 全 review 致自动率曾为 0)。

**已知问题**:

| 问题 | 现状 |
|---|---|
| 图层名失配 | 已大幅改善:BOM 按长度分流(箱体符号→BOITE/入户缆→CABLE/建筑→机房)、PBO 无连字符前缀、零碎层 keyword 补全;摩洛哥标准8层命中从 0 提升 |
| CODE 提取率 | CODE 14.3% / INSTANCE_ID 22%(#53 白名单正则杀 Distribution 假码,#56 两阶段提取短码;INSERT+TEXT+XData 三源穷尽,接近 CAD 标注密度上限) |
| 印尼泛名层 | Line(2211)/Core(421)无 CODE 无 text 无语义线索,留复核(数据缺失非能力缺陷);Base Map 制图底图已 ignored |
| 真精度评估 | 要素级做不了(官方只给相似参考非配对真值,见上);转 schema/分布/设计检查间接佐证 |

详见 `docs/progress/ISSUES.md`(卡点 + 待办 + 方案)和 `docs/progress/CHANGELOG.md`(逐项变更记录)。

---

## 9. 关键设计决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 坐标系 | 透传不重投影 | 赛方成品实测全 EPSG:4326,沿用输入原坐标系,甲方自主重投影;SOURCE_CRS 元字段双层记录 |
| CODE 体系 | STANDARD_CODE + INSTANCE_CODE 双字段 | 中国 YSDM 分类码与法国 FTTH 实例编号是不同维度,并存 |
| DWG 转换 | ODA File Converter CLI | 参数顺序 input/output/version/type/recurse/audit/filter |
| 规则匹配 | 短路优先(非 R 最高) | 几何兜底放最后,避免压过精确匹配 |
| LLM | 仅低置信度触发 | 控制成本,保留规则引擎确定性 |
| 拓扑引用容差 | endpoint_link_tolerance 与 6.6 共用 | 匹配容差=重合检查容差,填的 ORIGINE 不误报 |

完整决策记录见 `docs/progress/CHANGELOG.md`(关键决策 #1-#24)。

---

## 10. 开发规范

- **数据契约**:`cad2gis/models.py` 是全项目共享数据模型,修改前确认下游兼容
- **测试**:每个 `cad2gis/*.py` 对应 `tests/test_*.py`,AAA 模式,工厂 fixture 造输入
- **错误处理**:自定义异常(`exceptions.py`),不裸抛 Exception
- **进度上报**:长耗时操作提供 progress callback
- **日志**:Python `logging`,不用 `print`(CLI 摘要除外)

> 开发中遇到问题:先看本 README 第 4 节流水线;涉及数据结构调整,在 `models.py` 讨论更新,不要各模块各自为政。

---

## 11. 产品化目录规划(services 已做,qgis_plugin 待开发)

services/ 已落地 FastAPI 薄壳;qgis_plugin/scripts/models 仍为 `.gitkeep` 占位,竞赛展示阶段填充:

| 目录 | 状态 | 用途 | 关键文件 |
|---|---|---|---|
| `services/` | ✅ #50 | 对外 HTTP API(FastAPI) | `conversion_api.py`(POST /convert + GET /files 下载,薄壳包 run()) |
| `qgis_plugin/` | 待开发 | QGIS 插件图形界面 | `plugin.py`、`ui_converter.py`、`ui_active_learning.py`、`ui_design_report.py` |
| `scripts/` | 待开发 | 命令行工具(无需 QGIS) | `batch_convert.py`、`test_rule_engine_on_samples.py` |
| `models/` | 待开发 | 模型权重(.gitignore 忽略) | LLM/嵌入模型权重 |

### services/ 运行

```bash
pip install fastapi "uvicorn[standard]" python-multipart   # 已在 requirements.txt
uvicorn services.conversion_api:app --reload --port 8000
# 或:python -m services.conversion_api
```

浏览器开 `http://127.0.0.1:8000/` 可直接上传 DXF/DWG 转换;`GET /health` 健康检查;`POST /convert` 支持文件上传或 `input_path` 本地路径;产物经 `GET /files/{job_id}/{filename}` 下载。DWG 需服务器装 ODA File Converter(设 `ODA_CONVERTER` 环境变量),DXF 无外部依赖。

**接口契约**(#50 锁定,核心代码改动基本不牵连):API 响应只吐 `ctx.summary()`+`health_report`+`stats` 聚合字段,不暴露 `gis_features` 等原始对象;后续数据模型加字段往 `summary()` 加 key 即可,HTTP 天然向后兼容。

**原则**:UI/服务层只调用 `cad2gis/*` 核心逻辑,不实现算法——保证命令行与图形界面行为一致。

---

## 12. 模块职责边界(协作分工)

| 模块 | 应做什么 | 不应做什么 |
|------|---------|-----------|
| `input_parser.py` | ezdxf 解析 DXF、提取图元、构建 CADPrimitive | 不做语义推断、不做坐标变换 |
| `preprocessor.py` | 几何清洗(闭合/合并/去重)、reproject | 不做语义推断 |
| `rule_engine.py` | 6 路匹配、filter_condition、1:n/n:1 | 不调用 LLM |
| `llm_engine.py` | LLM 调用、提示词构建、响应解析 | 不做几何操作、不写 GIS 输出 |
| `semantic_mapper.py` | 融合规则与 LLM、计算置信度 | 不修改几何数据 |
| `annotation_processor.py` | 标注分类、空间关联、写 fixed_props | 不做语义识别 |
| `topology_builder.py` | 节点/边构建、端点→设备引用 | 不做字段校验 |
| `output_writer.py` | GeoPandas 直写、双层结构、CRS 透传 | 不做语义识别 |
| `design_checker.py` | 7 类校验、健康报告 | 不修改输出数据 |
| `active_learning.py` | 低置信筛选、反馈回写规则 | 不接入 pipeline.run() 主路径(离线工具) |
| `metrics.py` | 精度指标、对齐、schema/分布评估 | 不侵入 pipeline(离线工具) |
| `pipeline.py` | 串联 1-6 层、进度上报、错误处理 | 不实现具体算法(只调用其他模块) |
| `models.py` | 定义数据模型(数据契约) | 不做数据处理逻辑 |
| `qgis_plugin/*` `services/*` | UI、API 封装 | 不实现核心算法(调用 cad2gis/*) |

---

## 13. 开发顺序与下一步

### 已完成阶段(详见 CHANGELOG #1-#62)

1. **基础**(1-16):开发标准 / 数据模型 / 配置 / 映射表 / 输入解析 / venv
2. **解耦**(17-19):开源插件归档,项目独立
3. **流水线**(20-28):6 层全实现 + CLI 端到端
4. **增强**(29-35):标准分类 / 坐标 reproject / 编码复核 / 标注关联 / 拓扑 / 主动学习
5. **测试**(36-37):pytest 套件 + merge bug 修复
6. **真实数据**(38-44):坐标透传 / CODE 双字段 / DWG 转换器 / metrics 评估 / 关键词匹配 / TEXT 预关联 / 拓扑引用字段
7. **融合与产品化**(45-50):schema 对照 / 字段校准 / 队友代码移植(审计+报告+复核+Evidence+版面+子类型) / FastAPI 薄壳
8. **口径校准**(51-55):自动接受口径(语义命中即自动,BOM 按长度分流,PBO 无连字符) / 抽检闭环(accuracy/apply/curve) / 配置校准(4 套成品字段对照)
9. **抽检与拓扑收尾**(56-62):INSTANCE_CODE 两阶段提取(22%) / 空字段三分类文档化 / 抽检 v3 扩样(130 条,AI 预标) / H1 curve 验证(86.8%→100%) / shp 几何拆分 / 拓扑线 buffer 搜索(端点引用 0→169) / CODE 关联策略

### 下一步(优先级,详见 `docs/赛题定位与指标.md` + `docs/progress/HANDOFF.md`)

| 优先级 | 项 | 说明 |
|---|---|---|
| P1 | 人工复核 46 条 IS_CORRECT=2 | 填 CSV → 跑 accuracy → 出 v3 正确率基线(等数据组) |
| P1 | 印尼抽检 50 条 | AI 预标 + 人工复核 → 出印尼独立正确率(防答辩穿帮) |
| P1 | 路径 A 几何推断 | 短线→光缆 / 大面→机房 / 小面→箱体,两国自动率同提升 |
| P2 | qgis_plugin adapter | 不依赖 QGIS 的 adapter + pytest(赛题1 对接能力) |
| P2 | services 真实 DWG 全链路 | curl 上传 AGA.dwg → 转换 → 下载验证 |

> 赛题1(QGIS 智能设计)的完整策略讨论见 `docs/赛题定位与指标.md` 第 5 节——待赛题2/3 的 P1 做完后再定。
>
> ~~向赛方索要配对 DWG+成品~~ 不再列:官方口径只给相似参考非配对真值,不会有配对数据(见 `docs/progress/ISSUES.md` §已厘清)。

完整待办见 `docs/progress/ISSUES.md`,进度总览见 `docs/progress/HANDOFF.md`。

---

## 14. 与开源参考实现的关系

```
本项目代码                            开源插件代码(参考,不调用)
─────────────────────                ─────────────────────
cad2gis/input_parser.py  ─────────► docs/references/cad_to_gis_convert/
                                    (仅作算法参考,不 import)
cad2gis/dwg_converter.py ─────────►   dwg_support.py 逻辑(已独立复写)
cad2gis/output_writer.py ─────────►   write_outputs() 逻辑(已用 GeoPandas 直写)
```

`docs/references/` 为**只读参考**,本项目不调用其代码,只作算法对比和设计参考。所有核心逻辑在 `cad2gis/*` 独立实现。详见 `docs/references/README.md`。
