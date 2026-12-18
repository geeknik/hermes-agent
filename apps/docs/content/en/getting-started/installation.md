---
sidebar_position: 2
title: "Installation"
seo_title: "Install Hermes Agent | geeknik fork"
description: "Install geeknik/hermes-agent from source on Linux, macOS, WSL2 or Windows and track the fork's main branch."
---

# Installation

## Quick Install

Use the source installer for your platform. Download and inspect the script
before running it. Set `HERMES_REPO_URL` even when downloading from this fork.
The scripts otherwise default to the upstream repository. Rerunning them
can change an existing checkout's origin. Back up local changes first.

### Without Hermes Desktop

#### Linux / macOS / WSL2

```bash
curl -fSL https://raw.githubusercontent.com/geeknik/hermes-agent/main/scripts/install.sh -o hermes-fork-install.sh
HERMES_REPO_URL=https://github.com/geeknik/hermes-agent.git bash hermes-fork-install.sh --channel main
```

#### Windows (native)

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/geeknik/hermes-agent/main/scripts/install.ps1 -OutFile hermes-fork-install.ps1
$env:HERMES_REPO_URL = 'https://github.com/geeknik/hermes-agent.git'
.\hermes-fork-install.ps1 -Channel main
```

Open a new terminal and run `hermes doctor` to check the install. The
[quickstart](./quickstart.mdx) covers model selection and your first session.

### Desktop packages on macOS, Windows, and Linux

Prebuilt upstream packages follow their own update channels. For a desktop
built from this fork, use the source installer's optional desktop stage below.
See [platform support](./platform-support.md) and the
[desktop build guide](https://github.com/geeknik/hermes-agent/blob/main/apps/desktop/BUILDING.md).

### Android / Termux

The upstream [Termux APT package](./termux.md) on aarch64 Android devices follows its own package source.
Configure its signed repository before running `pkg install hermes-agent`.
The desktop/server scripts are not the Termux installation path.

### What the source installer does

The scripts clone the source, bootstrap uv, and delegate dependency preparation
to PM. PM provides pinned Python, Node.js, npm, pnpm, ripgrep, and FFmpeg. The source
installation selects the `all` Python extra, not every optional extra.
PM also installs the browser and computer-use tools by default: a pinned
Chromium (Chrome for Testing) that Hermes launches for local browsing, and
`cua-driver` (the computer-use driver, on macOS, Windows and glibc Linux). If a
download fails, the install still completes and prints the command to retry.
The browser driver behind `browser_exec` (browser-harness, the engine of the
Browser Use CLI) is a regular Python dependency, so every install, the Desktop
app included, already has it. Where PM has no Chromium build (Android/Termux,
musl Linux), Hermes uses a system `chromium` on `PATH` instead.
Other optional tools use their feature-specific installation paths.

These commands select the fork's `main` branch. Check the repository and
channel shown by [hermes update](./updating.md) before accepting changes.

To leave the browser tools out, pass `--skip-browser` on POSIX or `-SkipBrowser`
on Windows; for the computer-use driver, `--skip-computer-use` /
`-SkipComputerUse`. Hermes remembers these choices: later installs and
`hermes update` do not add them back. Run `hermes pm install chromium` or
`hermes pm install cua-driver` to install them and undo the choice.

The scripts create a launcher and prepare the data directory. Interactive runs
also invoke setup and gateway configuration. `--non-interactive` on POSIX, or
`-NonInteractive` on Windows, skips stages that need input. The optional
`--include-desktop` / `-IncludeDesktop` stage builds the desktop from source.

To decide about the background gateway service up front, pass
`--install-gateway-service` / `-InstallGatewayService` or
`--no-gateway-service` / `-NoGatewayService`; both work with
`--non-interactive`. The first runs
`hermes gateway install --if-missing --start-on-login --no-start-now`: the
gateway is set to start at your next login (or with `hermes gateway start`),
but the installer does not start it. A host with no service manager (a
container, Termux) prints a warning and the install still succeeds. The second
records that you do not want the service and installs nothing.

On a terminal the scripts show one status line per step and write the output
of git, uv and the builds to `logs/install.log` under the Hermes data
directory; a failed step prints its last lines and the log path. CI (`CI` or
`GITHUB_ACTIONS` set), redirected output, `--verbose` / `-Verbose` or
`HERMES_INSTALL_VERBOSE=1` stream everything instead.

#### Install layout

| Method | Code | CLI entry point | Default user data |
|---|---|---|---|
| POSIX source script | `~/.hermes/hermes-agent/` | `~/.local/bin/hermes` wrapper | `~/.hermes/` |
| Windows source script | `%LOCALAPPDATA%\hermes\hermes-agent\` | `%LOCALAPPDATA%\hermes\bin\` | `%LOCALAPPDATA%\hermes\` |
| Desktop bundle (macOS / Windows) | Inside the installed app package | Packaged launchers; Windows execution aliases | Platform default Hermes data directory |
| Linux AppImage bundle | `agent-payload` unpacked on each build's first FUSE-mounted launch into `$XDG_DATA_HOME/hermes/bundles/<version>-<commit>-<build time>/` (default `~/.local/share/hermes/bundles/`); an extracted AppImage runs it in place | Symlinks in `~/.local/bin/`: `hermes` (stable), `hermes-canary` (canary), `hermes-<short-sha>` (local and other commit builds) | `~/.hermes/` |
| Docker | `/opt/hermes/` | Image entrypoint and `hermes` shim | Mounted `/opt/data/` |
| Termux APT | `$PREFIX/lib/hermes-agent/` | Symlinks in `$PREFIX/bin/` | `~/.hermes/` |

`HERMES_HOME` selects user data. The POSIX script's `--dir` selects its source
checkout independently. Windows provides `-HermesHome` and `-InstallDir`.
Running the POSIX script as root does not select an automatic FHS layout:
it uses root's home unless you provide an explicit source path.

PM's tool store and per-install Python generations have separate lifetimes.
See [Package management](../reference/package-management.md) for their locations.
Do not remove the data root to repair an application installation.

### After Installation

Open a new terminal, then run `hermes model` to choose a provider and
`hermes` to start a conversation. Use `hermes tools` to configure tools or
`hermes gateway setup` for messaging.

:::tip[Already running Hermes on another machine?]
You don't need to rebuild your setup from scratch. Restore a full backup with `hermes import` (see [Exporting Hermes to another machine](../reference/faq.md#exporting-hermes-to-another-machine)), or bring over a single agent with `hermes profile import` (see [Moving a single agent to another machine](../reference/faq.md#moving-a-single-profile-to-another-machine)). Note that an agent export excludes credentials by design, so an export alone is not a full backup — [`hermes backup` vs `hermes profile export`](../reference/faq.md#hermes-backup-vs-hermes-profile-export) explains which to use.
:::

---

## Prerequisites

For the POSIX source script, provide Git, curl, tar, and SHA-256 utilities.
Windows can bootstrap its pinned Git for Windows archive when Git is absent.
The script always downloads its verified uv pin; a uv already on your PATH is never used.

Current first-party installations run on **Python 3.14**. The broader
`>=3.11,<3.15` range in `pyproject.toml` lets older Python installations
run the updater before PM switches them to 3.14; it does not promise current
runtime support on 3.11–3.13. PM selects the managed tool versions from
`pm/lock.json`; it does not adopt arbitrary system Node versions as the
installed runtime.

Source builds can require a native compiler and platform development libraries.
Building Electron from source adds Node native-module requirements. These
build prerequisites do not apply to installing a complete desktop package.
Linux Chromium also requires system libraries supplied by the distribution.

On glibc Linux, the managed Node.js links `libatomic.so.1`, which minimal
Debian, Ubuntu and RHEL-family images do not ship. When the library is
missing, the installer and `hermes update` install the distro package
(`libatomic1` on apt and zypper, `libatomic` on dnf/yum and apk, `gcc-libs`
on pacman). They run the package manager directly as root, or as
`sudo -n` otherwise. An interactive run asks for your sudo password once,
before installing dependencies. `--non-interactive` runs never prompt. If
the install cannot run, the error names the exact command for the package
manager it found.

:::tip[Nix users]
Nix is **no longer an explicitly supported install path** (best-effort only). If you already use Nix (on NixOS, macOS, or Linux), there's a dedicated setup path with a Nix flake, declarative NixOS module, and optional container mode. See the **[Nix & NixOS Setup](./nix-setup.md)** guide.
:::

---

## Manual / Developer Installation

For a source checkout, start with the
[PM developer workflow](../reference/package-management.md#developer-workflow).
It covers activation, daily commands, dependency refresh, and current bootstrap limits.
[Development Setup](../developer-guide/contributing.md#development-setup) covers the separate test environment and checks.

---

## Non-Sudo / System Service User Installs

Run the source installer as the intended service user. Its home, tool store,
configuration, and launcher must belong to that user.

1. As an administrator, install the source-build prerequisites and any Linux
   libraries Chromium needs (only if the service will browse locally).
2. As the service user, run the regular installer:

   ```bash
   curl -fSL https://raw.githubusercontent.com/geeknik/hermes-agent/main/scripts/install.sh -o hermes-fork-install.sh
   HERMES_REPO_URL=https://github.com/geeknik/hermes-agent.git bash hermes-fork-install.sh --channel main
   ```

3. Add the actual launcher directory to the service user's shell environment:

   ```bash
   export PATH="$HOME/.local/bin:$PATH"
   ```

4. Run `hermes doctor` from that account. Use the installed wrapper, not a
   hardcoded `venv/bin/hermes` path.
5. For a Linux user service that must survive logout, `hermes gateway install` tries non-root `loginctl enable-linger` automatically first. If your system denies non-root lingering, enable it once as an administrator:

   ```bash
   sudo loginctl enable-linger SERVICE_USER
   ```

The current source installer does not run Playwright's `--with-deps` step.
Apart from Node.js's `libatomic` (see Prerequisites), it does not install
system packages. PM manages tool binaries; the administrator supplies system
libraries. A service user without sudo gets the exact `libatomic` command to
ask an administrator to run. See
[Browser automation](../user-guide/features/browser.md) and
[Messaging Gateway](../user-guide/messaging/index.md).

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `hermes: command not found` | Reload your shell (`source ~/.bashrc`) or check PATH |
| `API key not set` | Run `hermes model` to configure your provider, or `hermes config set OPENROUTER_API_KEY your_key` |
| Missing config after update | Run `hermes config check` then `hermes config migrate` |

For more diagnostics, run `hermes doctor` — it will tell you exactly what's missing and how to fix it.

### Symlinked home directories and external storage

Hermes supports a symlinked `HERMES_HOME` and symlinked home subdirectories,
including `hooks`, `skills`, `sessions`, and `logs`. During home initialization,
existing directory links are preserved, and permissions on linked directories
(and descendants such as `logs/curator`) are left to their owner.

If a link target is missing, inaccessible, or not a directory, initialization
stops with a storage error naming the path and link target. Hermes does **not**
replace the link or create its missing target: doing so could write data onto
the local disk while an external or NAS volume is unmounted. Check the reported
link, restore the mount or correct its target, and verify access permissions
before retrying. For a deliberately new dotfiles target, create it yourself only
after confirming the intended storage is available.

`hermes doctor` reports these failures as storage problems, not invalid YAML.
Keep your existing `config.yaml`; running `hermes setup` is not the repair for an
unavailable directory. This is a directory-availability check, not a mount monitor:
an existing directory cannot establish that the intended volume is mounted.

## Install method auto-detection

The update owner depends on the running installation, not only its data home.
Source checkouts use the managed Git update path. Desktop bundles, Docker,
Nix, and Termux packages retain their package owner's update mechanism.
`hermes doctor` reports installation provenance. See
[Updating & Uninstalling](./updating.md) before changing package-owned files.
