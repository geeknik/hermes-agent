# Hermes Agent · geeknik 分支

Hermes Agent 是一款可在终端和即时通信平台上使用的 AI 助手。这个分支支持审核记忆变更、维护技能库和评估编程会话的效果。

## 快速安装

请按[本分支的安装指南](README.md#install-this-fork)操作。运行安装脚本时，将 `HERMES_REPO_URL` 设为 `https://github.com/geeknik/hermes-agent.git`，并指定 `main` 更新通道。省略仓库地址可能会安装上游版本。

## 快速入门

1. 运行 `hermes doctor` 检查安装情况。
2. 运行 `hermes model` 选择服务商和模型。本分支未包含 Google 模型插件，因此无法通过该插件使用 Connect with Gemini 或直接用 Gemini API 密钥连接。
3. 运行 `hermes` 开始对话。在本地会话中输入 `/attention` 查看待处理事项。

## 日常维护

- 批准记忆变更前，用 `/memory pending` 查看提议的修改。
- 在终端运行 `hermes curator status` 查看技能维护状态。运行 `hermes curator adopt --all-unmanaged --dry-run` 预览哪些本地技能可纳入自动维护。
- 如果已启用[编程经验记录插件](plugins/experience_ledger/README.md)，可运行 `hermes improve weekly` 对比最近两个七天周期的数据。提醒本身不会启动付费测试。
- 运行 `hermes update` 时，确认更新来源为 `geeknik/hermes-agent`，更新通道为 `main`。

## 文档

[终端命令](apps/docs/content/en/reference/cli-commands.md) · [对话命令](apps/docs/content/en/reference/slash-commands.md) · [报告问题](https://github.com/geeknik/hermes-agent/issues)

## 许可证

本分支基于 [Nous Research 的 Hermes Agent](https://github.com/NousResearch/hermes-agent)。详见 [MIT 许可证和第三方凭据声明](LICENSE)。
