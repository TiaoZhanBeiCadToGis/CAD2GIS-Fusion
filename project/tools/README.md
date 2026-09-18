# 本机工具目录

本目录用于本机运行时和转换器缓存，不随发行包提供大型工具或模型权重。

DWG 转换请在目标电脑安装完整的 ODA File Converter、AutoCAD 或受支持的 LibreDWG。不能只复制另一台电脑的单个可执行文件；它可能依赖安装目录中的库、授权和系统配置。

程序支持环境变量 `ODA_CONVERTER`、`ACCORECONSOLE`，并从系统安装、PATH 及工具目录发现可用转换器。具体顺序见 `project/cad2gis/dwg_converter.py`。

可选 Ollama 启动与下载使用 `project/scripts/start-local-model.ps1`；模型下载需要显式指定 `-Download`。基础转换无需模型。
