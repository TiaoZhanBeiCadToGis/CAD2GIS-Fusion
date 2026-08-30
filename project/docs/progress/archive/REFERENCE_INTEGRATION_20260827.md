# CAD2GIS-Fusion-main 规则整合与泛化边界（2026-08-28）

## 结论

本次只吸收 `CAD2GIS-Fusion-main@c2709436d180c3a35e409a7e398b820e090dd4cf`
中可由 CAD 源证据复现的规则，不复制面向某一文件的交付脚本。通用引擎中不存在
AGA/印尼文件名、项目编号、固定 HANDLE 或固定图例坐标分支；已知图纸的人工确认
集中在显式加载的语义 profile 中，未知图纸默认不会继承。

## 通用规则

1. **图例自动识别。** `legend_recognizer.detect_legend_regions` 先从原图寻找高图层
   多样性符号簇，预处理器只消费其 bbox，不保存样图坐标。
2. **源几何接触优先。** PBO 原始块边界与源 CABLE 的真实接触是第一证据；命名
   TOPOLOGY 视口只用于同证据候选的消歧或无接触时的回退，不能提前否决物理接触。
3. **IMB 服务面解析。** `building_service_resolver.py` 以建筑边界、接入光缆和该面
   最后一个服务 BOITE 共同建立 IMB；原始 `IMM` 保存在 `ORIGINAL_ID`，标准 CODE
   单独生成。
4. **根节点采用对象级门禁。** `rooted_network_delivery.py` 只有在唯一设备同时具备
   源 footprint、足够多源端口和端口接触证据时才允许 BOITE→SITE。SITE 的显示点
   不代替源 footprint；多叉树归属与 IMB 服务面仍从 footprint 出发。
5. **不虚构 PM。** FDT 提升为 SITE 不等于已证明 `TYPE=PM`。没有明确 PM 证据时，
   BOITE/CABLE 不写 `REF_PM`。
6. **DMPH 父树独立保留。** 印尼 TOPOLOGY 视口中重复显示同一模型 HANDLE 时，先按
   DMPH 父级切树，再由源接触和几何微调；不会因另一张图纸启用了根 SITE 模式而变化。

## 配置边界

- `project/config/default_config.yaml`：只放跨图纸规则和阈值，不含项目 HANDLE、
  项目 CODE 或默认 FDT→SITE。
- `project/config/semantic_profiles/aga_alb_tr2.yaml`：仅保存该图已确认的根门禁、
  项目码、包覆关系及人工复核对象。调用者必须用 `--semantic-profile` 显式加载。
- `project/config/semantic_profiles/gorontalo_dmph.yaml`：只提供该已验证交付的项目
  区码；DMPH 父树规则仍位于通用引擎，不复制到样图脚本。
- 新图纸若没有等价证据，不创建 profile 也能运行；结果保留 NULL/REVIEW，而不是
  继承样图答案。

## 资料治理

`project/scripts/audit_gis_intake.py` 继续按 SHA-256 对 `work/` 与规范资料目录去重；
`project/config/gis_intake_promotions.json` 只允许经审核且源/旧版哈希都匹配的晋升。
资料存在不等于业务规则已确认。

## 运行方式

通用未知图纸：

```powershell
python project/scripts/build_template_delivery.py <input.dwg> <output-dir> --profile auto
```

加载已确认的图纸级证据：

```powershell
python project/scripts/build_template_delivery.py `
  <input.dwg> <output-dir> `
  --profile morocco `
  --semantic-profile project/config/semantic_profiles/aga_alb_tr2.yaml
```

完整回归：

```powershell
python -m pytest project/tests -q
python project/scripts/validate_current_deliveries.py
```

任何新规则都必须先证明其来源范围，再决定进入全局配置还是单图 profile；不得把
自动接受率当人工准确率，也不得补造标识、容量、CRS 或区域边界。
