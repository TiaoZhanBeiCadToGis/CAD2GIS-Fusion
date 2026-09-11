# 架构与边界

网页、QGIS 插件和后台 worker 均调用 `cad2gis.application.convert`，再进入 `pipeline.run`。宿主只处理输入、任务、展示与下载，不另写转换规则。插件包携带同一份核心，以内容指纹检查版本一致性。

流水线读取 CAD、分离图纸区域、映射源语义、重建拓扑、填充带来源的字段，并生成八业务层及审计。审核过的图纸配置只按精确源文件 SHA256 自动匹配；新图默认保守。QGIS 使用共享样式和工程构建器。

Ollama 与兼容 OpenAI Chat Completions 的 API 为可选辅助推理。确定性证据核验控制接受，未通过的提议进入复核；模型失败不删除规则成果。API 密钥只在运行时传递，不写入命令行、成果、Git 或发行 ZIP。

模型只处理未解决源语义和显式复核候选，跳过已完成的派生业务对象。输入包含上游明确关联的原始文本与本图匹配图例，提议必须引用输入原文。`audit/mapping_suggestions.json` 提供带源文件哈希、证据与 HANDLE 的待审映射建议；模型定位对象不混入固定随机抽检样本。建议不自动安装规则，跨图学习与净纠错率尚未验证。对照运行及指标定义统一见[主 README](../../README.md)。

复核界面将业务几何、原始 HANDLE、属性证据、模型提议与人工判定分开。选中对象高亮定位，地理底图依赖声明 CRS；源 CAD 坐标不得凭外观猜测。人工标注绑定冻结样本哈希。

`cad2gis/design` 是转换后的独立应用层。它先以 GPKG 哈希、转换运行 ID、规则/profile 版本和空间状态冻结只读事实，再识别存疑线缆、未连接住户及证据缺口。确定性生成器只针对用户选定且满足硬约束的缺口构造散户并网或局部优化候选；审核记录采用修订号防并发覆盖，接受、修改、拒绝、待补资料和撤销均留痕。版本构建器只把已批准且依赖闭合的候选写入新的不可变目录，不覆盖转换成品或历史版本。

网页成果页通过 `/jobs/{job_id}/design` 下的六个任务内接口提供五级工作流；路径解析、任务级跨进程锁、过期输入检查和 400/404/409 错误契约位于服务边界。`qgis_plugin/cad2gis_design` 可加载候选包用于桌面复核。该能力仍是辅助设计技术预览：自动检测结果不等于工程错误，候选版本不等于 GIS/通信设计人员签署的正式成果。

`cad2gis/review` 是位于转换和辅助设计之间的独立确定性审查层。只读 adapter 将已冻结的八图层成品或不可变设计版本转换为 `ReviewDataset`，17 条规则逐条隔离执行；任何单规则异常只产生该规则的 `ERROR`，不会中止其他规则。正式规则状态固定为 `PASS`、`FAIL`、`NOT_APPLICABLE`、`UNVERIFIABLE`、`ERROR`，严重度与状态分离。人工判定以 `CONFIRMED`、`FALSE_POSITIVE`、`RESOLVED`、`NEEDS_INFORMATION` 追加到独立台账，绝不把规则原结论改写为人工结论。

每个审查批次由输入哈希、规则版本、profile 和目标类型确定稳定 ID，并原子发布到以下任务内目录：

```text
review/runs/<review_run_id>/
├── review.json
├── review.gpkg
├── review.html
├── review_metrics.json
├── decisions.json
└── run_manifest.json
```

GeoPackage 固定包含 `review_point`、`review_line`、`review_polygon`、`review_table` 四类审查层。`review.json`、HTML 和 GeoPackage 均由同一个 `ReviewRun` 生成；`run_manifest.json` 绑定不可变结果哈希，`decisions.json` 明确标记为版本内追加台账。指标只报告规则执行覆盖率、问题可定位率和人工判定进度；没有冻结人工 Ground Truth 时 `accuracy` 固定为 `null`。

服务层提供 `POST /jobs/{job_id}/review/analyze`、`GET /jobs/{job_id}/review` 和 `POST /jobs/{job_id}/review/findings/{finding_id}/decision`。任务目录、审查目录和设计版本均拒绝路径穿越、符号链接或目录联接；并发写入使用任务级锁和修订号。成果页“智能审查”位于“八层网络分布”和“智能辅助设计”之间，规则审查和“设计候选审批”使用不同术语、接口和台账。

2026-09-11 对规则版本 `REVIEW-MVP-1.0.0` 的固定样本回归结果如下。Indonesia 的 4147 个必填值证据缺口聚合为 10 条 CMP-005 finding，而不是在首页逐项刷屏；其余 2 条 finding 是 TOP-002 自动规则识别的待人工核验节点。Morocco 的 683 个必填值证据缺口聚合为 33 条 CMP-005 finding。两份样本的规则执行覆盖率和 finding 可定位率均为 100%，但这些指标不代表人工准确率；Indonesia 既有“36 条存疑线缆、682 个未连接住户”仍是辅助设计缺口检测口径，不能改称 718 个已确认工程错误。

| 固定样本 | PASS | FAIL | NOT_APPLICABLE | UNVERIFIABLE | ERROR | Finding | CMP-005 聚合 | 源 GPKG |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Indonesia | 10 | 1 | 2 | 4 | 0 | 12 | 4147 个缺口 → 10 条 | SHA-256 前后一致 |
| Morocco | 11 | 0 | 2 | 4 | 0 | 33 | 683 个缺口 → 33 条 | SHA-256 前后一致 |

`scripts/analyze_design_delivery.py` 是无界面的交付门禁入口。它只接受已完成任务目录，可选图纸级 profile，并以机器可读 JSON 输出分析摘要。2026-09-10 对提交 `c6d5577` 所含 Indonesia Gorontalo 971 要素正式成品的当前规则实测得到 36 条存疑线缆和 682 个未连接住户；源 GPKG 分析前后 SHA-256 均为 `BEFAF29403403A594ED1B8BF14478FE5D856BD9ADDE64D08868D534E438B8F09`。这些数字是自动检测基线，不是人工准确率。

测试在 `project/tests`，原始输入与参考数据在 `project/data`。转换目录、日志、缓存和模型权重不属于源码。当前安装包位于 `releases/FiberWeave-QGIS.zip`。
