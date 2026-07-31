> ⚠️ 已归档（2026-07-31）：融合分析历史记录，截至 #47
> 当前权威文档见 docs/README.md（文档地图）、docs/赛题定位与指标.md、docs/progress/HANDOFF.md。
> 本文件保留作历史参考，内容可能与当前实现不符，不要作为开发依据。

# 两路线融合分析(CAD2GIS vs CAD2GIS-Fusion)

> ⚠️ **历史文档,截至 #47(2026-07-22)。** `alt_impl/` 已删除,命令示例不可运行。保留供设计决策追溯。
>
> 2026-07-22。基于队友 `alt_impl/`(CAD2GIS-Fusion)与我们 `cad2gis/` 的代码通读对比。四维差异 + 各自优劣 + 融合策略。
> 对比依据:3 个 Explore agent 通读两边代码(架构/算法/IO 三份报告)。

## 0. 一句话总览

| | 我们 `cad2gis/` | 队友 `alt_impl/project/src/cad2gis/` |
|---|---|---|
| 风格 | 扁平 19 文件,FTTH 深植 models | 分层,领域解耦(domain/ftth 隔离) |
| 强项 | **已跑通真实数据**(DWG/印尼摩洛哥)、DWG 自动接入、metrics 评估、6路规则+YSDM编码、拓扑引用、输出格式全 | **架构干净**(领域解耦/profile驱动)、CAD输入审计、HTML/JSON报告、Evidence证据链、曲线面图元全、LLM签名分组缓存 |
| 卡点 | 图层名失配(95%兜底)、CODE 9.9%→14.3%(#53 白名单)、无配对数据 | 同卡点 + DWG未接通、无YSDM编码、无真实数据验证 |

**核心判断**:两边思路同(规则优先+LLM兜底+8层目标+合成DXF闭环),卡点同(无配对数据),但**实现路线不同**——我们偏"工程已跑通+语义深挖",队友偏"架构干净+审计可追溯"。互补性强,合并有价值。

## 1. 四维差异总表

### 架构

| 维度 | 我们 | 队友 | 谁更好 |
|---|---|---|---|
| 包结构 | 扁平 19 文件根目录 | 分层 ingest/normalize/domain/ftth/llm/output/services | 队友(可换域) |
| 领域耦合 | FTTH 编码/ExtCode/thing-stuff 长在 models.py | 领域隔离 domain/ftth/,contracts 领域无关 | 队友 |
| schema 来源 | ExtCode 枚举写死 + 2 CSV | profile yaml(schema/aliases/rules)数据驱动 | 队友 |
| 调度 | Pipeline 类 + 9 个 _stage 方法 + PipelineContext | 单 run 方法内联 6 阶段 + Stage 枚举 | 平 |
| HTTP API | 无(仅 CLI) | FastAPI(/health /convert) | 队友 |
| 拓扑 | ✅ 有(#44 link_endpoints_to_devices 端点→设备CODE) | ✅ 有(FTTHTopologyBuilder.enrich) | 平(同一能力) |

### 数据模型

| 字段语义 | 我们 CADPrimitive | 队友 CADPrimitive | 
|---|---|---|
| 几何 | `geometry: Any`(Shapely) | `geometry: dict`(GeoJSON,天然可序列化) |
| 唯一标识 | `handle: str` | `source: SourceRef`(含 handle+file_sha256) |
| 文字 | `text_content`(标注在 GISFeature 层关联) | `text` + `text_refs`(primitive 阶段就带) |
| 方向角 | `orientation`+cos2/sin2(ML特征) | 无 |
| XData | `xdata: dict` 独立字段 | 无(进 raw_properties,README标未实现) |
| 实例编号 | `instance_code` | 无(运行时正则提取) |

| 字段语义 | 我们 GISFeature | 队友 GISFeature |
|---|---|---|
| 要素 ID | `handle`(透传源) | `feature_id`(stable_id 哈希生成) |
| 目标类型 | `standard_code`+`ext_code`(YSDM 7位) | `target_layer`(层名,无编码) |
| 证据链 | 无(证据在 SemanticResult 字符串) | `evidence: list[Evidence]`(带到要素级) |
| 溯源 | `source_file: str`(单源) | `source_refs: list`(多源 n:m) |
| 源 CRS | `source_crs`(逐要素声明) | 无(settings/report 级) |
| JSON 兜底 | 3 个(cad_xdata/block_attrs/text_labels) | 无 |

### 算法

| 维度 | 我们 | 队友 |
|---|---|---|
| 规则路数 | 6 路(exact_layer/code_prefix/layer_keyword/xdata/geometry/text) | 5 路(layer_exact/layer_alias/block_alias/text_or_name/ignored过滤) |
| 独有路 | XData、code_prefix、geometry 分类 | 版面过滤、子类型 taxonomy、属性提取 |
| LLM 触发 | conf<0.6 即触发(中置信增强) | 仅 UNRESOLVED 触发(纯兜底) |
| LLM 约束 | json_object 松 | json_schema 强约束(枚举锁死8层) |
| LLM 调用 | 每图元一次,无缓存 | 签名分组+磁盘缓存(每类调一次) |
| LLM 接受 | 可自动接受(conf>阈值) | 恒 review_required=True(永远复核) |
| 置信度 | 连续公式 N₁∧N₂∧R(可定位短板) | 离散枚举 HIGH/MEDIUM/LOW/UNRESOLVED+Evidence(可审计) |
| 8层编码 | YSDM 7位码 + n:1/1:n 映射类型 | 无编码,有 schema required_fields + rules.yaml 校验DSL |

### IO

| 维度 | 我们 | 队友 |
|---|---|---|
| 图元覆盖 | LINE/POLYLINE/LWPOLYLINE/CIRCLE/ARC/POINT/INSERT/TEXT/MTEXT/HATCH部分 | +ELLIPSE/SPLINE/3DFACE/SOLID/TRACE;无HATCH无XData |
| 语义深挖 | XData/ORIENTATION/INSTANCE_CODE/HATCH/闭合保守 | 无(图元更全但语义浅) |
| DWG 接入 | ✅ ODA 已接通(印尼摩洛哥跑通) | ❌ 故意只 DXF(需手动转) |
| 输出格式 | GeoJSON/GPKG/Shapefile + 8层分文件 + 双格式 + 双层结构 | 仅 GPKG + JSON报告 + HTML报告 |
| 质量校验 | 7类 + 值域码表 + 别名兜底 + 健康评分 + 双向孤立性 + 数据逻辑 | 引用/空间/端点三报告(单向,无数据逻辑无评分) + rules.yaml 校验DSL |
| CAD 输入审计 | 无 | ✅ 全图元类型计数 + 未支持清单 |
| review_queue | 无(仅 review_required 标志) | ✅ 独立队列写 JSON |
| HTML 报告 | 无 | ✅ 含统计表/CAD清单/findings |

## 2. 各自优劣清单

### 我们强项(队友没有或更弱)
1. **DWG 自动接入**(ODA CLI,印尼/摩洛哥真实跑通)— 队友故意只 DXF
2. **metrics 评估模块**(precision/recall/F1/kappa + 对齐)— 队友无独立评估
3. **6 路规则 + XData/code_prefix/几何分类** — 队友无 XData/code_prefix/几何分类路
4. **YSDM 7位编码 + n:1/1:n 映射类型** — 队友无编码概念
5. **输出格式全**(3格式+8层分文件+双格式+双层结构+JSON兜底)— 队友仅 GPKG
6. **质量校验更系统**(7类+值域码表+别名兜底+健康评分+双向孤立性+数据逻辑)— 队友单向无评分
7. **拓扑节点/边构建**(NetworkNode/Edge)— 队友只回填引用不建节点
8. **坐标透传+SOURCE_CRS 元字段** — 队友无逐要素 CRS
9. **真实数据已验证**(印尼10175/摩洛哥739 端到端)— 队友仅合成DXF

### 队友强项(我们没有或更弱)
1. **领域与契约解耦**(domain/ftth 隔离,contracts 领域无关,换域不动 core)— 我们 FTTH 长在 models
2. **Profile 驱动 schema**(yaml 数据驱动,改层表不改代码)— 我们 ExtCode 写死
3. **Evidence 证据链**(每决策一条 Evidence 带到要素级,可回溯"为什么判成这类")— 我们证据散在字符串
4. **内容寻址溯源**(SourceRef.file_sha256 + 多源 n:m)— 我们单源字符串
5. **CAD 输入审计**(全图元计数+未支持清单)— 我们只数总数
6. **HTML/JSON 审计报告**(可交付)— 我们仅 stdout
7. **review_queue**(独立复核队列)— 我们仅标志
8. **曲线/面图元全**(ELLIPSE/SPLINE/3DFACE/SOLID/TRACE)— 我们缺 3DFACE/SOLID/TRACE
9. **LLM 签名分组+磁盘缓存+json_schema 强约束**(省钱省调用)— 我们逐样本无缓存
10. **子类型 taxonomy + 版面过滤**(SITE→OLT/PM,BOITE→FDT/FAT,CABLE→FEEDER/DIST;过滤图框图例)— 我们无
11. **rules.yaml 校验 DSL**(外键/包含/唯一声明式)— 我们校验硬编码
12. **HTTP API**(FastAPI)— 我们无

## 3. 融合策略

### 推荐方案:并存对照 → 择优移植(我们为主干)

**为什么我们为主干**:已跑通真实数据(DWG/印尼摩洛哥)、DWG接入/metrics/拓扑/格式全/质量校验系统都在我们这边,推倒重做代价大。队友架构虽干净但没跑过真实数据,以其为主干要重做这些已验证能力。

**分三阶段**:

#### 阶段1:并存对照评估(不合并,先数据说话)
- 两套跑**同一份摩洛哥 DWG**(我们转的 DXF 喂队友,绕过队友 DWG 缺失)
- 对照维度:schema 字段一致性 + STANDARD_CODE 分布 + 审计能力(HTML/JSON/CAD图元审计)——**非精度对照**(官方只给相似参考非配对真值,永久无配对数据)
- 输出:哪边分类召回高、哪边审计更全,数据驱动决定取舍
- 成本:低(不动代码,只跑数据)

#### 阶段2:择优移植队友亮点(我们为主干,逐个吸收)
按价值/成本排序的移植清单:

| 优先级 | 移植项 | 价值 | 成本 | 怎么移植 |
|---|---|---|---|---|
| 高 | CAD 输入审计(图元计数+未支持清单) | 暴露真实数据问题 | 低 | input_parser 加 entity_counts/unsupported 清单 |
| 高 | HTML/JSON 审计报告 | 竞赛展示可交付 | 中 | design_checker 输出加 HTML writer |
| 高 | review_queue 独立队列 | 人工复核闭环 | 低 | GISFeature 加 review_queue 字段 |
| 高 | Evidence 证据链 | 可追溯可解释 | 中 | SemanticResult 加 evidence list |
| 中 | 曲线/面图元(3DFACE/SOLID/TRACE) | 图元覆盖全 | 低 | input_parser 路由加 3 路 |
| 中 | LLM 签名分组+缓存 | 省钱省调用 | 中 | llm_engine 改按签名分组+落盘缓存 |
| 中 | 版面过滤(图框/图例) | 减少噪音 | 低 | rule_engine 加 ignored_name_patterns |
| 中 | 子类型 taxonomy | 更细分类 | 中 | default_rules.json 加 subtype 提取 |
| 低 | rules.yaml 校验 DSL | 声明式校验 | 高 | design_checker 重构为 DSL 驱动 |
| 低 | Profile 驱动 schema | 数据驱动 | 高 | models ExtCode 外移 yaml(动数据契约) |
| 低 | 领域解耦(domain/ftth) | 可换域 | 高 | 重构包结构(动所有 import) |
| 低 | HTTP API | 服务化 | 中 | services/ 新增 FastAPI |

#### 阶段3:架构层面收敛(可选,长期)
- 数据契约统一(见下难点)
- 若决定长期维护,考虑队友的领域解耦+profile驱动作为重构方向

### 不推荐:直接合并代码
数据模型不兼容(下节),合并要先统一契约,成本高且两边都跑通真实数据前不值。

## 4. 融合最大难点:数据模型不兼容

两边数据类字段差异大,移植任何模块都要过这关:

| 不兼容点 | 我们 | 队友 | 影响 |
|---|---|---|---|
| 几何表示 | Shapely `Any` | GeoJSON `dict` | 所有几何处理要转换层 |
| 要素 ID | `handle` 透传源 | `feature_id` 哈希生成 | 溯源逻辑不同 |
| 目标类型 | `standard_code` YSDM | `target_layer` 层名 | 编码体系不同 |
| 证据 | SemanticResult 字符串 | `evidence: list` 带要素级 | 审计链位置不同 |
| 溯源 | `source_file` 单源 | `source_refs` 多源 | n:m 聚合不同 |
| CRS | `source_crs` 逐要素 | settings 级 | 坐标声明粒度不同 |

**应对**:移植时**不强行统一契约**,而是按项适配——比如移植 Evidence,在我们 SemanticResult 加 `evidence: list` 字段(不改现有字段),GISFeature 输出时带上。移植一个加一个,渐进式,不破坏现有契约。

## 5. 不在本次范围

- 队友 DWG 接入(队友故意只 DXF,不强行改;我们转的 DXF 喂队友即可对照)
- 队友 QGIS 插件壳层(两边都是壳层,产品化阶段统一做)
- 真精度对照评估:**官方口径只给相似 GIS 参考非配对真值,不会有配对数据**(见 `docs/progress/ISSUES.md` §已厘清)。要素级 precision/recall 永久不可得,这是赛题约束非能力缺陷。两套都无法验精度——对照只能停留在 schema/分布/审计能力维度

## 6. 下一步建议

1. **先做阶段1并存对照**:用我们转的摩洛哥 DXF 喂队友 pipeline,两套输出放一起比 schema/分布(配对数据来之前能做的)
2. 队友代码**保持原样**在 alt_impl/,不动(对照基准)
3. 阶段2移植按上表优先级,从低成本高价值项起(CAD审计/review_queue/HTML报告)
4. 每个移植项独立 CHANGELOG 条目 + 测试

---

## 附:复现对照

```bash
# 我们这边(已知)
python -m cad2gis -i data/cad_input/AGA-Al\ Baraka\ TR2-含坐标系.dwg -o data/output/AGA -f gpkg

# 队友那边(待:把我们转的 DXF 喂队友)
# 需先确认队友入口(alt_impl/project/src/cad2gis/cli.py)和依赖
```
