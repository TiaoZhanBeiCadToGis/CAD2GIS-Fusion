# 第三方基线

`cad_to_gis_convert/` 是原团队成果 `CAD2GIS-Fusion_previous/project/lib/cad_to_gis_convert/` 的迁移副本，其上游为 QGIS 插件 **CAD To GIS Convert**。当前目录保留 GPL-3.0-or-later 许可证和原始元数据，并在 `dwg_support.py` 中应用当前项目的一处可移植性补丁：通过 Windows 环境变量发现安装目录，避免写死磁盘绝对路径。旧成果目录删除后，以这里作为唯一的第三方对照基线。

本项目可复用其 DWG→DXF、块处理、重投影和 GPKG/SHP 输出能力，但业务代码不得直接写入该目录。正式接入前需补充：

1. 许可证与发布方式确认；
2. 参数名和 QGIS 版本回归测试；
3. 与 QGIS 原生 DWG/DXF 导入、GDAL/OGR 和 ezdxf 的对比基线；
4. 对闭合线转面、块展开和 CRS 的行为测试。
