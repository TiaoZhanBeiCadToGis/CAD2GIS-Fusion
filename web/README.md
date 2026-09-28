# FiberWeave Web

React/Vite interface for the shared conversion, review and assisted-design API. See [installation and usage](../README.md).

- `/`: project overview, drawing input and optional model configuration.
- `/process/:jobId`: actual task progress.
- `/result/:jobId`: eight-layer delivery, spatial review, intelligent review, candidate planning and version management.
- `/topology/:jobId`: read-only physical/fibre topology, capacity and evidence explorer.
- `/#intake`: five-role topology project intake and build status.

Develop with `web/start-web.ps1`; port 5173 proxies the API to port 8000. The root launcher uses prebuilt `web/dist` in production. Pass `-Rebuild` after changing frontend source. The distributed website ZIP contains the built assets and needs no Node.js on the target computer.

## 光纤拓扑工作台

先在 `/#intake` 按角色登记 GIS、`Routes Optiques`、`Plans de Boite`、`Plan de Baie` 和 `Synoptique`；预检后构建。状态达到 `READY` 时，可从结果页点击“打开拓扑工作台”，或直接访问 `/topology/<jobId>`。页面使用与 QGIS 相同的后端查询语义，不在浏览器重新推断熔接或可用容量。

工作台支持：

- 在 `JAD-MAR-0001`、`JAD-MAR-0002` 或全网之间切换；
- 搜索 CABLE、SITE、BPE、PBO，查看每条物理边的起讫设备；
- 把同一走廊内重合的多条光缆列为独立业务边；
- 用 12 列矩阵查看 Tube/Fibre，并区分在用、明确可用、预留、连接占用、未知和冲突；
- 点击纤芯查看逐跳光路，再在“证据”页签定位 Excel 工作表/单元格或 GIS 字段；
- 查看 `BOITE.NB_SPLICES` 来源值、逐行关系计算值和质量问题。

容量栏中的“明确可用”不是 `容量 - GIS 已用`。没有逐芯确认的数据保持“未知”，未知不会显示为绿色，也不会进入智能设计输入。工作台是只读的；搜索、PM 切换、光路追踪和重合展开均不会修改任务数据。

开发验证：

```powershell
npm test
npm run lint
npm run build
npm run test:e2e
```
