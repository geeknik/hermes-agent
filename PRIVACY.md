# Privacy in the geeknik fork of Hermes Agent

This fork does not upload shared usage metrics to Nous Research, the fork maintainer
or a custom metrics destination. This applies to anonymous reports too. The uploader
and its retry worker have been removed. An old opt-in, a custom destination or a
pending package cannot turn them back on.

This policy covers the code in this fork. A remote gateway, another build, an installed
plugin or a program that Hermes launches can have different behavior. Check both ends
of a remote connection. Restart older clients and gateways after updating, once their
work has finished.

## What stays on the Hermes host

- Conversation history, memories, skills, local improvement records, logs and backups
  can include sensitive text, file paths and tool results. Keep the profile directory
  and its backups private. In a remote session the gateway host can be a different
  machine from your terminal.
- The optional [experience ledger](plugins/experience_ledger/README.md#reviewing-the-turn-you-just-finished)
  stores ratings locally. To match a terminal to a turn it keeps a random
  per-turn key and a digest of the session ID for up to five minutes of use.
  It retains a session group tag and offer time for 30 days to limit reminders.
  Expired records are removed on the next ledger access. The rating keys
  add no chat messages and trigger no model calls.
- Optional usage counters default to off. Check or change them with
  `hermes setup telemetry`. An existing `telemetry.shared_metrics.enabled: true`
  still enables local counters. The old `send` and `endpoint` settings are ignored.
- The [local counter store](apps/docs/content/en/developer-guide/relay-shared-metrics.md)
  can contain a stable random profile ID, platform and build details, model routes,
  token totals, timing, feature use, settings changed from defaults and error categories.
  These records can be linked across days. A setting name alone can reveal a choice.
- Turning off counters preserves existing history. To erase that history, disable
  collection, stop Hermes processes using that profile and remove only the
  `telemetry/shared_metrics/` directory inside its Hermes home. This also resets
  the counter ID. It cannot recall data sent by earlier versions or erase backups.

## What can leave the host

| Action | Recipient and data |
| --- | --- |
| Chat, background review or compaction | The configured model provider can receive prompts, instructions, conversation history, files, tool results and other context. Auxiliary models may use different providers. Automated tasks can run while you are away. |
| Using tools and integrations | Services you use, including search, browsers, remote terminals, messaging, connectors and webhooks, receive the data needed for the action. Installed plugins can make their own connections. |
| Signing in or using hosted models | The selected service can receive authentication, billing, routing, cache and session information. The fork omits voluntary Nous conversation tags and provider marketing headers. |
| Installing, checking or updating software | Git remotes, catalogs, package registries and download hosts can see requests, IP addresses, versions, branch or revision information and cache validators. Some catalog requests go to Nous Research or GitHub. |
| Operator-configured observability | Collectors can receive logs, metrics and traces. Some Relay configurations include full prompts and replies. |
| Publishing a debug summary | `hermes debug share` after confirmation, `--yes`, or `/debug upload` publishes an allowlisted summary to paste.rs with dpaste.com as fallback. Anyone with the link can read versions, configuration key names, toolset names and error counts. |

For **local diagnostics**, use `hermes debug share --local`. Review output before
sharing it. Redaction cannot remove every sensitive detail. Legacy `--nous` requests
are refused and never redirected to a public paste.

## Controls to review

- Review `monitoring.export.otlp`, `monitoring.gateway_health_export`, Relay plugin
  files and inherited `OTEL_EXPORTER_OTLP_*` variables. They operate independently
  of local counters. See [Relay data and privacy](apps/docs/content/en/integrations/nemo-relay.md#data-and-privacy).
- Background release, model catalog and plugin checks serve different purposes.
  To disable these checks, set `updates.check: false`, `model_catalog.enabled: false`
  and `plugins.auto_update_check_hours: 0` in the active profile. Disabling update
  checks can delay fixes. Explicit installs and updates still use the network.
- Hermes disables built-in usage reporting for the browser helpers, computer-use
  driver, Photon and Vercel Sandbox integrations it launches. Independently started
  processes, existing Windows logon tasks and third-party extensions need separate
  review. See [computer use](apps/docs/content/en/user-guide/features/computer-use.md).
- For a strict offline environment, use local models for primary and auxiliary work,
  review active plugins and scheduled jobs, and enforce an outbound network policy
  on every host. Application settings alone cannot constrain arbitrary tools.

Report unexpected data sharing privately through [SECURITY.md](SECURITY.md).
Please omit credentials, session identifiers, private logs and conversation text.
