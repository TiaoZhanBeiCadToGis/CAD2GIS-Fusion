# FiberWeave 1.6.0 本地视觉模型配置

适用环境：Windows x64、QGIS 3.44、FiberWeave 1.6.0。核对日期：2026-11-10。

## 1. 哪些功能需要模型

| 功能 | 本地视觉模型 | Agent API |
|---|---|---|
| FTTH设备、光缆、承载设施交互绘制 | 不需要 | 不需要 |
| 属性、拓扑、容量规则检查 | 不需要 | 不需要 |
| 使用已复核GIS三类地面求解候选 | 不需要 | 不需要 |
| 简化几何参考建模 | 不需要，影像只作核对底图 | 不需要 |
| 影像分割参考：提取建筑、道路候选 | 需要本文环境及两个模型 | 不需要 |
| 自然语言Agent辅助操作 | 不由本文模型提供 | 需要单独配置 |

插件ZIP包含调用代码，不包含模型权重、独立Python环境和大型样例影像。安装插件不会自动安装这三类资源。模型在本机CPU运行，不需要GPU、CUDA或视觉模型API密钥。

当前“新建项目”的通用项目流程接入已复核GIS地面；本文的影像分割流程面向已有有效清单和配套输入的Plan/EJA02项目。仅下载两个模型，不能把任意截图直接变成完整设计项目。

## 2. 下载来源

