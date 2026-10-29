# 从原图到当前交付

## 1. 接入和识别

在网站上传 DWG/DXF，或在 QGIS 的 FiberWeave 转换窗口选择原图。选择输出目录并开始转换。完成后打开 `FiberWeave.qgz` 或结果页的原图配准工作台。

系统记录源文件摘要，交付 SITE、BOITE、PTECH、IMB、CABLE、INFRASTRUCTURE、ZPM、ZNRO 八层，以及字段来源、源实例、SVG 目录和阶段记录。工作台顶部显示各阶段状态与下一步操作。

## 2. 原图与证据

在并排地图中点击对象，或搜索 HANDLE、编号和原文；查看源实体与业务对象的双向对应。布局、图例与表格可提供证据，独立于现场业务几何。`workflow.html` 提供离线证据目录。

## 3. 配准预览

源 EPSG 与源坐标变换优先保留。需要进一步配准时，在原图取点并录入目标投影坐标，或导入 CSV/JSON 点表。填写依据、目标 CRS、项目容差，分开控制点与检查点。

保存点表 → 拟合并查看独立残差 → 预览配准几何 → 生成独立交付版本。修改点表会使旧拟合和预览失效，界面提示重新计算。底图参考与测量参考分别记录。

## 4. 比较、采用与下载

版本列表显示目标 CRS、要素数、检查点 RMSE 和 QGIS 验证状态。点击版本查看其实际地图；QGIS 重载通过后，可以「采用此版本」。顶部「下载当前交付」随选择切换，包含该版本的 GIS、QGIS、原件与审计材料。

「恢复原转换版本」切回父包。采用动作记录版本与来源，不覆盖原件、父包或既有版本。并发选择、源包变化、版本文件被改动时，服务拒绝沿用旧状态并提示重新加载。版本采用是交付选择，专业批准另行记录。

## 5. QGIS 与接入设计

打开交付包内的 `FiberWeave.qgz`，保持 `Shape/`、`gpkg/`、`audit/` 相对目录。插件菜单「FiberWeave 原图配准与交付版本」会启动只监听本机的独立审阅会话，无需手工填写网页地址。会话复用转换窗口配置的引擎和 Python。

在 FiberWeave 功能栏继续做对象查询、原图追溯、拓扑审查与住户接入候选生成。接入候选支持优先复用和最短有效路径；候选在独立工作层中审查，不覆盖源交付。

## 6. 批量复跑

在仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe project/scripts/run_corpus.py --phase my-five-drawing-run
# 使用本机 QGIS Python 打包并进行真实重载、搬移检查
& 'D:\QGIS 3.44.12\bin\python-qgis-ltr.bat' project/scripts/package_corpus_qgis.py project/data/cad_input/runs/my-five-drawing-run
.\.venv\Scripts\python.exe project/scripts/publish_corpus_current.py --phase my-five-drawing-run
.\.venv\Scripts\python.exe project/scripts/build_sample_index.py
```

QGIS 路径按本机安装位置替换。每个批次保存原件摘要、引擎与配置摘要、运行结果；相同批次不覆盖已有结果。新的代码或配置使用新的批次名。
