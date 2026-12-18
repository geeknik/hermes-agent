---
title: Official Domains & Phishing Safety
description: How to verify you are using genuine Hermes Agent resources, and how to spot impersonation scams.
---

# Official Domains & Phishing Safety

Check the publisher as well as the domain before downloading an installer or entering credentials. This documentation covers the independent [geeknik/hermes-agent fork](https://github.com/geeknik/hermes-agent). Nous Research maintains the [upstream project](https://github.com/NousResearch/hermes-agent).

## Official sources

For this fork, verify the exact GitHub owner and repository, `geeknik/hermes-agent`. The installer files live under `https://raw.githubusercontent.com/geeknik/hermes-agent/main/scripts/`. Anyone can publish files on GitHub under a different owner.

The following addresses belong to the **upstream distribution and services**. An upstream download can be genuine and still install a different build.

| Address | What it is |
|---|---|
| [hermesagent.com](https://hermesagent.com/) | The Hermes website: documentation, Desktop downloads, and the `install.sh` / `install.ps1` installers. The docs moved here from `hermes-agent.nousresearch.com` in December 2026 |
| [hermes-agent.nousresearch.com](https://hermes-agent.nousresearch.com/) | The previous address. Its website, documentation, and Desktop pages now redirect to `hermesagent.com`, and it still serves the `install.sh` / `install.ps1` installers |
| `hermes-assets.nousresearch.com` | Release artifacts: Desktop packages and updates, the Termux APT repository, installer mirrors |
| [portal.nousresearch.com](https://portal.nousresearch.com/) | Nous Portal: account sign-in, subscriptions, billing |
| `inference-api.nousresearch.com` | The Nous inference API Hermes calls when you use the Nous provider (no web page) |
| [nousresearch.com](https://nousresearch.com/) | Nous Research website |

The [upstream Docker image](https://hub.docker.com/r/nousresearch/hermes-agent) and [Termux package](./termux.md) follow their own release channels.

## Installing from an official source

Use the [fork installation guide](./installation.md) to download and inspect the script. Set `HERMES_REPO_URL` to `https://github.com/geeknik/hermes-agent.git` and select the `main` channel. Check the origin and channel again when [updating](./updating.md).

## Not official

- **Lookalike domains or account names.** Read the full hostname. For example, `hermesagent.com.example.net` belongs to `example.net`. Copied branding and links to legitimate documentation do not authenticate a download.
- **Cryptocurrency offers.** Treat token sales, airdrops and requests to connect a wallet as suspicious.
- **Mass mentions and unsolicited messages.** Watch for shortened links or offers of account credits, hosted products and partnerships.

## If you receive a suspicious message

1. Avoid the links and attachments. Never send credentials or recovery codes in a reply.
2. Open the known repository or service directly and compare the host, owner and path.
3. Report the account to the platform. On GitHub, use **Report abuse** on the profile.
4. For a suspected vulnerability in this fork, follow the [security reporting policy](https://github.com/geeknik/hermes-agent/blob/main/SECURITY.md). Keep credentials and private logs out of public issues.