| 资源 | 官方入口 | 说明 |
|---|---|---|
| Python | [Windows下载页](https://www.python.org/downloads/windows/) | 使用64位Python 3.12；本机复核环境为3.12.4。其他大版本未在本次验证 |
| Windows运行库 | [Microsoft Visual C++ v14运行库说明](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) | 下载x64运行库；[微软x64安装文件](https://aka.ms/vc14/vc_redist.x64.exe) |
| ONNX推理环境 | [ONNX Runtime安装说明](https://onnxruntime.ai/docs/install/) | 安装CPU包`onnxruntime`，不使用`onnxruntime-gpu` |
| 建筑模型 | [固定版本文件页](https://huggingface.co/datasets/UAV4GEO/GeoDeep-Models/blob/72b7f9c11ee85b33d894e68fd936af548d7be78f/buildings_ramp_XUnet_256.onnx) | RAMP XUnet，82,088,945字节，约82.1 MB |
| 道路模型 | [固定版本文件页](https://huggingface.co/datasets/UAV4GEO/GeoDeep-Models/blob/72b7f9c11ee85b33d894e68fd936af548d7be78f/road_segmentation_model_with_metadata_26_10_22.onnx) | 97,724,793字节，约97.7 MB |
| 模型能力说明 | [发布方GeoDeep模型目录](https://github.com/uav4geo/GeoDeep#models) | 建筑和道路候选分割；本插件使用独立ONNX调用代码，无需额外安装GeoDeep |

权重合计约180 MB，Python依赖另需磁盘空间。已经有可用环境时直接复用，不要重复复制影像和环境。不要把模型放入QGIS插件目录，升级插件可能替换该目录。

## 3. 创建独立环境

安装64位Python 3.12及微软x64运行库。以下命令在**PowerShell**中执行，不在QGIS Python控制台或Git Bash直接执行。Git Bash仍可用于代码仓库操作。

下面以`C:\FiberWeaveVision`为例，可换成有空间的目录；后续命令保持同一路径。

```powershell
$visionRoot = 'C:\FiberWeaveVision'
New-Item -ItemType Directory -Force -Path "$visionRoot\models" | Out-Null
py -3.12 -m venv "$visionRoot\.venv"
if ($LASTEXITCODE -ne 0) { throw '创建环境失败，请检查64位Python 3.12是否已安装' }
& "$visionRoot\.venv\Scripts\python.exe" -m pip install --upgrade pip
& "$visionRoot\.venv\Scripts\python.exe" -m pip install --only-binary=:all: numpy==2.2.6 onnxruntime==1.23.2 Pillow==12.0.0 rasterio==1.4.3 pyproj==3.7.2 shapely==2.1.2 psutil==7.1.3
if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，先处理网络、Python版本或wheel缺失问题' }
& "$visionRoot\.venv\Scripts\python.exe" -m pip check
```

这些是本机已使用的直接依赖版本，不表示本次在另一台全新电脑上完成了安装验收。命令不需要激活虚拟环境，也不修改PowerShell执行策略。若没有`py`命令，可把`py -3.12`换成自己Python 3.12的完整`python.exe`路径。

## 4. 下载权重并校验

接着在同一个PowerShell窗口运行。已存在模型时，可跳过下载，直接进行SHA256校验。网络无法访问Hugging Face时，可用能访问的电脑从上述官方文件页下载，再转移到`models`目录；不要用同名但未经校验的权重替代。

```powershell
$modelBase = 'https://huggingface.co/datasets/UAV4GEO/GeoDeep-Models/resolve/72b7f9c11ee85b33d894e68fd936af548d7be78f'
curl.exe --fail --location --retry 3 --output "$visionRoot\models\buildings_ramp_XUnet_256.onnx" "$modelBase/buildings_ramp_XUnet_256.onnx"
if ($LASTEXITCODE -ne 0) { throw '建筑模型下载失败' }
curl.exe --fail --location --retry 3 --output "$visionRoot\models\road_segmentation_model_with_metadata_26_10_22.onnx" "$modelBase/road_segmentation_model_with_metadata_26_10_22.onnx"
if ($LASTEXITCODE -ne 0) { throw '道路模型下载失败' }
$expected = @{
  'buildings_ramp_XUnet_256.onnx' = '97cdf2d6c45daad8367efdb86dbb421a40926a50d4b493df6e71360b0cb03920'
  'road_segmentation_model_with_metadata_26_10_22.onnx' = '00593a8171857a707a0b32498126def40e77c853780a8f2c6a7eb159167d686a'
}
foreach ($file in $expected.Keys) {
  $actual = (Get-FileHash -LiteralPath "$visionRoot\models\$file" -Algorithm SHA256).Hash.ToLowerInvariant()
  if ($actual -ne $expected[$file]) { throw "模型校验失败：$file" }
  Write-Host "SHA256 OK: $file"
}
```

固定版本下载链接避免上游更新后模型字节变化；插件任务还会按项目清单中的`sha256`检查模型。不能只改文件名或填入任意校验值绕过检查。

## 5. 检查本机能否加载

以下命令只检查依赖、模型校验和CPU加载，不下载影像，不生成线路。Windows下先加载系统运行库，与插件实际推理入口采用相同处理，避免单独`import onnxruntime`产生误导性的DLL错误。

```powershell
@'
import ctypes, hashlib, importlib.metadata, os, sys
from pathlib import Path

if os.name == 'nt':
    system = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32'
    for name in ('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll',
                 'msvcp140_1.dll', 'msvcp140_2.dll', 'concrt140.dll'):
        dll = system / name
        if dll.is_file():
            ctypes.WinDLL(str(dll))

import numpy, onnxruntime as ort, PIL, rasterio, pyproj, shapely, psutil
ort.disable_telemetry_events()
models = {
    'buildings_ramp_XUnet_256.onnx': '97cdf2d6c45daad8367efdb86dbb421a40926a50d4b493df6e71360b0cb03920',
    'road_segmentation_model_with_metadata_26_10_22.onnx': '00593a8171857a707a0b32498126def40e77c853780a8f2c6a7eb159167d686a',
}
options = ort.SessionOptions()
options.intra_op_num_threads = 1
for name, expected in models.items():
    path = Path(sys.argv[1]) / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('MODEL_SHA256_MISMATCH: ' + name)
    session = ort.InferenceSession(str(path), sess_options=options,
                                   providers=['CPUExecutionProvider'])
    print('OK', name, session.get_providers(), flush=True)
print('DEPENDENCIES_AND_MODELS_OK; image inference not run', flush=True)
'@ | Set-Content -LiteralPath "$visionRoot\check_vision.py" -Encoding UTF8
& "$visionRoot\.venv\Scripts\python.exe" -B "$visionRoot\check_vision.py" "$visionRoot\models"
if ($LASTEXITCODE -ne 0) { throw '环境或模型加载失败，请先处理错误再生成通行网络' }
```

预期出现两行模型`OK`及`DEPENDENCIES_AND_MODELS_OK`。这证明能加载，不代表某张图的分割精度、影像完整性、地理配准或工程可通行性已经合格。

## 6. 在插件里填写

1. 从ZIP安装1.6.0并重启QGIS，打开FiberWeave工作台的**多源通行设计**。
2. 点击**打开项目**，选择独立项目目录里的`project.json`。升级前先备份旧插件目录内的`surveys/multisource`；此目录不在新版代码ZIP中。项目数据不在时，不能只靠下拉框里的Plan/EJA02名称运行。
3. 在**地面建模**选择**影像分割参考**。简化几何参考模式会隐藏模型输入行；通用导入项目使用已复核GIS地面，也不会显示这些配置。
4. 选择**建模主影像**。Plan可用Esri优先核对，EJA02可用Google/Esri对照；按当前项目资料确认，不按影像品牌承诺精度。
5. 填入下面三项，可用每行右侧的**选择**按钮。

| 界面字段 | 示例值 |
|---|---|
| 本地模型Python | `C:\FiberWeaveVision\.venv\Scripts\python.exe` |
| 建筑模型 | `C:\FiberWeaveVision\models\buildings_ramp_XUnet_256.onnx` |
| 道路模型 | `C:\FiberWeaveVision\models\road_segmentation_model_with_metadata_26_10_22.onnx` |

6. 成果目录选择项目目录以外的独立输出目录。先点**生成通行网络**，完成后点**加载通行面与待核项**，核对建筑、道路、其他可通行面的边界，再求解成本与长度。
7. 模型有有效缓存时可能复用缓存。阶段记录中的`CACHE_REUSED`与新推理不同，不要把缓存耗时当成新推理耗时。

**保存配置：** 1.6.0的三个输入框会用于本次任务，但不要假设点击“生成”会改写原项目清单。切换项目或重启时，界面会重新读取`project.json`里的`model_config`。要长期保留，先备份清单，再用文本编辑器只修改其中的`model_config`，其他项目内容保持原值。JSON路径可用正斜杠：

```json
"model_config": {
  "model_python": "C:/FiberWeaveVision/.venv/Scripts/python.exe",
  "models": {
    "BUILDING": {
      "path": "C:/FiberWeaveVision/models/buildings_ramp_XUnet_256.onnx",
      "sha256": "97cdf2d6c45daad8367efdb86dbb421a40926a50d4b493df6e71360b0cb03920"
    },
    "ROAD": {
      "path": "C:/FiberWeaveVision/models/road_segmentation_model_with_metadata_26_10_22.onnx",
      "sha256": "00593a8171857a707a0b32498126def40e77c853780a8f2c6a7eb159167d686a"
    }
  }
}
```

这是已有清单中的一个成员片段，不是可独立运行的完整项目文件。检查相邻成员之间的逗号；不要把整份清单替换成这段。

## 7. 常见问题

| 现象 | 处理 |
|---|---|
| 看不到模型配置行 | 检查是否选择影像分割参考；通用GIS导入项目不使用这个入口 |
| Plan/EJA02提示项目数据未加载 | 打开独立项目包中的有效`project.json`；插件代码ZIP没有大型缓存数据 |
| `DLL load failed` | 确认64位Python、微软x64运行库；用本文完整检查命令，不要仅凭裸`import onnxruntime`判断。仍失败时保存完整错误，不复制来路不明的DLL |
| `MODEL_SHA256_MISMATCH` | 比较SHA256，检查下载失败、HTML错误页、同名不同版本；重新获取固定版本 |
| 切换项目后三项路径恢复旧值 | 修改对应项目清单中的`model_config`；路径不是全局自动保存配置 |
| 模型加载正常，生成仍失败 | 检查项目的影像、地理参考、OSM、固定输入和证据文件是否完整，输出日志是否有具体缺失路径；加载测试没有覆盖这些数据 |
| 不能联网 | 已下载环境、权重、完整项目影像缓存可减少联网依赖；首次安装依赖及获取影像仍可能需要网络。不能把缺瓦片视为可通行面 |

## 8. 模型范围及来源说明

模型发布仓库标记Apache-2.0，建筑模型上游RAMP影像/数据可能另有非商业等条款。原验证已记录该差异；这里提供原发布方链接，不把权重随插件重新分发，也不据仓库标签作商业权利链已核清的承诺。见[RAMP官方FAQ](https://rampml.global/ramp-faqs/)及模型发布方条款。

道路模型目录主要面向宽机动车道、路口和环岛；未识别窄巷不等于不存在道路。建筑分割可能包含屋顶倾斜投影、阴影或合并楼栋，需要结合OSM、场勘点位和人工修订。它输出研究候选，不提供楼高、产权边界或施工通行许可。

## 9. 本次核验记录

2026-11-10在现有本机Python 3.12.4环境中，按插件Windows运行库预加载方式检查：两个固定模型SHA256匹配，ONNX Runtime 1.23.2成功建立CPU会话，本文列出的七个直接依赖均可导入。本次只核验配置文档和模型加载，没有重新下载约180 MB权重、重装环境、执行整幅影像推理或重算Plan/EJA02线路。新电脑应自行执行上面的安装和检查步骤后再运行项目。
