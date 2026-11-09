# 多源研究通行网络与原生QGIS集成

本目录保存本次集成的实际Python源码、定向测试和构建脚本。两个现有项目的固定资产由各自清单输入，视觉模型与权重在本机独立环境运行；不写入其它会话的工作树。

流程为 `multisource_worker → prepare_project_job → 双源影像/缓存 → prepare_surfaces → research_ground_review → fresh Plan/EJA求解 → export_multisource`。研究准入契约和任务后端位于 `project/cad2gis/design/multisource_surface_contract.py`、`multisource_routing_job.py`。原生面板在构建时复制进插件工作台。

`build_multisource_package.py` 基于本机1.5.0.1插件运行快照构建1.5.1，通用Plan支持代码保存在同目录的 `plan_support`。基线engine快照尚未作为Git分支合并；完整可运行副本包含在交付插件ZIP内。该脚本不会提交或推送代码。研究清单为Plan、EJA02预设；其它项目需要有地理参考的影像和完整固定资产清单，不能据空白图直接承诺施工设计。

项目清单绑定全部数据文件SHA。影像缓存与真实新推理分开记录；SOLVE绑定项目及清单，并复制/校验当前分析影像。取消只终止当前任务拥有的进程树。未知地面不放行，缺失属性不假填。原生工程重开后绑定QGZ、矢量及影像、Shapefile附属文件和求解证明的哈希。

Plan v4的具名地面、研究范围修订和55条源共边登记可通过单请求从新raw重放；共边缺少实际公地接触时只保留诊断，不自动延长为许可通道。行政ZNRO/ZPM用于服务归属，线路经过已准入研究范围；不据此改变行政分区。

测试应分离仓库后端与打包engine导入环境，避免同名 `cad2gis` 包的模块缓存混用。本次109项后端/地表/视觉测试、44项运行时/指标测试及真实QGIS菜单、参考成果、加载、资产改动拒绝、项目切换和取消验证通过。求解日志中真实失败与重试保留。

结果和六个原生工程位于 `outputs/multisource-routing-20261106/交付`；本地包和安装备份收据位于 `outputs/fiberweave-multisource-1.5.1-20261106`。所有方案为待核研究候选，Plan新结果成本和长度均高于人工基准，不能继续沿用旧版降本结论。
