# 文档索引

> 本索引区分当前产品事实、统一路线、专项研究、实施计划和历史调研。对外能力以根 README、使用指南、当前架构和交付验证为准；未来方向以统一路线图为准。

## 当前产品与操作

- [使用指南](USER_GUIDE.md)：当前网站、插件、智能审查、拓扑复核和试验性辅助设计的实际操作。
- [本机 MCP 接入](MCP_LOCAL_GUIDE.md)：新开发分支的九工具 stdio 服务、任务证据与无模型验收；尚未并入发行 ZIP。
- [架构与数据边界](ARCHITECTURE.md)：当前已经实现的共享核心、证据、工作区、版本和只读光纤拓扑边界。
- [方法论](METHODOLOGY.md)：证据等级、区域策略、字段依赖、拓扑和质量门。
- [Profile规则](PROFILE_RULES.md)：通用核心、图纸族规则和项目事实的加载边界。
- [交付验证](RELEASE.md)：当前发行和交付的实测范围。
- [发布指南](PUBLISH.md)：发行包重建与分支发布流程。

## 当前统一方向

- [FiberWeave统一产品与研发路线](architecture/FiberWeave统一产品与研发路线_20260929.md)：唯一主路线图；定义P0—P11阶段、当前成熟度、依赖、验收门和文档治理。
- [四套摩洛哥FTTH场勘与完整设计逆向研究](architecture/四套摩洛哥FTTH场勘与完整设计逆向研究_20260929.md)：Plan、EJA02、HCA02、HCA03的源数据事实、推导规则、场勘场景和评估指标。

## 评测基准与测试场景

- [赛题一场勘逆向基准](architecture/赛题一场勘逆向基准说明.md)：设计前输入、隐藏真值、反泄漏和评测边界。
- [摩洛哥与印尼场勘测试数据](architecture/摩洛哥与印尼场勘测试数据说明.md)：当前已经生成的AGA和Gorontalo最小、复用和冲突场景。
- `superpowers/specs/`：已经冻结的专项设计规格。
- `superpowers/plans/`：对应专项的可执行实施计划，不承担产品总路线职责。

## 调研与方向演进

下列调研文件可能只存在于较新的工作区或待合入文档分支。它们是重要研究依据，但产品定位和优先级应以统一路线图为准：

- `architecture/通信基建CAD2GIS公开调研与系统优化建议_20260918.md`：多源证据融合和数据治理研究；
- `architecture/通信CAD2GIS相关研究与开源项目成熟度调研_20260919.md`：FiberQ、OFDS、Qonnectra及商业平台成熟度研究；
- `architecture/光纤智能设计三类竞品对标与FiberWeave融合路线_20260928.md`：FiberQ、IQGeo/Comsof和Bentley竞品对标及目标架构研究。

这些研究文档中的公开事实和差距分析继续有效；如果其产品定位、实施阶段或完成度描述与统一路线图冲突，以统一路线图为准。

## 资料位置

字段字典与设计测量模板位于 `../data/reference/`，规范检索源文件位于 `../config/knowledge/sources/`。原始竞赛和外部工程资料不应复制进文档目录；文档只记录来源位置、哈希、证据等级和使用边界。

## 多源证据实现入口

- `config/engineering_evidence/`：摩洛哥模板、赛题三规范和PushPK原生资料的可移植证据目录；
- `config/engineering_rules/research/`：摩洛哥观察规则与跨国通用派生原则；
- `config/engineering_rules/reference/`：不会进入运行设计的运营商参考规则；
- `docs/superpowers/specs/2026-09-29-multisource-evidence-research-rules-design.md`：权限、证据、晋级和安全边界；
- `docs/superpowers/plans/2026-09-29-multisource-evidence-research-rules.md`：逐步实施和验证记录。
