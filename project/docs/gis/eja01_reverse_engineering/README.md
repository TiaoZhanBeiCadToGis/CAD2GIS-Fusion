# EJA01 逆向工程知识包

本目录是对 GIS 组参考资料的二次加工成果，目标是让开发人员可以直接理解并使用“场勘 → 完整设计 → 光纤交付”的证据链。源资料只读，所有冲突保持原样，不在本知识包内自动修复。

## 文件职责

- `EJA01设计逻辑逆向说明.docx`：七页开发讲解稿，说明文件关系、需求到 PM/BPE/PBO/光缆/纤芯的过程、八图层边界、三个真实案例和禁止自动修复项。
- `EJA01字段来源与开发规则.xlsx`：八张可筛选工作表，集中提供资料清单、控制总数、字段来源、对象关系、真实案例、冲突、测试场景和开发规则。
- `EJA01开发基线.json`：开发与自动化测试使用的机器可读基线，包含源文件 SHA-256、控制总数、字段来源、关系、规则、冲突和真实案例。
- `EJA01测试场景.json`：12 类可控变更，包括需求变化、容量不足、断线、错误引用、重复占纤、状态冲突和设计字段泄漏。
- `README.md`：交接、重建和验收入口。

## 冻结基线

- 场勘：SITE 1、IMB 51；住宅 982、商用 36、总需求 1018。
- 完整设计：SITE 3、BOITE 118、PTECH 141、IMB 51、CABLE 120、INFRASTRUCTURE 193、ZPM 2、ZNRO 1。
- 服务区：ZPM 需求 536 与 482，合计 1018。
- 光纤交付：盒计划 PBO 合计 998；Routes_Optiques 中 ABONNE 合计 984。

1018、998、984 是三套不同来源的真实控制数，不允许为了“对齐”而覆盖任一来源。

## 已保留的关键冲突

1. `PBO-JAD-MAR-0046`、`PBO-JAD-MAR-0052` 在完整设计中存在，但在 Plans_de_Boite 中缺失。
2. 六个 PBO 的盒计划容量与逐纤 ABONNE 数不同：0031、0032、0036、0054、0088 为 14 对 12；0062 为 16 对 12。
3. PBO0046、PBO0052 属于 PM1，但对应接入光缆 `REF_PM` 为 PM2。
4. `BPE-JAD-MAR-1007` 的 GIS `NB_SPLICES=38`，盒计划中 `EPISSURE` 单元格为 96，二者不可直接等同。
5. 两份完整设计副本的 ZPM PM 引用字段分别为 `REF_SRO` 与 `REF_PM`。
6. `CABLE_AMON` 与正式 `CABLE.CODE` 使用不同命名体系，当前资料不足以只靠字符串完成映射。

## 证据状态的开发含义

- `SOURCE_FACT`：直接来自指定文件；必须保留文件、图层/工作表、对象和字段。
- `DETERMINISTIC_DERIVATION`：输入和规则固定时可复算；必须保存规则、参数、距离或聚合明细。
- `REVIEWED_RULE`：已审阅的工程约束；可用于校验，但要支持版本化。
- `HYPOTHESIS`：合理解释但缺少正式规范；不能作为自动修复依据。
- `CONFLICT`：多个证据不一致；并存展示并进入人工审查。
- `UNRESOLVED`：无法建立可靠对应；保留空值、原因和待补资料。

## 开发使用顺序

1. 从 `EJA01开发基线.json` 读取对象、字段来源和证据状态。
2. 用 IMB-PBO 独立关联表表达 1:N；不要以 `IMB.BPE_CODE` 作为唯一关系。
3. 八大 GIS 图层只承载空间对象和汇总属性；端口、托盘、束管、纤芯、熔接放在 `RACK_PORT`、`FIBRE_ROUTE`、`SPLICE` 等关联表。
4. 发布候选方案前检查主键、端点、承载设施、连通性、PM 一致性、容量、重复占纤和互斥状态。
5. 使用 `EJA01测试场景.json` 在副本或内存对象上注入异常，不修改原始参考资料。

## 重建命令

在仓库根目录执行：

```powershell
project/.venv/Scripts/python.exe project/scripts/build_eja01_knowledge_json.py "D:\挑战杯\2026年挑战杯\人工标注\GIS组提交成果\GIS组逆向工程参考" project/docs/gis/eja01_reverse_engineering
```

工作簿使用 Codex 工作区自带 Node 与 Artifact Tool 生成；文档使用工作区自带 Python 与 `python-docx` 生成。对应入口为：

```text
project/scripts/build_eja01_knowledge_workbook.mjs
project/scripts/build_eja01_reverse_engineering_docx.py
```

## 验收命令

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q
project/.venv/Scripts/python.exe project/scripts/validate_eja01_knowledge_package.py "D:\挑战杯\2026年挑战杯\人工标注\GIS组提交成果\GIS组逆向工程参考" project/docs/gis/eja01_reverse_engineering
```

校验器会核对源文件指纹、控制总数、JSON 架构、证据状态、规则 ID、冲突、真实案例、工作簿结构和 DOCX 内容。任何失败都应先查明原因，不能通过改写源值让校验“变绿”。

## 2026-10-11 验收记录

- EJA01 专项测试：13 通过。
- 独立知识包校验：7 类检查全部通过。
- 全仓库测试（项目内 `--basetemp`）：2132 通过、3 跳过、10 失败。

全仓库的 10 个失败与本知识包无文件交集：3 个测试内 `git init` 受全局 Git 配置读取权限影响；1 个 PowerShell 脚本测试受控制台编码影响；1 个既有输入包历史清单的文件指纹/大小不符；其余 5 个为既有 Gorontalo 项目事实未激活。首次使用系统临时目录运行时另有 677 个 `tmp_path` 权限错误，改用项目内临时目录后均消失。EJA01 专项测试和独立校验均未出现失败。
