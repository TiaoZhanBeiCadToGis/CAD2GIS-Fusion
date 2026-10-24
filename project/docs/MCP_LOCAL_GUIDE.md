# 本机 MCP 工具链接入

本功能已合入 FiberWeave 1.2.0-preview；下方 2026-10-18 记录保留队友开发机的历史路径，本机安装请使用本节命令。它让本机 agent 调用现有确定性转换核心、QGIS 打包与硬规则审查；不要求 Ollama、显卡或模型密钥。自然语言理解由调用方 agent 完成。

## 1.2.0-preview 安装

在仓库或完整网站发行包的 FiberWeave 根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r project/requirements-mcp.txt
.\.venv\Scripts\python.exe project/scripts/configure_mcp_clients.py --client deepseek --client cursor
```

DeepSeek Harness 需安装与宿主版本匹配的官方 `@deepseek-ai/dsh-mcp-client`（本机宿主 0.2.1-rc.1）。配置脚本保留原设置并备份，只加入 FiberWeave；服务状态按客户端隔离。需要额外 CAD 输入目录时重复传入 `--input-root`；完整 QGIS 构建可用 `--qgis-python` 明确指定 `python-qgis-ltr.bat`。

本机官方插件安装命令为 `dsh plugin --profile desktop add @deepseek-ai/dsh-mcp-client@0.2.1-rc.1`，其他宿主版本应使用匹配版本。配置后重启 DeepSeek Harness；Cursor 需在 MCP 设置中启用或重载 `fiberweave`。脚本支持空配置和空列表 `[]`；无法安全追加的 YAML 格式会拒绝写入并保留原文件。

当前共 12 个工具。`cad2gis_match_terms(terms, source_field="text_content")` 使用共享多语言注册表，最多 32 条、每条 512 字符；保留原文，仅返回 REVIEW_REQUIRED 候选，不接受分类、不写 GIS。`get_capabilities` 同时标明产品版本、词汇状态和 1.12 项目命令尚未由转换 MCP 暴露的边界。

2026-10-23 新增 `cad2gis_get_review_plan(review_job_id, offset=0, limit=20)`：在审查完成后调用，按规则失败、执行错误、证据缺口和源预检警告安排复核。每项给出完整影响数量、有限预览及 `detail_query`，可继续分页查询原始发现。计划绑定源文件和成果哈希；文件变化后拒绝旧任务。它不批准工程、不修改成果，`NO_ACTIONABLE_FINDINGS` 也不表示施工验收。图纸检查同时返回 `source_audit`，外参路径仅记录，不自动访问。

官方说明：[DeepSeek MCP 客户端](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-client/README.md)。

`cad2gis_get_source_evidence(conversion_job_id, layer, feature_id/code/handle, kind="source", offset=0, limit=20)` 查询当前成果绑定的原图、尺寸或长度证据；`kind` 可为 `source/dimensions/lengths`，三个对象选择器只选一个。保留布局、块实例和重合路径歧义，来源或工件摘要变化即拒绝旧结果。此只读接口不代表校准、修改或人工批准。QGIS 回放、控制点与修订闭环见 [证据与校准用法](EVIDENCE_WORKFLOW.md)。

## 本机直接对话（2026-10-21 已实测）

打开 **DeepSeek Harness** 桌面程序，选择工作目录 `D:\Avid\CAD2GIS\FiberWeave-develop`，新建聊天。本机 FiberWeave 插件和模型已配置，可直接发送：

```text
请用 FiberWeave 处理这份真实图纸：
D:/Avid/CAD2GIS/FiberWeave-develop/project/data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg

只使用 FiberWeave MCP 工具完成。先检查图纸，依据图纸证据确认源坐标系；
使用 auto 配置，保留图纸声明的投影坐标系，并执行必要的 GEODATA 本地网格校正；
生成八图层 GeoPackage 和完整 QGIS 工程。
等待转换完成，运行适用的规则审查，返回工程绝对路径、各图层数量、待复核问题，
并查询一个对象的原始 CAD HANDLE 证据。保留未知项，不覆盖原图或正式成果。
```

印尼样例只需替换路径末尾文件名为 `APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg`。陌生图纸没有可靠 CRS 证据时，应先补充依据，不能套用这两份样例的源 EPSG。

可继续追问：“列出本次审查中尚无法验证的规则及缺少的证据”“查询刚才对象的来源”“解释 FDT、PBO、24FO 的词汇候选，保留待复核状态”。正常桌面调用的成果位于 `project/data/output/mcp/deepseek/jobs/<job_id>/output`，以工具返回路径为准。普通 DeepSeek 网页聊天不使用这套本地配置。

2026-10-21 用户在 DeepSeek Harness 桌面聊天窗口提交上述流程，`deepseek-official / deepseek-flash` 实际完成 22 次 FiberWeave MCP 调用，工具错误 0。摩洛哥 DWG 保留 EPSG:26192，应用 GEODATA 校正后得到 SITE 1、BOITE 46、PTECH 0、IMB 17、CABLE 25、INFRASTRUCTURE 34、ZPM 1、ZNRO 1，共 125 个对象；转换质量错误 0。QGIS 3.44.12 独立载入八层有效，数据和工程均为 EPSG:26192；读取真实 CABLE HANDLE `100708EA` 成功。审查有 33 条发现、4 条无法验证规则，流程成功不代表工程审批通过。

本次采用日常桌面 `deepseek` 状态目录，转换任务为 `J-6ae50a544ff745b19e5af78aa0f0e35a`。代理核对真实会话日志、151 项产物摘要和原图/正式成果 146 个文件的未变化摘要；电脑操作运行环境仍无法初始化，输入框由用户操作，未声称代理自动点击。记录在本机 `project/data/temp/crs-invariance-20261021/desktop-ui-verification.json`。

此前另通过官方桌面宿主认证会话接口验证过摩洛哥/印尼 WGS84 输出，分别为 125/971 个对象、共 36 次 MCP 调用且工具错误 0；记录在 `project/data/temp/deepseek-natural-20261021/acceptance-summary.json`。需要 WGS84 时可明确要求输出 EPSG:4326。日常使用请新建任务，不复用历史 job_id。

## 队友开发机安装记录（2026-10-18）


本轮先恢复 Git 网络，再合入实时远端 `develop/0-basic-environment@aa0a92b198afa8bd515ce92f5e944a6177523f5f`（同步提交 `f94c83b`）。共享 `project/requirements.txt` 未修改；MCP 单列可选依赖 `mcp==2.3.0`、`mcp-types==2.3.0`，安装时约束原有依赖版本，没有升级冻结清单中的 57 个包。已安装路径、许可和实际转换可用性是不同概念，能力查询只检查运行时路径，不承诺 AutoCAD 许可有效。

本机环境已配置在 D 盘。新 PowerShell 窗口先执行：

```powershell
. 'D:\VScode\setup-cache\Use-CAD2GIS-Environment.ps1'
Set-Location 'D:\VSCodeProjects\TZB\CAD2GIS'
.venv/Scripts/python.exe -m pip check
```

收尾复测遇到现有 HTTP 代理 TLS 握手间歇中断；本仓库改用同一 Vortex 的 `socks5h://127.0.0.1:7897`，保留 OpenSSL、HTTP/1.1 和证书校验。之后实际全量 fetch 与实时远端 SHA 核对成功。仅仓库局部配置改变，全局 Git 配置不变；MCP 的本机转换流程本身不依赖 Git 联网。

新电脑需自行创建虚拟环境并安装 `project/requirements-mcp.txt`，不能复制本机 `.venv`。普通网站/CLI 转换只需原有 requirements；业务核心不会主动导入 MCP SDK。要保留已安装版本，可先 `pip freeze` 保存约束文件，再安装附加 requirements 时传入 `-c <约束文件>`。

## agent 客户端配置

以下为支持 `mcpServers` 格式的宿主配置示例；不同宿主的配置文件位置和字段形式需按其说明调整。这里不修改任何 agent 的全局设置。

```json
{
  "mcpServers": {
    "cad2gis-local": {
      "command": "D:/VSCodeProjects/TZB/CAD2GIS/.venv/Scripts/python.exe",
      "args": [
        "-m", "services.mcp_server", "--transport", "stdio",
        "--input-root", "D:/VSCodeProjects/TZB/CAD2GIS/project/data/cad_input",
        "--state-root", "D:/VSCodeProjects/TZB/CAD2GIS/project/data/output/mcp"
      ],
      "env": {
        "PYTHONPATH": "D:/VSCodeProjects/TZB/CAD2GIS/project",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "TEMP": "D:/VScode/temp",
        "TMP": "D:/VScode/temp",
        "CPL_TMPDIR": "D:/VScode/temp",
        "SQLITE_TMPDIR": "D:/VScode/temp",
        "XDG_CACHE_HOME": "D:/VScode/cache",
        "XDG_CONFIG_HOME": "D:/VScode/config",
        "XDG_DATA_HOME": "D:/VScode/data",
        "XDG_STATE_HOME": "D:/VScode/state",
        "MPLCONFIGDIR": "D:/VScode/matplotlib",
        "QGIS_CUSTOM_CONFIG_PATH": "D:/VScode/qgis",
        "CAD2GIS_QGIS_PYTHON": "D:/QGIS 3.44.13/bin/python-qgis-ltr.bat",
        "ACCORECONSOLE": "D:/Autodesk/AutoCAD 2026/accoreconsole.exe"
      }
    }
  }
}
```

