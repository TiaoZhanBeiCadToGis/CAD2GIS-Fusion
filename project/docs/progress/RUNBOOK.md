# 构建与验收手册

## 通用字段补全与地址查询（2026-09-04）

详见 [规则、字段含义与命令](../gis/20260904_通用字段补全与地址工具.md) 和 [器材/提供方政策核对](../gis/20260904_器材字段与地址查询证据核对.md)。当前环境用 `project/.venv/Scripts/python.exe`，测试需写临时目录时可加 `--basetemp=project/data/output/staging/<本轮唯一目录>`。

新一轮字段验收除现有结构脚本外，必须检查 `field_fill_report.json` 的 `field_evidence_validation`、`boite_field_enrichment`、`auxiliary_field_enrichment`、`drawing_address_enrichment`。结构脚本通过不等于全部字段证据通过；Morocco 的 BPE05/BPE07 历史 CABLE_AMONT 已新增为明确待复核项。

`enrich_addresses.py` 不加入默认流水线，网络必须显式启用。批量只写新的 GPKG 副本；Google 查询结果不能直接永久写入。不要在源/正式文件上做地址测试，不要将测试邮编写入 final。

## 1. 环境

在仓库根执行：

```powershell
python --version
$env:PYTHONPATH = "$PWD\project"
python -c "import cad2gis; print(cad2gis.__file__)"
```

要求 Python 3.10+。DWG 输入还需 AutoCAD accoreconsole、ODA File Converter 或 LibreDWG；QGZ 构建需 QGIS Python。普通 Anaconda Python 无法直接导入 `qgis` 是正常现象。

## 2. 构建

所有新图和规则修改必须先输出到 `staging/<数据集>`；不得把 `final` 当试运行目录。覆盖正式成品前，必须先归档当前 `final/<数据集>`。归档统一放在
`project/data/archive/final_snapshots/<时间>_<数据集>_<基线提交>/`（也可压缩为同名 ZIP），
确认快照可读后才能执行覆盖。该目录仅用于本地恢复，不提交远端；远端只保留最新正式成品。

```powershell
python project/scripts/build_template_delivery.py `
  "<输入 DWG 或 DXF>" `
  "project/data/output/staging/<数据集>" `
  --project-name "<稳定项目名>" `
  --profile auto `
  --basemap auto
```

只有在证据已经冻结时才显式传 `--semantic-profile project/config/semantic_profiles/<profile>.yaml`。新图先用 `auto`，不要复制旧图专用代码。

转换会生成契约版本 `1.0` 的 `conversion_manifest.json`。构建成功时为 `VALIDATED`；只有显式发布流程可以改为 `PUBLISHED`。网站/插件读取该清单，不应依赖内部 Python 类或按国家选择接口。

## 3. 自动验收

```powershell
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
```

修改转换器后还必须用锁定基线比较完整 staging：

```powershell
python project/scripts/compare_delivery_baseline.py `
  --baseline project/config/baselines/delivery_44e7626.json `
  --candidate-root project/data/output/staging/capability_composition_20260906
```

只有输出 `ok=true` 才能进入人工验收或发布；`created_at/source_root` 是允许变化的元数据，图层数量、严格字段、几何和 QGIS 语义均为硬门禁。

图例验证必须使用 QGIS 自带 Python，并显式传入 QGZ：

```powershell
$qgisPython = "<QGIS安装目录>\bin\python-qgis-ltr.bat"
& $qgisPython project/scripts/validate_qgis_legends.py `
  "project/data/output/final/Morocco/Shape/AGA_Morocco.qgz" `
  "project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz"
