---
sidebar_position: 16
title: "Hermes Agent with Gemini"
description: "Use Gemini models through another provider and migrate profiles that depend on the disabled Google chat plugin."
---

# Hermes Agent with Gemini

The geeknik fork disables the official `google` plugin because it retrieves upstream Google OAuth client credentials. The [license and credential notice](https://github.com/geeknik/hermes-agent/blob/main/LICENSE) explains the restriction. The same plugin supplies both Connect with Gemini and direct Gemini API key access. Neither is available for chat in this fork.

## Choose an Authentication Path

Run `hermes model` in the profile you want to configure. Choose a provider you have access to, then select a Gemini model from that provider's current list.

- **OpenRouter** uses an OpenRouter account and API key. Check the model's pricing and data policy before sending project files.
- **[Google Vertex AI](./google-vertex.md)** uses a Google Cloud project with service account credentials or Application Default Credentials. Vertex has its own permissions and billing.

Model IDs are specific to each provider. A model ID beginning with `google/` can belong to another provider's catalog. A Gemini tool such as text-to-speech can also use its own API key independently of the chat provider.

## Switching Models Mid-Session

Use `/model` to choose from configured providers. If you are migrating an existing profile, also check its saved defaults.

## Diagnostics

1. Run `hermes model` to replace the old chat provider. Check [fallback providers](../user-guide/features/fallback-providers.md) and [auxiliary settings](../user-guide/configuration.mdx) for explicit `gemini` or `google-ai-ultra` overrides.
2. Start a fresh chat in that profile and verify the selected provider and model before resuming work.
3. If a separate gateway uses a different profile, check that profile too.

## Troubleshooting

A warning that Hermes refused to load the removed `google` plugin is expected on some migrated installations. Adding a Gemini API key or repeating the sign-in flow cannot enable this plugin. Use credentials issued for the provider you selected.

## Related

- [AI Providers](../integrations/providers.md)
- [Google Vertex AI](./google-vertex.md) — Gemini via Google Cloud service accounts or ADC
- [Configuration](../user-guide/configuration.mdx)
- [Fallback Providers](../user-guide/features/fallback-providers.md)
- [AWS Bedrock](./aws-bedrock.md) — native cloud-provider integration using AWS credentials