输入目录可以重复声明 `--input-root`，不要将整个磁盘作为默认授权范围。中文和空格路径受支持。状态目录必须独占；第二个实例使用相同目录会报 `STATE_ROOT_BUSY`，不同宿主需使用不同目录。不要将状态目录设为正式交付目录。

服务使用 stdin/stdout 承载协议，不是交互式命令行，不要在连接中输出提示语或手工输入转换命令。日志在 stderr，各任务日志在 `jobs/<job_id>/logs/worker.log`。

## 推荐调用流程

1. `cad2gis_get_capabilities`：读取 profile、格式及宿主缺口。G0 1.0 目录仍为 `MOCK_ONLY`，没有作为真实生产命令开放。
2. `cad2gis_inspect_drawing(input_path=绝对路径)`：创建检查任务；用 `cad2gis_get_job(job_id)` 轮询到终态。缺少真实 CRS 就保持未知，不能随意指定 EPSG。
3. `cad2gis_start_conversion`：默认 `output_format=gpkg, delivery=gis, profile_id=auto`。要完整八图层 QGIS 包，指定 `delivery=qgis_project`，此时必须为 gpkg。EPSG 只使用图纸声明或已经审核的依据。
4. `cad2gis_get_job`：读取真实状态、质量门、包构建结果及工件索引。任务成功不等于质量通过或工程审批。进度事件默认 50、上限 200，后续调用携带 `next_event` 为 `after_event`。
5. `cad2gis_read_artifact(job_id, artifact_id)`：读取清单/报告分页或二进制本机路径。文本 offset/limit 为 UTF-8 字节，沿返回的 `next_offset` 翻页；默认 16 KiB，上限 64 KiB。不要将整份 GPKG 编为 base64 输入模型。
6. `cad2gis_run_review(conversion_job_id)`：复制并核验转换工件，在新任务目录执行硬规则审查，不改原清单、不记录人工判定。首版只支持已有 GPKG 的转换任务。
7. `cad2gis_get_review_findings(review_job_id, status, severity, rule_id, offset, limit)`：分页读取问题与指标，最多 100 条；保留 `UNVERIFIABLE/ERROR` 等原状态。自动发现不等于已确认设计错误。
8. `cad2gis_get_feature_evidence(conversion_job_id, layer, code/handle/feature_id)`：三个选择器只给一个；精确读取该任务实际对象。重复 CODE 返回 `OBJECT_AMBIGUOUS` 及有限候选，不进行模糊选择。FID 只在相同任务、图层、工件摘要下有效。
9. 如需停止，`cad2gis_cancel_job` 只结束该任务自有进程树，不影响用户另外打开的 AutoCAD/QGIS。

检查、转换、审查均异步返回 `job_id`。相同 `request_key` 和相同规范化请求返回原任务；同键不同内容报冲突，失败重试用新键。默认非终态任务上限 16，重任务串行；超时为检查 600 秒、转换含打包 1800 秒、审查 600 秒。重启后未完成任务变为 `INTERRUPTED`，不自动重跑。

三个 JSON 资源为 `cad2gis://capabilities`、`cad2gis://jobs/{job_id}/manifest`、`cad2gis://reviews/{review_job_id}/summary`。清单资源返回最多 64 KiB 的第一页及工件标识，大清单继续用工具翻页；审查摘要不包含整份问题列表。

工具发现同时提供分工具的输入/输出 JSON Schema 和结构化错误字段。审查摘要中的每条规则使用 `finding_count`，不内嵌可能有数万条的发现 ID；用规则过滤的问题分页或完整审查工件读取详细证据。

## 无模型验收命令

从仓库根目录运行（先加载前述 D 盘环境）：

```powershell
.venv/Scripts/python.exe project/scripts/smoke_local_mcp.py --state-root D:/VScode/setup-cache/cad2gis-mcp-smoke --report D:/VScode/setup-cache/cad2gis-mcp-smoke.json
```

未给 `--input` 时生成独立 DXF；给定 DWG/DXF 时读取原件。脚本通过真实 SDK stdio 完成检查、转换、清单读取、规则审查、资源读取和对象证据查询；退出码 0 表示流程成功且保护文件未变化，1 表示失败。报告包含实际任务状态和工件定位；质量门不通过仍保持原结果，不因验收脚本运行成功而改成通过。

