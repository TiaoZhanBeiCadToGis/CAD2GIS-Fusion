# FiberWeave 1.0.0 · CAD2GIS-Fusion

通信 CAD 到 GIS 的图形、属性与拓扑迁移工具。

导入 DWG/DXF，生成 SITE、BOITE、PTECH、IMB、CABLE、INFRASTRUCTURE、ZPM、ZNRO 八类业务图层，以及可打开的 QGIS 工程、GeoPackage、Shapefile、预览和证据报告。网站与 QGIS 插件共用转换核心。

## 下载与使用

| 使用方式 | 入口 | 环境 |
|---|---|---|
| 网站发行包 | [FiberWeave-Web.zip](releases/FiberWeave-Web.zip)，完整解压后双击 `Start-FiberWeave.cmd` | Windows 10/11 x64；首次自动安装运行环境需联网。发行包含已构建网页，无需 Node.js |
| QGIS 插件 | [FiberWeave-QGIS.zip](releases/FiberWeave-QGIS.zip) | QGIS 3.44 LTR；在插件管理器中从 ZIP 安装 |
| 最终样例 | [Morocco](project/data/output/final/Morocco)、[Indonesia](project/data/output/final/Indonesia) | QGIS 打开各目录 `Shape` 内的 `.qgz` |
| 源码运行 | 根目录 `Start-FiberWeave.cmd` | Windows x64；完整仓库可自动安装运行环境并从内附网站 ZIP 恢复网页 |

校验文件：[SHA256SUMS.txt](releases/SHA256SUMS.txt)。必须解压整个网站发行包，不能只复制启动器。网站在本机运行，浏览器地址为 `http://127.0.0.1:8000/`。首次启动会按需下载并校验官方 Python 运行时，创建本目录的 Python 虚拟环境并安装依赖，后续双击直接打开。完整仓库首次启动会从内附发行 ZIP 恢复网页，无需前端构建工具。

DWG 读取需要另装 ODA File Converter 或其他受支持转换器；完整 QGIS 工程生成需要 QGIS Python。插件自带转换核心和便携 CAD 解析库，不需要克隆源码仓库。各电脑首次安装软件后均需运行自己的环境检查，不复制另一台电脑的 `.venv`。

网站发行包不内置 Python；首次启动按需联网安装到当前用户目录，无需管理员权限。QGIS、ODA 和大型模型仍需分别安装，不能将网站可启动等同于这些扩展能力已经可用。具体步骤见[使用指南](project/docs/USER_GUIDE.md)。

## 功能与边界

| 能力 | 网站 | QGIS 插件 |
|---|---|---|
| DWG/DXF 转换、八图层、字段证据、拓扑整理 | 支持 | 支持 |
| 成果预览、空间抽检、原始 HANDLE 与属性追溯 | 支持 | 支持 |
| 可选语义模型建议与真实调用状态 | 支持 | 支持 |
| 硬规则智能审查、人工判定、模型辅助解释 | 完整工作台 | 可打开转换报告；完整工作流使用网站 |
| PushPK 工程审查 | 支持 | 使用网站 |
| 缺口分析、候选生成、智能规划、人工审批、不可变版本与复审 | 完整工作流 | 支持导入候选包进行审核 |

智能审查保留 PASS、FAIL、NOT_APPLICABLE、UNVERIFIABLE、ERROR 等状态。自动发现表示待核验问题，不等于人工确认的设计错误。缺少真实 CRS、物理承载、容量或规范适用性依据时，设计候选会阻断；系统不凭空补造坐标、资产编号、容量和业务边界。

智能设计在转换成果上建立独立工作区，依据选定缺口生成方案。模型只提出受证据约束的意图；确定性算法负责几何与硬约束，人工决定是否批准。版本生成不覆盖原始转换成果。此能力为辅助设计，仍需工程人员复核。

普通转换无需模型。可选本地 Ollama 或兼容 API 的语义辅助；网站模型规划使用 Ollama。模型未安装、服务不可用、调用失败或候选阻断均如实显示，不以规则回退冒充模型成功。规范 PDF 与可检索索引随包提供，默认不启用未经项目适用性审核的规范引用。

不以自动接受比例、规则覆盖率、结构健康度或模型调用次数宣称人工准确率达标。独立真值、工程可施工性和人工节时仍需专项评估。

转换配置分为通用核心、图纸族规则和项目事实三层。系统根据 CAD 的图层、标注、设备和区域关系识别建筑接入型或 Homepass/FAT 型；证据不足、冲突或混合制式时保留通用处理。SHA256 仅用于授权已审核原图的项目事实，不用于识别图纸族。修改或重新保存图纸后可复用符合证据的族规则，但不会继承原项目代码、根绑定和人工裁决。现有样例验证不代表任意未知图纸都能无配置正确转换。配置与加载记录见 [Profile 规则](project/docs/PROFILE_RULES.md)。

## 最终成果

`project/data/output/final/` 仅保留本次重新运行的两份标准样例。每份目录包含：

- `Shape/`：八图层 Shapefile、QML/QMD 和使用相对数据路径的 QGZ。
- `gpkg/`：含完整属性与证据的 GeoPackage。
- 预览、质量报告、空间复核页面与 `conversion_manifest.json`。

整体复制单个国家目录即可移动成果；不要只复制 QGZ。在线底图需要网络，八个本地业务层可以离线打开。原始 DWG 位于 `project/data/cad_input/`，保留字节级来源证据。`project/data/reference/design_inputs/` 为内部回归所需参考输入，不作为当前转换成果。

[交付验证记录](project/docs/RELEASE.md)列出实际检查及尚未验证的范围。

## 开发与复现

修改网站源码后，使用 Node.js 22.12+、pnpm 10 重新构建，或给根目录启动脚本传入 `-Rebuild`。

```powershell
$env:PYTHONPATH = "$PWD\project"
.\.venv\Scripts\python.exe -m pytest project/tests -q
pnpm.cmd --dir web lint
pnpm.cmd --dir web build
.\.venv\Scripts\python.exe project/scripts/validate_current_deliveries.py
```

重跑标准样例（输出目录应为空，先关闭占用旧成果的 QGIS 工程）：

```powershell
.\.venv\Scripts\python.exe project/scripts/build_template_delivery.py "project/data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" project/data/output/final/Morocco --profile morocco --semantic-profile project/config/semantic_profiles/aga_alb_tr2.yaml --project-name AGA_Morocco
.\.venv\Scripts\python.exe project/scripts/build_template_delivery.py "project/data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg" project/data/output/final/Indonesia --profile indonesia --semantic-profile project/config/semantic_profiles/gorontalo_dmph.yaml --project-name Gorontalo_Indonesia
```

上述语义配置是组合入口：图纸族须通过源证据检查，项目事实须匹配原图 SHA256。手动选择也不会跳过检查。构建发行包和更新主分支见[发布指南](project/docs/PUBLISH.md)。

```text
project/cad2gis/      共享转换、审查与辅助设计核心
project/config/       规则、字段契约、图纸配置与规范索引
project/qgis_plugin/  QGIS 宿主与候选审核
project/services/     HTTP API 与后台 worker
project/tests/        自动化回归
project/scripts/      构建、检查与复跑
project/data/         原始样例、参考资料、冻结输入与最终成果
project/docs/         用户指南、架构、方法、配置与验证
web/                  网站源码
releases/             当前网站与插件发行包
```

[使用指南](project/docs/USER_GUIDE.md) · [架构](project/docs/ARCHITECTURE.md) · [文档索引](project/docs/README.md)
