# Indonesia migration verification

Date: 2026-08-09

## Authoritative v6 run

> 2026-08-09 output cleanup: the canonical delivery folder is now `data/output/final/Gorontalo/`. Paths in older sections that point into `validation_*` are historical only.

本轮是印尼图纸独立 profile 的规则复跑。当前环境没有可执行的 AutoCAD/ODA/LibreDWG 转换器，因此 v5/v6 使用项目中已经保存的 DXF 验证“DXF → GPKG”规则链；不能把它表述成新的 DWG→DXF 转换实验。原始 DWG 转换工具仍按 AutoCAD → ODA → LibreDWG 优先级执行。

- Input DXF used by the v6 rule rerun: `data/archive/output_cleanup_20260809/validation_20260809_indonesia_profile_v4/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dxf`
- Canonical output folder: `data/output/final/Gorontalo/`
- GPKG: `data/output/final/Gorontalo/gpkg/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.gpkg`
- Audit JSON: `data/output/final/Gorontalo/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO_report.json`
- DXF 可直接打开查看：本机归档中的上述 `.dxf` 文件；该中间文件不属于 GitHub canonical output。

## v4 → v5 → v6

| 指标 | v4 基线 | v5 | v6 当前 |
|---|---:|---:|---:|
| 确认业务要素 | 430 | 267 | 253 |
| 业务对象自动接受 | 228/430 = 53.02% | 253/267 = 94.76% | 253/253 = **100%** |
| 复核队列 | 202 | 14 | **0** |
| 证据要素 | 7838 | 8001 | **8015** |
| `CAD_TEXT` | 1364 | 1364 | **1364** |
| 健康评分 | 0.730 | 0.730 | 0.730 |

业务要素从 430 减到 253 不是删除了 177 个真实业务设备，而是把无法由图层、块名、块属性或空间上下文确认的对象降级为版面/证据对象；这是本轮针对“泛名 Line/Core、FDT/FAT 详图污染八大层”的核心修复。换言之，100% 是“确认业务对象的自动接受率”，不是“6940 个 CAD entity 全部转为业务资产”的比例。

## v6 处理结果

- CAD 实体：6940；解析图元：5354；`TEXT/MTEXT`：1325/39；标注保留：1364/1364。
- 清洗对象：10143；详图布局标记：6537；表格标记：114；版面/证据过滤：9890。
- 输出总要素：8268，其中业务要素 253、证据要素 8015。
- 业务层：`BOITE=47`（`FAT DWG=44`、`FDT DWG=3`）、`PTECH=172`、`CABLE=9`、`INFRASTRUCTURE=25`。
- `FO 24 CORE`/`FO 48 CORE` 的明确光缆线进入 `CABLE`；`SLING WIRE` 进入 `INFRASTRUCTURE`；`SPLICING FDT`/`FDT LAYOUT` 中的拼接结构和端口线只作为 `CAD_LAYOUT` 证据。
- `IMB`、`SITE`、`ZNRO`、`ZPM`、`机房` 为空是源图语义不足/没有确认资产的结果，不应为了视觉上“八层都有数据”而制造对象。
- 当前解析器仍有 222 个未支持 CAD entity，主要是 `DIMENSION`、`LEADER`、`MULTILEADER`、`OLE2FRAME`；它们是解析覆盖率问题，不应被默认为业务对象。

健康评分仍为 0.730，3835 个设计检查错误中 3834 个属于业务属性缺失。该指标与分类自动接受率不同，不能用 v6 的 100% 业务对象接受率推导健康评分也应为 1.0。

## GPKG/QGIS 验证

GPKG 除标准八层外还保留 `CAD_LAYOUT`、`CAD_TEXT` 等证据层。`CAD_TEXT` 的点是文字插入锚点，文字内容在 `TEXT_CONTENT` 字段中，并没有在 DXF→GPKG 过程中消失。

1. 在 QGIS 加载上述 GPKG。
2. 业务核对只打开 `BOITE/CABLE/PTECH/INFRASTRUCTURE` 等业务层。
3. 需要核对原 CAD 版面时打开 `CAD_LAYOUT`。
4. 对 `CAD_TEXT` 打开标签，字段选择 `TEXT_CONTENT`；必要时用 `ORIENTATION` 调整显示。

## 摩洛哥回归

- DXF: `data/temp/AGA-Al Baraka TR2-含坐标系.dxf`
- GPKG: `data/output/final/AGA/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg`
- Audit JSON: `data/output/final/AGA/AGA-Al Baraka TR2-含坐标系_report.json`
- 结果：173/173 业务对象自动接受，复核 0，ODF01–ODF07 保留，健康 0.750；与前一回归基线 173/173、0.750 一致。

结论：印尼规则通过 profile-local 配置和预处理分支隔离，未修改摩洛哥的 ODF、上下游 CABLE、SCHEMATIC_LINK 语义。
