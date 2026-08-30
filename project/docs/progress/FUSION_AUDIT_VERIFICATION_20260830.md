# Fusion 能力融合验证记录（2026-08-30）

## 1. 验证范围

- 远端基线：`d4ce9d6073c6d47c0430aa7d8d7d7ead02b2e109`
- 实施分支：`codex/fusion-capabilities-20260830`
- 旧候选提交归档：`codex/archive-aga-candidates-20260830`
- 真实输入：`project/data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg`
- 语义配置：`project/config/semantic_profiles/aga_alb_tr2.yaml`
- 临时输出根：`project/data/output/_tmp/fusion_audit/`
- `project/data/output/final/` 未作为任何写命令的目标。

融合能力默认关闭，只能通过 `--fusion-audit` 显式开启。开启后只产生
`ctx.stats`、JSON/HTML 报告和独立预览 GPKG，不回填正式八层。

## 2. 自动化验证

### 聚焦测试

```powershell
python -m pytest `
  project/tests/test_relation_audit.py `
  project/tests/test_fusion_audit_pipeline.py `
  project/tests/test_field_dependency_audit.py `
  project/tests/test_fibre_allocation_audit.py `
  project/tests/test_export_fusion_audit_preview.py `
  project/tests/test_rooted_network_delivery.py `
  project/tests/test_network_postprocessor.py `
  project/tests/test_report_writer.py -q
```

结果：退出码 `0`，`93 passed`。

### 语法与全量测试

```powershell
python -m compileall -q project/cad2gis project/scripts
python -m pytest project/tests -q
```

结果：两个命令退出码均为 `0`；全量测试 `581 passed, 1 skipped, 63 warnings`。
跳过项为可选大文件 `data/temp/morocco.dxf` 不存在，与本次融合无关。

### 当前正式交付只读验证

```powershell
$env:PYTHONIOENCODING='utf-8'
python project/scripts/validate_current_deliveries.py
```

结果：退出码 `0`。回归契约保持：Morocco `125` 个要素，Indonesia `277` 个要素，
两者均为 `EPSG:4326`。首次未设置 `PYTHONIOENCODING` 时，验证逻辑执行完成但在
输出中文 JSON 时触发 Windows `cp1252` 编码错误；设置 UTF-8 后原命令成功。

## 3. 真实 DWG 关闭/开启双跑

关闭审计：

```powershell
python -m cad2gis `
  --input "project/data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" `
  --output "project/data/output/_tmp/fusion_audit/off" `
  --format gpkg `
  --semantic-profile "project/config/semantic_profiles/aga_alb_tr2.yaml"
```

开启审计：

```powershell
python -m cad2gis `
  --input "project/data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" `
  --output "project/data/output/_tmp/fusion_audit/on" `
  --format gpkg `
  --semantic-profile "project/config/semantic_profiles/aga_alb_tr2.yaml" `
  --fusion-audit
```

两次命令退出码均为 `0`，均生成 `125` 个正式要素、`86` 个复核要素、
`33` 个网络节点和 `59` 条网络边；设计检查 `0 ERROR`，健康评分均为 `0.750`。
关闭版报告不含 `fusion_audit` 节点，开启版报告含该节点。

## 4. 审计发现

开启版报告统计：

| 类别 | 数量 |
|---|---:|
| 物理光缆组 | 25 |
| 光缆—基础设施承载关系 | 30 |
| 重合光缆候选 | 0 |
| 关系身份问题 | 0 |
| 字段决策记录 | 773 |
| CODE 重复 | 1 |
| 悬空正式引用 | 0 |
| 歧义正式引用 | 0 |
| 纤芯分配候选 | 0 |
| 未解析纤芯记录 | 127 |

字段决策状态为：`RECORDED_CHANGE=187`、`EVENT_MISMATCH=323`、
`UNRECORDED_CHANGE=263`。抽样和按字段归类表明，这些差异来自当前正式流程的既有
溯源缺口，而不是审计写入：`project_profile` 先记录候选/拓扑事件，后续 rooted
finalizer 又清除或覆盖字段但未追加事件。主要包括候选 `REF_NRO/REF_PM/NOM`、
`CODE_INFRA`，以及未登记的 `CODE/ORIGINE/EXTREMITE/TYPE_CABLE/CABLE_AMONT/BPE_CODE`。
本次只读融合保留这些发现，没有据此改写正式字段。

唯一重复 CODE 为 `AGA-ALB-TR2`，同时出现在 SITE 与 ZPM；这被标记为审计问题，
没有自动重编号。127 条未解析纤芯记录均为 `MISSING_EXACT_OBJECT_CODES`；因为同一条
源记录没有同时出现唯一 CABLE.CODE、唯一设备 CODE 和范围，所以没有跨记录拼接或
制造候选。

## 5. 八层零差异与独立预览

```powershell
python project/scripts/export_fusion_audit_preview.py `
  --business-gpkg "project/data/output/_tmp/fusion_audit/on/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg" `
  --report-json "project/data/output/_tmp/fusion_audit/on/AGA-Al Baraka TR2-含坐标系_report.json" `
  --output "project/data/output/_tmp/fusion_audit/fusion_preview.gpkg"

python project/scripts/compare_business_layers.py `
  "project/data/output/_tmp/fusion_audit/off/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg" `
  "project/data/output/_tmp/fusion_audit/on/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg"
```

结果：两个命令退出码均为 `0`。SITE、BOITE、PTECH、IMB、CABLE、
INFRASTRUCTURE、ZPM、ZNRO 八层全部满足：

- `column_differences = 0`
- `scalar_differences = 0`
- `geometry_differences = 0`
- `crs_equal = true`
- `equal = true`

另将开启版业务 GPKG 与 `fusion_preview.gpkg` 比较，八层同样全部零差异。
预览 GPKG 的 `AUDIT_*` 表已注册并可独立读取，记录数与开启版报告一致。

## 6. 结论

旧提交的算法价值已经以“显式、只读、可审计”的能力融合到最新远端基线；
默认交付路径保持原行为，真实 DWG 已证明开启审计不会改变正式八层。审计同时揭示了
后续可以单独治理的字段事件链缺口，但没有越权把审计判断提升为人工确认事实。
