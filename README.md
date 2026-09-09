# FiberWeave · CAD2GIS-Fusion

通信 CAD → GIS 转换、语义证据复核与 QGIS 交付。网页和插件调用同一套 `project/cad2gis` 核心，输出 SITE、BOITE、PTECH、IMB、CABLE、INFRASTRUCTURE、ZPM、ZNRO 八个业务层。

[Team GitHub](https://github.com/TiaoZhanBeiCadToGis) · [Website design — Zrb-huster](https://github.com/Zrb-huster)

## 1. 获取项目

在 GitHub 切换到 **develop/0-basic-environment**，选择 **Code → Download ZIP** 并解压；或执行：

```bash
git clone --branch develop/0-basic-environment https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion.git
cd CAD2GIS-Fusion
```

下文命令均在仓库根目录（能看到本 README、`project`、`web`）执行。首次安装需要网络；无需安装 Codex。

## 2. 在自己的 QGIS 安装插件

1. 从 [QGIS 官网](https://qgis.org/download/)安装 **QGIS 3.44 LTR、64 位**。本包针对 QGIS 3.x / Qt5，当前不支持 QGIS 4.x。
2. 打开 QGIS → **插件 → 管理并安装插件 → 从 ZIP 安装**。
3. 选择仓库内 [releases/FiberWeave-QGIS.zip](releases/FiberWeave-QGIS.zip)，点击“安装插件”。**不必解压此 ZIP**。
4. 在“已安装”列表勾选 **FiberWeave · CAD to FTTH**。更新旧版本后重启 QGIS。
5. 从 **FiberWeave CAD2GIS → 通信 CAD → GIS** 打开工作台。插件已包含共享核心和 ezdxf；默认使用 QGIS 自带 Python，无需填写开发者电脑路径。
6. 先点工作台的**离线演示**按钮，选一个新的输出文件夹，保持 LLM 关闭，点击开始转换。成功后加载八层成果与 QGIS 工程；样例为合成 DXF。
7. 换成自己的 DWG/DXF。未知 CRS 留空，图纸证据 Profile 默认“自动”；只有确认匹配时才指定审核配置。

**DWG 需要额外的转换器。** 安装 [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)，先打开一次确认可运行。默认安装目录可自动发现；自定义安装时，在系统环境变量中设置 `ODA_CONVERTER` 为其可执行文件路径，然后重启 QGIS。已有 AutoCAD 的电脑也可使用 `ACCORECONSOLE`。DXF 和离线演示不需要 DWG 转换器。

## 3. 在自己的电脑启动网站（Windows PowerShell）

先安装 [Python 3.12](https://www.python.org/downloads/)（勾选 Add Python to PATH）和 [Node.js LTS](https://nodejs.org/en/download)（建议 24.x，最低 22.12），安装后重新打开 PowerShell。

在仓库根目录依次执行，每条成功后再执行下一条：

```powershell
python --version
node --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r project\requirements.txt
npm.cmd install --global pnpm@10
powershell -NoProfile -ExecutionPolicy Bypass -File .\web\start-web.ps1 -Production
```

看到启动成功后，打开 **http://127.0.0.1:8000/**。脚本使用 `.venv`，安装前端依赖、构建页面并启动 Python API；无需另开终端运行后端。插件与网站可分别使用，网页处理 DWG 同样需要转换器。

以后启动（已安装依赖）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\web\start-web.ps1 -Production -SkipInstall
```

验证顺序：**START → 上传 DXF/DWG → 开始转换 → 查看成果 → Spatial review**。选择复核对象应定位、高亮并显示 HANDLE。具有可靠 CRS 时可加载地理底图；无 CRS 时显示 CAD 本地坐标。

转换完成后，成果页会出现独立的**辅助设计**工作台。CAD→GIS 基线仍在八层成品和转换清单处结束；只有用户主动开始工程缺口分析，系统才会冻结当前成品的哈希证据并进入后置流程。工作台按“缺口分析 → 逐项定性 → 方案生成 → 预览/审核 → 新版本”推进，支持拒绝、待补资料、修改、撤销和部分采纳。新版本写入独立目录，既不覆盖转换成品，也不把候选直接视为正式工程设计。

<details>
<summary>Linux / macOS 网站启动命令</summary>

安装 Python 3.12、Node.js 22.12+ 及 pnpm 10，进入仓库根目录：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r project/requirements.txt
pnpm --dir web install --frozen-lockfile
pnpm --dir web build
PYTHONPATH=project .venv/bin/python -m services.conversion_api
```

保持终端打开，访问 http://127.0.0.1:8000/ 。完整 QGIS 工程还需要系统安装 QGIS 3.x Python，DWG 需对应平台转换器。完整 GUI 验收环境为 Windows + QGIS 3.44。
</details>

## 4. 可选模型与常见问题

- **无需模型也能转换**。Ollama 未安装或未启动时，即使勾选也会提示并回退规则。安装步骤在网页/插件内，按 PowerShell 或 Linux 分开提供。
- **API 模型**：填写服务 Base URL、自己的 API Key，选择模型 ID，再点“真实调用测试”。仅将待核验对象的语义证据发送给选定服务；密钥不包含在本仓库或安装包中。
- **端口 8000 被占用**：关闭旧的 FiberWeave API 再启动；启动失败查看 `project/data/temp/web-runtime/api-error.log`。
- **找不到 Python / node / pnpm**：安装后重开终端并检查版本。不要把 QGIS GUI 可执行文件选作 Worker Python。
- **输出文件被占用**：关闭占用旧 Shapefile 的工程，或选择新的输出目录。
- **API 请求失败**：检查地址、权限、网络与余额；规则结果仍保留。模型建议不等于人工确认。

## 5. 开发与验收

```powershell
$env:PYTHONPATH = "$PWD\project"
.\.venv\Scripts\python.exe -m pytest project\tests -q
pnpm.cmd --dir web lint
pnpm.cmd --dir web build
```

可对一个已完成的网页转换任务执行只读分析门禁：

```powershell
.\.venv\Scripts\python.exe project\scripts\analyze_design_delivery.py `
  project\data\temp\web-runtime\jobs\<job-id> `
  --analyze `
  --json-out design-analysis.json
```

命令在标准输出和可选文件中返回机器可读摘要；`--json-out` 必须位于转换任务目录之外，避免与源成果或既有设计版本发生路径碰撞。任务不存在、输入证据过期、profile 不匹配或参数非法时以非零状态和稳定错误码终止。分析会在任务目录下创建派生设计工作区，但源 GPKG、QGZ、转换清单及既有设计版本保持不变。

全新下载不包含历史转换产物：依赖两国正式 QML/QGZ 和大型中间 DXF 的回归会明确跳过；生成对应成果后再执行这些检查。Windows 未授予符号链接权限时，相应权限测试也会跳过。

重新打包插件：将虚拟环境 Python 放入 PATH 后执行 `powershell -NoProfile -ExecutionPolicy Bypass -File project/scripts/build_qgis_plugin.ps1`。产物位于 `project/dist/qgis-plugin/`；发布时替换 `releases/FiberWeave-QGIS.zip` 并更新 SHA256。标准样例、规则、人工冻结输入保留；运行结果、缓存、密钥和模型权重不提交。

```text
project/cad2gis/       共享转换与证据核心
project/config/        语义规则、字段契约与审核配置
project/qgis_plugin/   QGIS 转换与候选审查宿主
project/services/      HTTP API 与后台 worker
project/tests/         自动化回归
project/scripts/       构建、检查与复跑工具
project/data/          输入样例、参考资料与冻结设计输入
project/docs/          架构、标准与原始审核依据
web/                   React 网站源码
releases/              当前可直接安装的插件 ZIP
skills/                团队共享方法论
```

[架构说明](project/docs/ARCHITECTURE.md) · [文档索引](project/docs/README.md) · [语义规则](skills/cad2gis-semantic-enrichment/SKILL.md)

自动接受率、结构健康度与人工准确率分别统计；不虚构标识、容量、CRS 或业务边界。候选网络设计仍为技术预览，不能视作正式设计签署。
