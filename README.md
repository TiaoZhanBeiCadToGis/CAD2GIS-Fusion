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

Windows 也可直接运行一键启动器；它会自动定位可用的项目虚拟环境、启动生产预览并打开默认浏览器：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\web\open-fiberweave.ps1
```

可为该命令创建桌面快捷方式。启动失败时会弹窗并将诊断写入 `project/data/temp/web-runtime/launcher-error.log`。

完整本机环境可用一个幂等脚本准备。`-CheckOnly` 只返回计划，不下载、不启动进程；`-All` 准备 Python/Web 依赖、本机 Ollama 与标准模型 `qwen3:4b`，并尝试安装 QGIS LTR。ODA File Converter 没有可靠的静默包源，缺少时会保持 `NEEDS_USER_ACTION` 并给出官方下载地址，不能因为打开了安装页就视为已安装。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\project\scripts\setup-local-runtime.ps1 -CheckOnly
powershell -NoProfile -ExecutionPolicy Bypass -File .\project\scripts\setup-local-runtime.ps1 -All
powershell -NoProfile -ExecutionPolicy Bypass -File .\project\scripts\check-local-runtime.ps1 -Probe
powershell -NoProfile -ExecutionPolicy Bypass -File .\web\open-fiberweave.ps1 -RequireAI
```

QGIS/ODA 即使已发现可执行文件，也要分别通过宿主加载和真实 DWG 转换后才算可交付；检测结果会显示 `HOST_SMOKE_REQUIRED` 或 `DWG_SMOKE_REQUIRED`。网页首页的“本机能力状态”可随时重新检测，并给出未就绪项的精确修复命令。

完全体 AI 设计接口就绪后，可用同一个 API 驱动脚本复跑“上传 → 转换 → 智能审查 → AI 方案 → 审批 → 新版本 → 复审”。脚本只接受接口返回的缺口、方案与候选 ID，要求模型具有真实推理标记，并验证源图哈希未变化；证据目录应放在已忽略的临时目录中。

```powershell
.\project\.venv\Scripts\python.exe .\project\scripts\smoke_full_workflow.py `
  --base-url http://127.0.0.1:8000 `
  --source "<待验收的 DXF>" `
  --output .\project\data\temp\web-runtime\full-workflow-smoke `
  --require-model qwen3:4b
```

验证顺序：**START → 上传 DXF/DWG → 开始转换 → 查看成果 → Spatial review**。选择复核对象应定位、高亮并显示 HANDLE。具有可靠 CRS 时可加载地理底图；无 CRS 时显示 CAD 本地坐标。

转换完成后，成果页会出现独立的 **AI 智能设计**工作台。CAD→GIS 基线仍在八层成品和转换清单处结束；只有用户主动开始工程缺口分析，系统才会冻结当前成品的哈希证据并进入后置流程。工作台按“缺口分析 → 逐项定性 → AI 备选方案 → 证据内调整 → 预览/审核 → 新版本”推进，支持拒绝、待补资料、修改、撤销和部分采纳。每次 AI 运行显示模型及 digest、规范页码、事实引用、约束反馈和 `actual_model_inference`；没有真实模型响应时绝不显示为 AI 成果。模型最多给出 3 个备选并接受 2 轮硬约束修正，坐标、正式 CODE、容量和 CRS 仍只能来自冻结证据或确定性执行器。

方案 B 的权限边界是：模型负责在证据包内提出意图和解释，规则/图算法负责生成几何并执行硬约束，用户负责采纳、部分采纳或拒绝。模型不能自动批准候选、创建正式版本或发布成果。新版本写入独立目录，既不覆盖转换成品，也不把候选直接视为正式工程设计。蓝色的 `SoftInsight` 是本地模型对确定性审查 finding 的说明层，使用独立台账，不改写规则结论；PushPK 只接受受限 ZIP 并在隔离目录只读检查，拒绝路径穿越、链接、加密条目和压缩炸弹。Ground Truth 只有在人工冻结标签与当前输入哈希绑定后才显示 accuracy，否则始终为 `null`。

对已有的、已完成转换任务，可用 CLI 只运行“确定性审查 + 缺口清单 + 真实本地 AI 规划”。`--gap-id` 必须由当前缺口清单显式选择，可重复传入；摘要必须写到任务目录之外。命令不会批准、建版或发布：

```powershell
.\.venv\Scripts\python.exe project\scripts\run_full_ai_design.py `
  --job "project\data\temp\web-runtime\jobs\<job-id>" `
  --gap-id "<GAP-ID>" `
  --model qwen3:4b `
  --summary "project\data\temp\ai-run-summary.json"
