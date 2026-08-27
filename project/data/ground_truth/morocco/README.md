# Morocco Ground Truth

`v1` 由 GIS 组二次校对锁定表 `摩洛哥锁定样本_最终（二次校对）.xlsx` 编译：28 个逐对象确认记录进入阻断门禁；2 个业务对象和 2 个候选因 `IS_CORRECT=2` 保留在原表、不进入真值。

特殊裁决：HANDLE `10070803` 按最新项目标准由旧 BOITE/FDT 结论覆盖为 SITE，标准 CODE 为 `AGA-ALB-TR2`；覆盖来源保存在 `config/regression_ground_truth_overrides.json`，旧复核结论没有删除。

快速门禁和 DWG 完整重跑入口均为 `scripts/run_regression_suite.py`。冻结文件只能新增版本，不能覆盖 `v1`。