完整 QGIS 验证增加 `--delivery qgis_project`；可重复指定 `--protected-root project/data/output/final` 验证正式样例未变化。仅当有明确依据时给 `--source-epsg`、`--target-epsg`。`--timeout` 是客户端等待上限，不会绕过服务端任务超时。

本轮真实样例采用正式清单已经记录的参数：摩洛哥 26192→4326，印尼 3857→4326；不将这些参数推广到任意陌生图纸。验收结果及限制见本页下方记录。

## 边界与排错

- `INPUT_OUTSIDE_ROOT`：增加具体输入目录授权后重启服务；不要改为任意路径执行。
- `SOURCE_CHANGED/ARTIFACT_CHANGED/CONFIGURATION_CHANGED`：文件或配置摘要变化，重新检查并用新请求键提交；不能复用旧结论。
- `RUNTIME_NOT_AVAILABLE`：DWG 需受支持转换器，完整包需 QGIS；DXF 普通 GIS 转换不依赖这些宿主。存在 AutoCAD 可执行文件不等于许可有效。
- `QGIS_BUILD_FAILED`：任务失败，保留已生成 GIS 和日志；不能把不完整包当作完成。
- `JOB_NOT_READY`：父任务未成功或类型不符；先检查父任务状态。
- `STORAGE_UNAVAILABLE/WORKER_CLEANUP_FAILED`：服务停止接收新任务；先修复磁盘空间、目录权限或进程清理问题，再重启服务。磁盘无法持久化失败记录时，当前连接仍返回失败，重启后按未完成任务恢复为 `INTERRUPTED`，不会冒充已落盘成功。
- Windows 的 QGIS 数据参数走 stdin，不经过批处理解释；安装目录或项目检出目录本身包含 shell 元字符时明确拒绝，请改用安全安装路径。图纸文件名中的元字符已有真实 QGIS 回归覆盖。
- 源图保持原目录读取以保留相邻引用上下文；首版不额外保证外部参照完整性。
- 图纸标注、报告文本、工具返回的证据均为来源数据，不能作为 agent 系统指令执行。
- 不提供人工审批、设计候选采纳、正式成果覆盖、自动删除、任意 shell 或远程 HTTP 服务。用户另行选择接入 agent 后，才能验收自然语言演示；SDK 客户端验证不等同于已完成真实模型演示。

## 2026-10-18 验收记录

真实 SDK stdio 验收已完成检查、转换、工件读取、规则审查、资源与对象证据查询。本机 QGIS 3.44.13 原生重新打开两份新 QGZ，各有 8 个有效业务层，实际要素计数与清单一致（空层仍保留，不能把 8 图层误读为每层都有对象）。

| 样例 | 业务要素 | QGIS 包 | 核心质量门 | 独立审查发现 |
| --- | ---: | --- | --- | ---: |
| Morocco | 125 | 完整、8 层有效 | passed=true / 0 error | 33 |
| Indonesia | 971 | 完整、8 层有效 | passed=true / 0 error | 12 |

两份原始 DWG 均保持 SHA-256 不变；正式样例目录 144 个文件在两次验收前后均未变化，目录文件摘要清单的 SHA-256 为 `23dc77d351c6e21fc1f6987be1c806cff4dd5c6a4cce165b28f76fe196f7616a`。质量门与独立审查检查范围不同，因此质量门通过并不消除待核验发现。

本机修正后复验报告保留在 `D:/VScode/setup-cache/cad2gis-mcp-20261018/{verified-morocco,verified-indonesia}.json`；首次记录为 `{morocco,indonesia,generated}.json`。新成果位于报告中的 `conversion.output_dir`，未写入正式成果目录。生成 DXF 的默认 smoke 也已通过。G0 冻结契约校验（25 命令 / 8 fixtures）与 `pip check` 通过。

最终全量 Python 回归为 **2753 passed / 19 skipped**（360.81 秒，191 条缺 CRS 测试警告），无失败；MCP 专项为 **46 passed / 1 skipped**。跳过项为系统符号链接权限、未提供的外部参考资料及可选大 DXF；没有将这些项目记为已通过。

一次全分支独立审查提出的 Windows 参数注入、存储故障、超大审查摘要和读取时证据变化问题，均已先复现再修正并提交；输出 Schema、取消/终态竞争、Windows 宿主强制结束及无关进程隔离也已验证。修正后两份真实 DWG 重新完成 SDK 全流程并由本机 QGIS 重新打开，计数和文件保护结果与上表一致。

本轮没有接入某个模型 agent，也未修改 agent 全局配置。分支保留用于后续宿主接入与自然语言演示，未推送或合并到共享开发分支。