```

无独显电脑可完整使用转换、审查、人工决策、版本管理和 QGIS 功能，但 `qwen3:4b` 结构化推理可能需要数分钟。演示机应在演示前运行 `setup-local-runtime.ps1 -All`、`check-local-runtime.ps1 -Probe`，并用上面的 CLI 或网页完成一次真实模型预热；不得用 fixture、请求次数或已安装状态替代 `actual_model_inference=true`。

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

**定位：赛题二的 CAD 图形、属性与拓扑迁移。** ≥90% 是赛题要求，当前不以自动接受比例、结构健康度或模型调用次数宣称已经达标；需要独立人工标注和明确统计口径。

LLM 默认关闭，是未解决语义的辅助工具。它读取源属性、上游明确关联的文本及同图层/几何的图例，提供带原文引用的标准分类建议。只有专用源类型与几何通过独立核验时才能自动接受；陌生术语建议需人工审核。已完成的派生业务对象不再触发批量复核，仅处理显式复核候选，避免无效调用。

成果的 `audit/mapping_suggestions.json` 按证据分组保存待审建议、原文和 HANDLE；在 Spatial review 的“模型建议定位”中查阅。建议不会自动安装成映射规则，也不修改 CODE、坐标或拓扑。当前尚未实现自动跨图学习、人工节时测量或有真值的模型净纠错评估。

网页与插件分别展示请求/成功数、待审建议组、自动接受数及跳过的已完成派生对象。准确率增益和人工节时在没有对照标注时保持“尚未验证”。

- **无需模型也能转换**。Ollama 未安装或未启动时，即使勾选也会提示并回退规则。安装步骤在网页/插件内，按 PowerShell 或 Linux 分开提供。
- **API 模型**：填写服务 Base URL、自己的 API Key，选择模型 ID，再点“真实调用测试”。仅将待核验对象的语义证据发送给选定服务；密钥不包含在本仓库或安装包中。
- **端口 8000 被占用**：关闭旧的 FiberWeave API 再启动；启动失败查看 `project/data/temp/web-runtime/api-error.log`。
- **找不到 Python / node / pnpm**：安装后重开终端并检查版本。不要把 QGIS GUI 可执行文件选作 Worker Python。
- **输出文件被占用**：关闭占用旧 Shapefile 的工程，或选择新的输出目录。
- **API 请求失败**：检查地址、权限、网络与余额；规则结果仍保留。模型建议不等于人工确认。
- **本地 AI 很慢**：先确认任务只选择必要 gap；系统把每个高连接度对象的邻接关系限定为最多 4 条、规范检索限定为 3 段，完整证据仍保存在审计 bundle。纯 CPU 的 `qwen3:4b` 可能需要数分钟，演示建议使用有独显的设备，但不能因此绕过硬约束或冒充真实推理。

## 5. 开发与验收

2026-09-09 印尼模型路口修正：连续折返光缆按模型顶点顺序连接相邻设备，普通杆位/道路分叉不再制造新的 FDT 接点。P056、P104 的返回链路保留源 CAD 平行间距，均不绕回 FDT，每个 FDT 直接连接 3 条正式光缆。插件发布版本为 **0.7.2**，网页使用同一共享核心。源证据、修复边界、最新交付和上传 `develop/0-basic-environment` 的步骤见[审图与发布记录](project/docs/gis/indonesia/06_模型路口与连续光缆修复_20260909.md)。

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

仓库包含 `project/data/output/final/Indonesia` 和 `final/Morocco` 的最新正式交付（Shape/QML/QGZ、GeoPackage、预览和审计报告），随代码提交；历史运行目录与缓存仍被忽略。`design_inputs` 是已冻结的设计输入，清理运行产物时保留。大型中间 DXF 不入库，缺少它时对应可选回归明确跳过；Windows 未授予符号链接权限时，相应权限测试也会跳过。

重新打包插件：将虚拟环境 Python 放入 PATH 后执行 `powershell -NoProfile -ExecutionPolicy Bypass -File project/scripts/build_qgis_plugin.ps1`。产物位于 `project/dist/qgis-plugin/`；发布时替换 `releases/FiberWeave-QGIS.zip` 并更新 SHA256。标准样例、规则、人工冻结输入与最新 `final` 交付保留；`final` 以外的临时运行结果、缓存、密钥和模型权重不提交。

可复现的规则/模型对照（先安装并启动对应 Ollama 模型；输出目录必须为空）：

```powershell
.\.venv\Scripts\python.exe project/scripts/compare_llm_runs.py --input "project/data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg" --output project/data/temp/llm-comparison --provider ollama --model qwen3:1.7b
```

Linux/macOS 将 Python 路径替换为 `.venv/bin/python`。API 对照使用 `--provider api --model 服务提供的模型ID`，并在该终端配置 `OPENAI_BASE_URL`、`OPENAI_API_KEY`；不把密钥放进命令参数或文件。`comparison.json` 记录两个完整运行的耗时、模型状态及逐层新增/删除/字段/几何差异。**结果变化不等于纠错，模型回退不等于模型调用成功**。正式评估应冻结规则、模型、图纸和人工真值，分别统计类型、属性、拓扑、漏检/误增，并重复计时；一次运行的时间差不能外推性能增益。

提交前执行 `git diff --cached --check` 和 `python project/scripts/check_release.py`；后者检查暂存文件、冲突、密钥、历史产物、插件核心一致性和 ZIP 校验和。发布步骤与安装方法以本 README 为准。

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
