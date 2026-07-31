# 会话恢复速览（HANDOFF）

> 新对话开场先看这个。数字在这，问题在 ISSUES.md，历史在 CHANGELOG.md。协作规则见 `docs/协作开发指南.md`。口径细节看 memory/。
> 最近更新：2026-07-31

## 一句话

电信 CAD（DWG/DXF）→ GIS 转换，FTTH 光纤到户，挑战杯竞赛。6 层流水线 + 规则/LLM 双引擎，405 tests 全绿。

## 当前数字（只在这改）

| 指标 | 值 |
|---|---|
| 测试 | **405 passed**（15 文件） |
| 摩洛哥 AGA 自动率 | **91.53%**（486/531），健康 0.75 |
| 印尼 Gorontalo 自动率 | **58.6%**（4064/6938），健康 0.93 ⚠️ |
| 抽检正确率 | **100%**（53/53 可评估子集，CI 93.2%-100%，H1 curve 验证）；**130 条总样本**（v3 扩样），AI 预标 84 条，46 条待人工复核 |
| 拓扑端点引用 | **169/542**（271 线 ×2 端点，31.2%，线buffer 25m 搜索） |
| services | FastAPI #50（真实 DWG 全链路未测） |
| qgis_plugin | 未开发 |
| ⚠️ 健康 0.93 > 0.75 | 印尼泛名层沉默不报错，摩洛哥严格检查——健康 ≠ 分类质量 |

## 最近进展

**#62 拓扑线buffer搜索（07-31）**：`link_endpoints_to_devices` 改线 buffer 搜索替代端点搜索——buffer 全线 25m→设备点投影→按投影位置分配 ORIGINE/EXTREMITE。解决 CAD 制图误差（端点距设备中位 22m）致旧端点搜索填表率 0。AGA 实测 0→**169 端点**（271 线，62.4% 至少一个端点有引用）。+4 新测试，405 passed 零回归。

**#62 CODE 关联策略（07-31）**：`link_codes_to_primitives` 按 CODE 前缀选目标几何类型——PBO/PM/BPE/BPI/PTO→Point(箱体)、CDI→LineString(光缆)、BAT→Polygon(建筑)。+12 测试。

**#61 抽检扩样 + AI 预标（07-31）**：v2(99条)→v3(130条)，review 批过采样 29→45(全量覆盖)，auto 85。AI 预标 84 条(61 对/23 错)，46 条 IS_CORRECT=2 待人工复核(0层 27 条、BOM无编号 12 条、其他 7 条)。抽检标注指南同步更新至 v3 口径。

**#60 H1 curve 验证 + A5 shp 几何拆分（07-30）**：BOM 修正效果量化——before 86.8% → after 100%（+13.2pp）。7 个 BOM Polygon 箱体全修正。H4 文档数字全量同步（261→387, 89.8%→91.53%, #1-#51→#1-#59）。A5 shp 混合几何类型自动拆分为 `_point/_line/_polygon.shp`，静默吞异常改为 `raise OutputError`。389 tests 零回归。

**#59 抽检闭环第二轮（07-27）**：修复 _m 派生图元字段丢失。99 条标注，正确率 86.8%。7 条 BOM Polygon 误判机房 → 确认为箱体，规则回写 `layer_mapping.csv`（BOM,Polygon→4103011）。387 tests 零回归。

**#58 配置校准（07-25）**：24 字段 required 按 4 套成品共识重算，字段名对齐 xlsx 标准，别名 22→37 条，新建 BOITE TYPE_STRUCTURE 值域码表。

## 仍存在的难点

| 难点 | 性质 | 能否解 |
|---|---|---|
| 印尼 Line/Core 泛名层（2211/421） | 无 CODE/text/xdata，纯几何 | 规则无解，留 review |
| CODE 关联策略阻塞 topology | 0/271 端点引用：PBO CODE 关联到 LINE 而非 INSERT/Point | 技术可解，1 天 |
| 摩洛哥 43 个"0"层 | CAD 默认层无语义 | 留 review |
| 要素级真精度 | 官方无配对数据 | 不可得，转间接佐证 |
| 抽检 CI 宽 + 印尼零样本 | CI 93.2%-100% 但仅 53 可评估子集(130 总样本中 46 条 IS_CORRECT=2 排除)；印尼无抽检 | 当前 46 条人工复核后可出 v3 正确率；印尼抽 50 条 |
| ⚠️ 健康评分叙事风险 | 印尼 0.93 > 摩洛哥 0.75 不是"印尼更好" | 答辩单页解释 |

## 下一步（P1 → P2）

**✅ P0（已完成）**
1. ✅ BOM 修正 curve 验证 → 86.8%→100%，+13.2pp
2. ✅ 文档数字全量同步 → 261→387, 89.8%→91.53%, #1-#51→#1-#59
3. ✅ 健康评分 README 加粗警告（PPT 单页未做）

**P1（显著改善答辩数字）**
4. 印尼抽检 50 条 → AI 预标 + 人工复核，出印尼独立正确率（1 天）
5. ✅ shp 几何混合 bug → 已修复，自动拆 `_point/_line/_polygon.shp`（#60）
6. CODE 关联策略 → PBO→INSERT/Point，解锁拓扑引用从 0→正数（1 天）
7. 人工复核 46 条 IS_CORRECT=2 → 填 CSV 后跑 accuracy，出 v3 正确率基线（0.5 天，等数据组）

**P2（加分项）**
7. qgis_plugin adapter + 骨架 → 不依赖 QGIS 的 adapter + pytest（1-2 天）
8. services 真实 DWG 全链路 → curl 上传 .dwg → 转换 → 下载（0.5 天）

## 关键约束

- `.env` 含 PPIO API key，`.gitignore` 已忽略，push 前确认
- `data/cad_input/` + `data/reference/` 含摩洛哥运营商数据，公开仓库前脱敏
- `alt_impl/` 已删除；融合 = 直接改 `cad2gis/*`，不 import 队友
- 坐标透传：source/target_epsg 默认 null，赛方成品实测 EPSG:4326
- feature_type 口径：中文细类型名（光缆/机房/箱体…），非 8 标准层名

## 去哪看

- **所有卡壳 + 待办 + 方案**：`docs/progress/ISSUES.md`
- **逐项变更历史**：`docs/progress/CHANGELOG.md`（#1-#61）
- **开发速查**：`CLAUDE.md`（命令/架构/测试/约束）
- **抽检标注流程**：`docs/inspection/抽检标注指南.md`
