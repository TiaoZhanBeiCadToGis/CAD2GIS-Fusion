# 测试目录

建议结构：

- `unit/`：契约、规则、文字解析、校验器单元测试；
- `integration/`：DXF→IR→FTTH→GPKG 端到端测试；
- `golden/`：小型脱敏 DXF 与人工 Ground Truth；
- `regression/`：每周错误分析沉淀的失败样本。

同一项目来源的数据不得同时进入开发集和冻结测试集。
