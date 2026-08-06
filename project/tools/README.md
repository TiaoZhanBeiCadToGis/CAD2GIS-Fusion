# tools/ — 团队共享转换器目录

本目录用于放置 DWG→DXF 转换所需的可执行文件，供程序在系统 PATH 未找到时自动发现。

## 支持的转换器

| 文件名 | 转换器 | 说明 |
| --- | --- | --- |
| `accoreconsole.exe` | AutoCAD 无头引擎 | **优先使用**，转换质量最高。位于 AutoCAD 安装目录下 |
| `ODAFileConverter.exe` | ODA File Converter | 降级方案，免费专有工具 |
| `dwg2dxf.exe` | LibreDWG | 降级方案，开源实验性 |

## 使用方法

1. 从本机 AutoCAD 安装目录复制 `accoreconsole.exe` 到此目录
2. 或从 https://www.opendesign.com/guestfiles/oda_file_converter 下载 ODA
3. 或从 https://www.gnu.org/software/libredwg/ 下载 LibreDWG

程序会按以下顺序检测转换器：
1. 环境变量（`ACCORECONSOLE` / `ODA_CONVERTER`）
2. 系统 PATH
3. Windows 注册表（仅 accoreconsole）
4. 全盘扫描（仅 accoreconsole）
5. **本目录**（最后兜底）

## 注意

- 可执行文件被 `.gitignore` 忽略，不进入版本控制
- 如果系统已安装 AutoCAD，无需在此目录放置任何文件
- 详见 `project/cad2gis/dwg_converter.py` 的检测逻辑
