<p align="center"><img src="docs/assets/fiberweave.svg" width="64" alt="FiberWeave" /></p>

# FiberWeave

**QGIS 插件 1.6.0 · 网站发行包 1.6.0**

QGIS新版增加统一的FTTH工程绘制入口，包含现有多源通行设计运行代码。支持设备放置、承载和光缆绘制、关系配置、联动编辑、校验保存及撤销重做。安装包、功能范围和验证边界见 [1.6.0发布说明](docs/releases/FiberWeave-1.6.0.md)。大型样例影像与模型权重不包含在插件代码包中，已有项目数据保持独立。

**可读，可审，可设计。** 面向通信基础设施的 CAD-to-GIS 工程工作台：把历史图纸中的设备、光缆、服务范围与来源证据组织成可查询、可复核、可继续设计的 GIS 工程。

![FiberWeave：图纸、网络与协作设计](docs/assets/fiberweave-story.png)

## 一条连续的工程流程

**接入原图 → 八层语义恢复 → 证据追溯 → 配准预览 → 版本采用 → QGIS 交付 → 接入辅助设计。**

- **读懂通信图纸**：联合图层、块属性、引线、说明框与线路关系，恢复设备编号、容量、余缆、住户名称及分区信息。
- **每个结果有出处**：源文件 SHA256、HANDLE、字段依据、阶段记录与 SVG 符号目录贯穿交付，原图和业务对象可双向定位。
- **配准形成闭环**：保存控制点与独立检查点，查看残差和几何预览，比较版本、采用成果、恢复父版，并下载当前选定的完整工程。
- **在 QGIS 中继续工作**：统一转换、地图审查、拓扑查询与住户接入候选；支持优先复用、最短有效路径及工程约束。
- **多入口共享核心**：网站、QGIS 插件与本地 MCP 使用同一套转换和证据接口，Agent 可围绕真实工程对象查询与辅助操作。

八类业务层：`SITE` · `BOITE` · `PTECH` · `IMB` · `CABLE` · `INFRASTRUCTURE` · `ZPM` · `ZNRO`。

## 开始使用

| 入口 | 操作 |
|---|---|
| [QGIS 插件](releases/FiberWeave-QGIS.zip) | QGIS 3.44 → 插件管理器 → 从 ZIP 安装；打开转换成果后选择「FiberWeave 原图配准与交付版本」 |
| [网站发行包](releases/FiberWeave-Web.zip) | 完整解压，双击 `Start-FiberWeave.cmd`；首次联网准备 Python，无需 Node.js |
| 源码运行 | 在项目根目录双击 `Start-FiberWeave.cmd`，默认访问 `http://127.0.0.1:8000/` |
| [本地 MCP](project/docs/MCP_LOCAL_GUIDE.md) | 连接支持 stdio 的 Agent 客户端，使用共享转换、审查与证据工具 |

DWG 使用 ODA 等受支持转换器，完整地图工程使用 QGIS。普通转换可离线运行；自然语言 Agent 在设置中连接兼容 API。安装包摘要见 [SHA256SUMS.txt](releases/SHA256SUMS.txt)。

使用卫星影像自动分割建筑、道路时，另需配置独立本地视觉环境。模型下载链接、SHA256、Windows安装命令和插件填写步骤见 [本地视觉模型配置](project/docs/LOCAL_VISION_SETUP.md)。FTTH交互绘制和使用已复核GIS地面求解不需要安装视觉模型。

## 精选五图工程样例

`project/data/cad_input` 收录 **摩洛哥 1 张、印尼 4 张**：AGA、Hutabohu、Kletek、Lamteh 主图与 SF 图。保留原始 DWG、来源清单和内容摘要，覆盖建筑接入、Homepass/FAT、杆路与主干光缆等不同表达。

这是可复现的开发回归样例集，评价记录见[版本验证](project/docs/RELEASE.md)。源服务范围与推导汇聚区分别保留依据；软件版本采用与专业工程批准独立记录。

## 开发与验证

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r project/requirements-mcp.txt
.\.venv\Scripts\python.exe -m pytest project/tests -q
pnpm.cmd --dir web install --frozen-lockfile
pnpm.cmd --dir web test
pnpm.cmd --dir web test:e2e
.\.venv\Scripts\python.exe project/scripts/run_corpus.py --phase my-five-drawing-run
.\.venv\Scripts\python.exe project/scripts/build_release.py
```

推荐 Python 3.12；构建网页使用 Node.js 22.12+ 和 pnpm。运行缓存、历史实验和本机依赖不进入发行源码；`releases/` 只保留当前安装包。

[完整操作流程](project/docs/WORKFLOW.md) · [使用指南](project/docs/USER_GUIDE.md) · [发布说明](project/docs/RELEASE.md) · [GitHub 提交步骤](project/docs/PUBLISH.md) · [文档索引](project/docs/README.md)

设计与开发 **Rongbo Zhao** — [RowanZhao07](https://github.com/RowanZhao07) · [团队仓库](https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion)
