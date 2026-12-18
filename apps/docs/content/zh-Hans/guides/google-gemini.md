---
sidebar_position: 16
title: "Google Gemini"
description: "在 geeknik 分支中通过其他提供商使用 Gemini，并迁移旧的聊天模型配置。"
---

# Google Gemini

本分支禁用了上游的 `google` 聊天模型插件，因为它会获取上游注册的 Google OAuth 客户端配置。有关限制，请参阅[许可证与第三方凭据声明](https://github.com/geeknik/hermes-agent/blob/main/LICENSE)。此分支不支持 Connect with Gemini 登录或使用 Gemini API 密钥直接连接聊天模型。

## 前提条件

选择能提供所需 Gemini 模型的服务。OpenRouter 使用自己的账户和密钥。Google Cloud Vertex AI 使用你的 Google Cloud 项目、服务账号或应用默认凭据。请先确认模型可用性、费用和数据处理政策。

## 快速开始

在要使用的配置文件中运行 `hermes model`，选择提供商，再从该服务的列表中选择模型。启动新会话，用不含敏感信息的简短问题验证配置。

## 配置

如果旧配置使用 `gemini`、`google-ai-ultra`、`google`、`google-gemini` 或 `google-ai-studio`，请同时检查主模型、备用提供商和辅助任务。替换旧提供商和模型，并移除该配置中旧的 AI Studio 端点。请勿把 Google API 密钥交给其他服务。

## 可用模型

不同提供商的模型列表和标识可能不同。例如，OpenRouter 模型名称中的 `google/` 表示模型厂商，提供商仍是 `openrouter`。

## 诊断

使用 `hermes fallback check` 检查备用提供商配置。若模型不可用，请确认所选账户拥有访问权限，并核对模型标识。语音合成、语音识别等独立功能可能仍需要 `GEMINI_API_KEY` 或 `GOOGLE_API_KEY`，清理旧密钥前请先检查。

## 相关链接

- [提供商](../integrations/providers.md)
- [配置](../user-guide/configuration.mdx)
