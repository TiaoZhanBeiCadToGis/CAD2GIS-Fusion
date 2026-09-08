# 架构与边界

网页、QGIS 插件和后台 worker 均调用 `cad2gis.application.convert`，再进入 `pipeline.run`。宿主只处理输入、任务、展示与下载，不另写转换规则。插件包携带同一份核心，以内容指纹检查版本一致性。

流水线读取 CAD、分离图纸区域、映射源语义、重建拓扑、填充带来源的字段，并生成八业务层及审计。审核过的图纸配置只按精确源文件 SHA256 自动匹配；新图默认保守。QGIS 使用共享样式和工程构建器。

Ollama 与兼容 OpenAI Chat Completions 的 API 为可选辅助推理。确定性证据核验控制接受，未通过的提议进入复核；模型失败不删除规则成果。API 密钥只在运行时传递，不写入命令行、成果、Git 或发行 ZIP。

复核界面将业务几何、原始 HANDLE、属性证据、模型提议与人工判定分开。选中对象高亮定位，地理底图依赖声明 CRS；源 CAD 坐标不得凭外观猜测。人工标注绑定冻结样本哈希。

`cad2gis/design` 与 `qgis_plugin/cad2gis_design` 提供冻结输入、约束检查、候选审核、撤销及版本化输出。它是设计技术预览，不代表自动候选生成、工程签署已完成。

测试在 `project/tests`，原始输入与参考数据在 `project/data`。转换目录、日志、缓存和模型权重不属于源码。当前安装包位于 `releases/FiberWeave-QGIS.zip`。
