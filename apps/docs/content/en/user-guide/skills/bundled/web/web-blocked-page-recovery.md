---
title: "Blocked Page Recovery — Use when a fetch fails: 403/429, paywall, WAF, bot wall"
sidebar_label: "Blocked Page Recovery"
description: "Use when a fetch fails: 403/429, paywall, WAF, bot wall"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Blocked Page Recovery

Use when a fetch fails: 403/429, paywall, WAF, bot wall.

## Skill metadata

| | |
|---|---|
| Source | Bundled (installed by default) |
| Path | `skills/web/blocked-page-recovery` |
| Version | `2.0.0` |
| Author | Hermes Agent |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `Research`, `Archives`, `Wayback`, `Public`, `Fallback` |
| Related skills | [`grounded-citations`](../../bundled/research/research-grounded-citations.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# Blocked-Page Recovery

## Before you start

Use recovery only for public material you have permission to access and share.
Respect access controls, publisher terms and rate limits. Never use an archive
or a renderer to circumvent a paywall, login, bot challenge or access denial.
Prefer a public source linked by the publisher, such as a documented API or feed.
If access is restricted, stop and ask for an authorized copy.

**The entire URL goes to third parties.** Check the host and every path segment
before putting a URL in a command. Never submit internal sites, signed links,
invitation codes, private document identifiers, credentials or personal data.
A publicly resolving host can still serve a private link. If unsure, stop.

## Recover a public page

Use `--public-url` only after confirming the entire URL may be shared with
Wayback Machine, archive.today mirrors and Jina Reader. The script tries those
services in order, skipping Jina unless `JINA_API_KEY` is configured.

```bash
python3 scripts/recover_page.py --public-url "https://example.com/article" --json
```

Without confirmation the script exits with status 2 before DNS lookup.
It accepts only HTTP(S) links with a dotted ASCII domain and a simple path.
It rejects user information, IP literals, ports, query strings, fragments,
percent escapes, failed lookups and any nonpublic DNS answer. If refused,
obtain a public canonical link from the publisher. Never strip parameters
and assume the result identifies the same page.

The script skips unsuccessful HTTP responses, including 429, and checks
candidate bodies. If no usable copy is found, report that limitation.

## Provenance discipline (non-negotiable)

Every recovered copy carries a provenance you MUST preserve when citing:

| Route | Provenance | How to cite |
|-------|-----------|-------------|
| Wayback / archive.today | `snapshot` | Cite WITH the snapshot date: "as archived 2026-08-06". Never present a snapshot as the live page — it may be stale. |
| Jina Reader | `live` | Server-side re-render of the live page; cite normally. |
| Live fetch / browser | `live` | Cite normally. |

If the user needs *current* data (prices, availability, breaking news), a
snapshot is context, not an answer — say so explicitly and note its age.

## Check the recovered content

Verify the title and expected text before citing a result. The script uses
size, redirect and title checks to filter common error pages.

- **Google Cache is dead** (since mid-2024). `webcache.googleusercontent.com`
  returns 200 + tens of KB, but it's a Google Search interstitial with a JS
  redirect, not a cache. Never use it.
- **AMP caches** (`*.cdn.ampproject.org`) mostly return a ~300-byte
  `<title>Redirecting</title>` meta-refresh stub pointing back at the
  original (blocked) URL. Treating that as success creates a fetch loop.
- **Rate-limit bodies**: archive.today 429 pages are multi-KB HTML. Check for
  the target's actual content (title words, expected strings), not just size.

Detection heuristics the script applies: body under a per-route byte floor;
meta-refresh/JS-redirect stubs whose target is the original host; interstitial
titles ("Just a moment", "Redirecting", "Google Search", "Attention Required").

## Proxy relays: don't

Generic "web proxy" relays are man-in-the-middle by construction. Never send
cookies or Authorization headers through one, and don't use them for anything
the user will rely on — provenance is unverifiable. Prefer archives, which at
least timestamp their copies.
