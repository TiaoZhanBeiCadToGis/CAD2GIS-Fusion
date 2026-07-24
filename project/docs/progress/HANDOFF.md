# 会话恢复速览(HANDOFF)

> 新对话开场用。详情看 project_status.md / CHANGELOG.md(#1-#51),口径细节看 memory/。
> 最近更新:2026-07-23

## 一句话

电信 CAD(DWG/DXF)→ GIS 转换,FTTH 光纤到户,挑战杯竞赛。6 层流水线 + 规则/LLM 双引擎,端到端跑通,261 tests 全绿。

## 当前进度

| 指标 | 值 |
|---|---|
| 里程碑 | #1-#52 全完成 |
| 测试 | 305 passed(15 文件) |
| 摩洛哥 AGA | 自动率 0→89.8%(477/531),健康 0→0.75 |
| 印尼 Gorontalo | 自动率 0→58.6%(4064/6938),健康 0.93 |
| services | FastAPI 薄壳 #50,锁接口契约 |
| qgis_plugin | 未开发(待做) |

## 已解决的核心难点

**1. 自动转换率 0%(#51,刚做完)**
- 根因:不是规则没补全,是置信度公式 `Confidence=(N₁×0.5+N₂×0.3)×R` 数学封顶。N₂ 四来源(xdata/text/block_attrs/neighbors)对真实 CAD 线要素恒空 → N₂≈0 → 最高 exact_layer(R0.95)才 0.475 < 0.6 → 全 review。补规则在旧公式下白干。
- 方案:改口径,语义命中(exact_layer/code_prefix/layer_keyword/xdata/text)且无冲突 = 自动接受;几何兜底/未命中/冲突 = review。confidence 降级排序用。
- 关键陷阱:`active_learning.select_active_samples` 筛选条件必须只信 `review_required`,不能 `or conf<threshold`,否则自动率仍 0。
- BOM 288 条按长度分流:85 短线(1.13m 箱体符号)→BOITE、144 长线(124m 带 PBO CODE 入户缆)→CABLE、118 Polygon→机房。
- 字段检查评分封顶 0.2(否则 BOM 分类正确后 6875 字段空 ERROR 刷穿健康评分到 0)。

**2. 图层名失配**:BOM/Slimbox/FDT 等不在映射表 → 几何兜底乱名。已补 keyword + PBO 无连字符前缀 + 版面过滤,大幅改善。

**3. 真精度评估**:官方只给相似 GIS 参考非配对真值,要素级 precision/recall 永久做不了。转 schema 一致性 + 分布对照 + 设计检查间接佐证(均不依赖配对)。这是赛题约束非能力缺陷。

## 仍存在的难点

| 难点 | 性质 | 能否解 |
|---|---|---|
| 印尼 Line(2211)/Core(421)泛名层 | 无 CODE 无 text 无语义,纯几何 | 规则无解,需 LLM 推断或人工标注;留 review(数据缺失非能力缺陷) |
| CODE 提取率 14.3% | 大部分 CODE 在 TEXT 标注不在 INSERT 块属性 | #53 白名单正则(9.9%→14.3%,杀18个 Distribution 假码,真 PBO/PB0 76个全保留);关联策略改进2(按前缀选目标类型)待定 |
| 摩洛哥 AGA 43 个"0"层 | CAD 默认层无图层名 | 留 review(CAD "0" 层不 ignored,保留数据) |
| 要素级真精度 | 官方无配对数据 | 不可得,转间接佐证 |

## 最近进展(2026-07-23)

- **抽检闭环工具链全通(#52,刚做完)**:`cad2gis/inspection.py`(正确率计算+规则回写+重跑复算)+`scripts/close_inspection_loop.py`(accuracy/apply/curve/heuristic-label 四子命令)+`tests/test_inspection.py`(44 测试)。补上 sample_for_inspection(生成CSV)与 active_learning(回写引擎)中间的胶水。AGA 端到端验证:sample 739要素抽58条→heuristic-label 代理标签(35对/23错)→baseline 60.3%→curve 重跑出 before→after。
- **关键诚实发现**:启发式标签器能判对错(evidence 驱动)但**不给正确类型**(CORRECT_TYPE 留空),所以启发式下 curve delta=0——规则回写必须靠人工填 CORRECT_TYPE。模拟规则组人工修正(CH IAM/CH INWI 人井→技术点)后:curve **before 72.4%→after 75.9%(+2,+3.5pp)**,补 2 条 layer 规则重跑命中 exact_layer 从错翻对。14 条无语义线索(0层线/版面点)skipped 呼应泛名层无解。
- 抽检闭环工具已就位:`scripts/sample_for_inspection.py` 跑一次 pipeline→分两批(自动接受 review_required=False / 复核 =True)按 feature_type 分层抽样→导待标注 CSV(handle/类型/编码/置信度/原始图层/文字/CODE/证据链 + 留空 IS_CORRECT/CORRECT_*/NOTE)。摩洛哥 AGA 实跑验证:739 要素,auto 685/review 54。
- 三组分工落地:数据组(填 CSV 算抽检正确率)→ 规则组(IS_CORRECT=0 行调 `active_learning` 闭环 select→feedback→update 回写)→ 校验组(xlsx 校验规则补 `design_checker` 出规则符合率)。详见 `docs/_draft/项目全景导览.md` §9。**规则组闭环现已可一条命令跑**:`close_inspection_loop.py curve --input <cad> --csv <filled.csv>`(临时 config 副本重跑,不污染真 config)。
- 关键口径:`feature_type` 是中文细类型名(光缆/机房/箱体...)+ IGNORED_LAYOUT/未分类点线,非 8 标准层名;抽检排除 IGNORED_LAYOUT(版面噪音不污染正确率分母)。
- ODA 环境变量已设注册表(用户级 `D:\Tools\ODAFileConverter\ODAFileConverter.exe`),但当前会话继承不到——**重启 Claude Code 会话**后 `--input *.dwg` 直接可用;临时可 `ODA_CONVERTER=... python ...` 注入。
- output_writer 遗留:按"层"写 shp 时线/面几何混入同一文件报错(non-polygon to POLYGON),不影响抽检(读 ctx),批量入库/演示产物前要查。待修。
- 新增导览文档:`docs/_draft/项目全景导览.md`(12 节,含阅读顺序/概念词典/三别踩口径/组会问答)。

## 下一步(按优先级)

1. **抽检闭环数据组填真标签(当前正事)**:工具链已通(#52),现在缺**人工填的真实 CORRECT_TYPE**。数据组用 `sample_for_inspection.py` 抽 150 条人工标注(尤其 review 批的几何兜底行)→ `close_inspection_loop.py accuracy` 出真基线 → `curve` 跑提升曲线。启发式标签只能验证链路闭合,真正确率数字必须人工填。
2. **qgis_plugin**(竞赛展示硬通货):QGIS 插件 GUI。本机未装 QGIS/PyQt5。拆"现在可测的 adapter+骨架+测试"+"等环境的 PyQt 胶水"。UI 只调 `cad2gis/*` 核心逻辑,不实现算法。
3. **印尼泛名层**(可选,冲数字):非规则可解。报告诚实区分摩洛哥(89.8% 有 CODE)vs 印尼(58.6% 泛名层无解)。
4. **output_writer shp 几何混合 bug**(待查):批量/演示前修。

## 关键约束(别踩)

- `.env` 含真实 PPIO API key,`.gitignore` 已忽略,push 前确认没提交。
- `data/cad_input/` + `data/reference/` 含真实摩洛哥运营商(UNIFIBER)数据,公开仓库前确认脱敏。
- `alt_impl/` 是队友代码,只读对比基线,别改。
- 融合方式 = 直接改我们 `cad2gis/*` 代码,不 import 队友。
- 用户排版偏好:紧凑输出,短表格少加粗,反感折行错位。

## 去哪看详情

- **卡点/难点/待办/解法集中清单:`docs/progress/ISSUES.md`(2026-07-24,答辩排期看这个)**
- 全量进度 + 卡点:`docs/progress/project_status.md`
- 逐项变更:`docs/progress/CHANGELOG.md`(#1-#52)
- 自动率口径细节:本文件 §"已解决的核心难点 1"(旧 `memory/auto-rate-policy.md` 未落盘)
- 印尼泛名层:本文件 §"仍存在的难点"(旧 `memory/indo-anonymous-layers.md` 未落盘)
- 无配对数据口径:`docs/progress/project_status.md` §4.1(旧 `memory/no-paired-data-official.md` 未落盘)
- 跑通命令:README §3
