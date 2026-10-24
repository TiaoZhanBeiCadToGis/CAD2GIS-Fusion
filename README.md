<p align="center"><img src="docs/assets/fiberweave.svg" width="64" alt="FiberWeave" /></p>

# FiberWeave 1.3.0

**可读，可审，可设计。** 将通信 CAD 图纸转换为带来源证据的 GIS 工程，在 QGIS 中连续完成查询、智能审查和受控辅助设计。网站、插件与 MCP 共用工程核心。

![读取图纸、审查网络、工程师与 Agent 协作设计的概念插画](docs/assets/fiberweave-story.png)

## 开始使用

| 入口 | 使用方法 |
|---|---|
| [QGIS 插件](releases/FiberWeave-QGIS.zip) | QGIS 3.44 → 插件管理器 → 从 ZIP 安装 |
| [网站发行包](releases/FiberWeave-Web.zip) | 完整解压，运行 `Start-FiberWeave.cmd`；首次联网准备 Python，无需 Node.js |
| 源码网站 | 根目录运行 `Start-FiberWeave.cmd`，默认 `http://127.0.0.1:8000/` |
| [本地 MCP](project/docs/MCP_LOCAL_GUIDE.md) | 支持 stdio 的 Agent 客户端，共享转换、审查与证据查询工具 |

DWG 需要 ODA 等受支持转换器；完整 QGIS 工程需要 QGIS。普通转换可离线运行。自然语言 Agent 需在设置中配置兼容 API 和模型，支持真实连接测试；密钥不写入项目。下载校验见 [SHA256SUMS.txt](releases/SHA256SUMS.txt)。

网站更新后再次运行启动脚本，会自动替换同目录中已空闲的旧后端；有任务执行时保留服务，结束任务后重试。

升级旧插件：先保存并关闭全部 QGIS，在源码根目录运行 `powershell -ExecutionPolicy Bypass -File project/scripts/install_qgis_plugin.ps1`。脚本完整解包后迁移为 `fiberweave`，旧插件留作备份；重开 QGIS 后启用 FiberWeave。

## 能做什么

- 转换为 SITE、BOITE、PTECH、IMB、CABLE、INFRASTRUCTURE、ZPM、ZNRO 八类业务层，保留源 HANDLE、字段依据与审计记录。
- 对话式查询工程、定位对象、追问审查问题，区分已验证、失败和资料不足。
- 回放原图、核对长度，预览边界修订与平移，在独立工作层批准、复查、撤销；提供服务关系、最短路和工程量辅助。
- 浅色界面、圆角对话、中文宋体与西文衬线排版；转换窗口随宽度换行。

**已验证样例：印尼 971 个对象、摩洛哥 125 个对象。** 同源比较中，印尼 682/682 住户服务箱引用、43/43 光缆光学端点引用有效；两图冻结样本为 123/124（99.19%）。这是开发图纸的回顾性样本，不是整图准确率或陌生图泛化保证。[对比方法、优势与限制](project/docs/COMPARISON.md)。

缺失的正式编码、容量、控制点和专业设计依据仍需补齐；模型不能代替工程批准，候选设计不等于施工成果。词表查询返回候选，转换 MCP 不开放宿主设计批准事务。

## 开发与验证

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r project/requirements-mcp.txt
.\.venv\Scripts\python.exe -m pytest project/tests -q
pnpm.cmd --dir web install --frozen-lockfile
pnpm.cmd --dir web test
pnpm.cmd --dir web test:e2e
.\.venv\Scripts\python.exe project/scripts/validate_current_deliveries.py
.\.venv\Scripts\python.exe project/scripts/build_release.py
```

推荐 Python 3.12；构建网页使用 Node.js 22.12+ 和 pnpm。运行缓存不进 Git，`releases/` 仅保留当前安装包。

[使用指南](project/docs/USER_GUIDE.md) · [版本变化与实测](project/docs/RELEASE.md) · [更新 main](project/docs/PUBLISH.md) · [文档索引](project/docs/README.md)

设计与开发 **Rongbo Zhao** — [RowanZhao07](https://github.com/RowanZhao07) · [团队仓库](https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion)