```

本机 2026-08-31 验证使用 `D:\QGIS 3.44.13\bin\python-qgis-ltr.bat`；其他电脑按实际安装目录替换，不把该绝对路径写入配置或业务代码。

验收至少包含：

- 八层文件存在、CRS 与数量符合回归契约；
- FDT 全部在 SITE，所属光学 CABLE 全接入；
- Indonesia 43 个 FAT/PTECH 共点，容量 16；43 个 FAT 到各自 `CONNECTED_CABLE_HANDLE` 对应来源路线的距离为 0，并且 43/43 都是正式 CABLE 的精确 `ORIGINE/EXTREMITE` 端点；
- Indonesia 同一来源 HANDLE 在设备旧节点相交的全部路线分段应一起随挂杆点移动，不同 HANDLE、邻近线和无证据交点不得移动；
- Indonesia Gorontalo 正式 CABLE 采用单图画像 `MODULO=12`：24C→2T、48C→4T；48C 的源 2T/图例 4T 冲突必须在 GPKG 审计字段中完整可追溯；
- Indonesia 正式 INFRASTRUCTURE 的 CODE/NOM 均为唯一 `INF-IDN-GOR-xxxxxx`，Sling Wire 仍不得出现任何光纤容量、束管或光学设备关系；
- Indonesia 41/41 INFRASTRUCTURE 的 `ORIGINE/EXTREMITE` 必须同时引用并精确落在 PTECH；16 条派生 INF 必须连续覆盖 43/43 正式 CABLE，最大未覆盖长度为 0；该端点表示物理设施端点，不是 Sling Wire 的光学语义；
- Gorontalo 状态应满足源 `EXISTING→DEPLOYE`、源 `NEW→EN PROJET`，其余授权八层对象才可使用规划图默认；检查 `FIELD_EVIDENCE_JSON` 中的等级和来源；
- 规划 CABLE 无占用表时允许 `NB_FIBRE_UTIL=0`、`NB_FIBRE_DISP=CAPACITE`，但证据等级必须为 `PROFILE_DEFAULT`；
- Indonesia 682 个 Homepass IMB：682 个源 HANDLE 唯一、43 个服务区与 43 个 FAT 为唯一完整匹配、679 个数字 CODE、3 个具名对象不造 CODE、682 个 BPE_CODE 均可解析；
- Indonesia 必须有 2 个 ZPM，分别以 `FDT-01/FDT-02` 为 `CODE/REF_SRO/REF_PM`；两区不得重叠，并集必须等于上级 ZNRO。SITE/BOITE/CABLE 的 `REF_NRO/REF_PLAQUE`、BOITE/CABLE 的 `REF_PM` 以及 IMB/PTECH/INFRASTRUCTURE 的 `REF_PLAQUE` 必须完整且引用有效；
- 八个父图层显示 `图层名 [实际数量]`，标准子类保留并正确显示 `[0]`；
- 无证据字段仍为 NULL/candidate；
- 测试运行后真实反馈日志未被污染。

## 4. QGIS 人工验收

分别打开：

- `project/data/output/final/Morocco/Shape/AGA_Morocco.qgz`
- `project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz`

检查：

1. 图层树仍是八层，开启 OSM 前后不增删业务图层。
2. 在 1:100、1:250、1:500、1:1500 等比例尺缩放，标签动态避让且无大面积重叠。
3. 开启 OSM 后标签刷新不等待瓦片下载完成。
4. Morocco SITE 连接 7 条正式光缆；Indonesia 两个 SITE 各直接连接 4 条正式光缆，3 个源端口仍保留为证据。
5. FDT 不显示大黑箱，源 footprint 只在审计数据中查看。
6. 检查 `DMPH-1.010.C01`、`DMPH-1.010.C09`、`DMPH-2.011.C02`：BOITE、PTECH、正式 CABLE 端点及有同源句柄证据的派生 INF 应共点，不得再出现绿色 CABLE 露出于 INF 的短段；同时抽查 Sling Wire 和相交的不同 HANDLE 没有被带动。
7. 检查 P056/P057：P056 保持同源 `13546` 的节点化分段，P057 保持 `13542/13546/13552` 的共同端点；不得因 `FDT-ALL` 布局观感重复切线。
8. 路口无 DFS 回走形成的伪平行双线，分叉保持通信树语义。
9. 属性表中的 NULL 有来源说明，不以推测值填满。

## 5. 临时输出

调试产物只能进入：

- `project/data/output/staging/`
- `project/data/output/validation/`
- `project/data/output/label_validation_final/`

这些目录已被 Git 忽略，可删除并重新生成。正式结果进入 `final/`，人工抽检进入 `inspection/`。
`project/data/archive/final_snapshots/` 是正式成品覆盖前的可恢复快照，不属于可随意删除的临时输出。
