# FiberWeave 1.2.0-preview

证据驱动的通信 CAD → GIS 与工程辅助平台。网站、QGIS 插件和本地 MCP 使用同一转换核心；新增功能仍为预览版，工程输出保留审阅状态。

## 使用入口

| 入口 | 使用方法 |
|---|---|
| [网站发行包](releases/FiberWeave-Web.zip) | 完整解压后运行 `Start-FiberWeave.cmd`；首次联网准备 Python，无需 Node.js |
| [QGIS 插件](releases/FiberWeave-QGIS.zip) | QGIS 3.44 → 插件管理器 → 从 ZIP 安装 |
| 源码网站 | 根目录 `Start-FiberWeave.cmd`，默认 `http://127.0.0.1:8000/` |
| [本地 MCP](project/docs/MCP_LOCAL_GUIDE.md) | DeepSeek Harness、Cursor 等 stdio 客户端；独立安装可选依赖 |

DWG 需要 ODA 或受支持转换器，完整 QGIS 工程需要 QGIS。普通转换和 MCP 工具本身不需要模型密钥；自然语言由调用方 Agent 处理。发行包校验见 [SHA256SUMS.txt](releases/SHA256SUMS.txt)。

## 本版能力

- DWG/DXF 转换为 SITE、BOITE、PTECH、IMB、CABLE、INFRASTRUCTURE、ZPM、ZNRO 八类图层，保留字段和原始 HANDLE 证据。
- QGIS 地图选择、对象检查、工作副本编辑、拓扑追踪、工程量、质量检查与审阅出图。
- 真实命令协议 1.12 与可信宿主注册；精确预览、人工批准、事务回执和显式恢复。
- MCP 检查、转换、任务取消、规则审查与精确证据查询；中英法词汇查询返回待复核候选。
- 已有有限多方案设计与 ECHO 研究核心；结果不等于完整施工设计或全局最优。

三分支来源、新旧差异、取舍和实际验收见 [本版整合说明](project/docs/INTEGRATION_20261020.md)。词表尚未自动改写转换分类，转换 MCP 尚未开放 1.12 设计事务。未知 CRS、容量、资产编号与工程依据保持未知，模型不能代替人工批准。

## 开发与验证

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r project/requirements-mcp.txt
.\.venv\Scripts\python.exe -m pytest project/tests -q
pnpm.cmd --dir web install --frozen-lockfile
pnpm.cmd --dir web lint
pnpm.cmd --dir web test
pnpm.cmd --dir web build
.\.venv\Scripts\python.exe project/scripts/validate_current_deliveries.py
.\.venv\Scripts\python.exe project/scripts/build_release.py --skip-web-build
```

推荐 Python 3.12；网站构建使用 Node.js 22.12+ 和 pnpm。不要复制其他机器的虚拟环境。网站发行包的日常使用无需前端工具链。

[使用指南](project/docs/USER_GUIDE.md) · [Profile 规则](project/docs/PROFILE_RULES.md) · [团队命令接入](project/docs/g1/TEAM_INTEGRATION_20261019.md) · [产品路线](project/docs/architecture/FiberWeave统一产品与研发路线_20260929.md)
