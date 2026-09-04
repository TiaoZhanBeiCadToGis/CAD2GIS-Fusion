# Homepass—FAT 服务关系策略规格

> 状态：项目负责人于 2026-08-31 批准实施
> 首个验证样本：`APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg`
> 策略名称：`homepass_fat_area`（Indonesia-like）
> 适用依据：图纸证据结构，不是国家名称

## 1. 目标与边界

本策略从明确的 Homepass 文字、FAT 服务区域和正式 FAT/BOITE 设备恢复
`IMB → BOITE` 关系。它只输出点状 IMB，不把 `Base Map` 地块线冒充建筑物面，
也不把 FAT 服务区域冒充 ZPM/ZNRO。

摩洛哥型 `terminal_pbo_building` 策略继续处理“建筑面—末端 PBO”证据结构；
新图纸通过独立的证据路由器选择 `terminal_pbo_building`、
`homepass_fat_area`、`hybrid` 或 `conservative`。`drawing_profile` 继续负责
图层方言、详图区隔离和样式，不能代替服务关系策略。

## 2. Gorontalo 原图证据基线

对锁定的中间 DXF 做只读审计得到：

- `Home Number`：682 条源文字；其中 679 个唯一数字，3 个学校名称；
- `FAT AREA FDT 1`：43 条 LWPOLYLINE；32 条带闭合标记，11 条未带闭合标记；
- 43 条多段线按源顶点顺序构面后全部有效；
- 682 个 Home Number 全部且仅落入一个 FAT 区域；
- 每区数量为 40 个区域×16、2 个区域×15、1 个区域×12，总计 682；
- 43 个区域与正式交付中的 43 个 FAT/BOITE 在 8.0 米候选容差内存在唯一完整
  一对一匹配，最大选中距离约 7.801469 米；
- 容差放大到 15 米会出现第二套完整匹配，因此 8.0 米是本图已验证上限，不能
  扩大为国家或全局默认事实；
- `Base Map` 1255 条线在多组精度网格下只能形成 397–459 个面，最佳仅有
  467/682 个标签唯一落面，不能作为本策略的建筑物真值。

以上数字是锁定图纸的回归不变量，不是所有 Indonesia-like 图纸的容量规则。

## 3. 区域构面契约

区域来源只接受配置列出的精确图层，首个样本为 `FAT AREA FDT 1`：

1. Polygon 直接校验；闭合 LineString 按环构面。
2. 未闭合 POLYLINE/LWPOLYLINE 只有在绘图级配置
   `allow_ordered_open_area_closure=true` 时，才可按源顶点顺序补最后一条闭合边。
3. 补边后的面必须有效、面积大于零，且不能造成 Homepass 多区域归属。
4. 配置许可和构面证据写入每个 IMB 的审计字段；原多段线 HANDLE、闭合状态和
   区域 WKT 必须保留。
5. 无效面或造成冲突的面只进入 review，不得靠 buffer、凸包或视觉模型修补。

Gorontalo 的开放多段线许可只写入其 drawing-specific semantic profile，不进入
默认配置。

## 4. 区域—FAT/BOITE 匹配契约

候选设备必须已经是八层业务对象中的 BOITE，并且源类型属于配置的服务类型
（首个样本只接受 `FAT`）。区域到设备的候选边为：

```text
distance(area_polygon, boite_point) <= configured_tolerance
```

匹配遵循以下门禁：

- 优先要求区域集合与 FAT/BOITE 集合存在唯一完整一对一匹配；
- 删除任意一条选中边后仍存在完整匹配，说明解不唯一，关系必须留在 review；
- 无法形成完整匹配时，只能接受双方都没有竞争者的局部唯一关系；
- `BPE_CODE` 只能写正式 BOITE.CODE，不能写 HANDLE、候选 CODE 或显示名称；
- 所有候选、选中距离、设备源 HANDLE 和匹配证据进入统计与溯源字段。

## 5. Homepass—IMB 生成契约

精确 Homepass 图层文字本身是 premise 身份证据，因此每条有效源文字生成一个
点状 IMB，几何使用源文字锚点。FAT 区域面只用于关系判断，不替代 IMB 几何。

字段规则：

- `ORIGINAL_ID`、`SOURCE_PREMISE_LABEL`：保留未经改写的源文字；
- `SOURCE_HANDLE`、`SOURCE_LAYER`、`TEXT_X/Y`：保留定位证据；
- 数字 Home Number 且绘图配置显式提供 `homepass_code_prefix` 时，生成
  `<prefix>-<九位源数字>`；不凭默认国家名生成 CODE；
- 非数字名称、重复数字或缺少显式前缀时不制造正式 CODE，只生成稳定候选字段；
- 有正式 CODE 时，`NOM_BATIMENT` 按 CODE 填写；没有正式 CODE但源文字是明确
  名称时，`NOM_BATIMENT` 保留源名称；
- 数字源文字同时写 `NUMERO_VOIE`；没有证据的建筑类型、楼层、客户类型、状态等
  保持空值；
- 唯一区域且区域唯一匹配 FAT/BOITE 时写 `BPE_CODE`；否则不写，并生成关系复核项；
- 自动接受状态必须写为算法候选，不能标记为人工核实。

重复源 HANDLE 不得重复生成 IMB；重复业务文字不得通过追加隐藏序号伪造唯一性。

## 6. 证据路由器

路由器只读取结构证据并输出理由：

| 证据 | 策略 |
|---|---|
| IMM/建筑文字 + 可成面建筑边界 + 服务 PBO | `terminal_pbo_building` |
| Homepass 文字 + FAT 区域 + FAT/BOITE | `homepass_fat_area` |
| 两组证据同时完整 | `hybrid` |
| 均不完整 | `conservative` |

显式策略覆盖优先于自动选择，但覆盖值和来源必须进入运行报告。`hybrid` 分别运行
两个解析器，并按源 HANDLE、正式 CODE 和几何证据防止重复 IMB。

## 7. 验收门禁

- 单元测试先失败再实现，覆盖闭合区、开放区、唯一完整匹配、第二套匹配、重复标签、
  非数字名称和保守回退；
- Gorontalo 回归：43 区域、682 Homepass 唯一归属、43 区域—FAT 唯一匹配、
  682 IMB；正式字段只填有来源的值；
- Morocco 回归：17 个现有 IMB、楼栋面与末端 PBO 关系保持不变；
- 八层 Shapefile/QML/QMD/QGZ、GeoPackage、review GPKG 和报告均可重新加载；
- `validate_current_deliveries.py`、完整 pytest 和 QGIS 视觉检查通过后才能宣布完成；
- 自动结果仍需与人工 ground truth 分开陈述。
