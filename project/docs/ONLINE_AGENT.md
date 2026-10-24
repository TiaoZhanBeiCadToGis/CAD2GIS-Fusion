# 在线 Agent 部署

网页的转换语义辅助、问题分析、设计建议共用连接。右上角 **Agent settings → Connect an API** 可填写 Base URL、API key 和模型，读取列表后点 **Test & use connection**。测试成功后即供三个流程使用；也可直接使用部署方配置，无需安装模型。

用户填写的密钥只在服务端进程内存保留最多 8 小时，浏览器仅保存本标签页的不透明连接引用。关闭设置会清除尚未提交的输入密钥，断开连接或服务重启后会清除服务端会话。过期连接明确报错，不会悄悄改用另一服务。部署方密钥放在进程环境或受保护的服务端环境文件中，不写入 Git 或交付包。

部署方设置 `FIBERWEAVE_AGENT_BASE_URL`、`FIBERWEAVE_AGENT_API_KEY`、`FIBERWEAVE_AGENT_MODEL`，然后重启 API。未配置时页面显示服务配置缺失，规则转换仍可使用。

Qwen 可使用百炼的 OpenAI 兼容接口，例如北京地域 `https://dashscope.aliyuncs.com/compatible-mode/v1`，模型可选择 `qwen3-235b-a22b-instruct-2507`；地域、权限与模型名称以部署账户为准。[官方模型文档](https://help.aliyun.com/zh/model-studio/qwen3-235b-a22b-instruct-2507)。Qwen 适配已做传输测试，本机未配置 Qwen 凭据，未进行 Qwen 真实推理验收。

本机已有 DeepSeek 会话且得到用户授权时，可运行：

```powershell
.\Start-FiberWeave.ps1 -UseDeepSeekSession
```

启动器默认检查在线服务配置；加 `-RequireAI` 会进行一次真实推理检查。网页“测试在线服务”也会实际调用。已运行的 API 需重启才能读取新环境配置；启动器不会终止正在运行的任务。

2026-10-24 验收使用请求名称 `deepseek-chat`，服务实际返回 `deepseek-flash`。界面和审计记录保留实际响应名称。模型用于解释问题、引用证据、提出设计意图；硬约束不通过的方案不能发布。
