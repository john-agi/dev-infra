# dev-infra

Infrastructure-as-code for the AGI Inc remote dev environment (Coder on GCP).

## Why this setup

I moved development to a persistent remote workspace so agents and heavy
builds can continue when I close and secure my laptop, while reducing heat
and battery use. I keep using Codex and Claude Code with my existing
subscriptions. GCP was convenient because the company account was already
connected; I usually keep a large VM rather than resize frequently.

See [the architecture decision memo](docs/architecture-decisions.md) for a
quick summary, current decisions, and expandable supporting detail.

## Layout

- `templates/gcp-dev/` — the Coder workspace template. One configurable N2
  VM per workspace in `southamerica-east1-a` (São Paulo), with full-root-disk
  persistence on a 2 TiB root disk and local time following the zone's region
  (`America/Sao_Paulo`). See [workspace storage](docs/workspace-storage.md)
  for usage and online expansion, and the [backup inventory](docs/workspace-backups.md)
  for retained snapshots and cleanup candidates.
  A one-shot ephemeral `restore_snapshot` parameter seeds
  the root disk from a GCE snapshot when the disk is (re)created (region
  moves, disaster recovery). Pushed with:

  ```bash
  coder templates push gcp-dev \
    --directory templates/gcp-dev \
    --variable project_id=flight-agi-443602
  ```

  Pushes keep the current `zone` variable. To move regions, use the
  [move scripts](docs/coder-server.md#moving-to-another-zone).

- `templates/gcp-dev/redroid/` — a digest-pinned local Android fleet; see
  [Redroid setup and commands](docs/redroid.md).
  For custom Android 17, first read [host protection, incident findings and
  confirmed nested-virtualization policy](docs/redroid-safety.md).
  The [sealed app baseline and recovery command](docs/redroid-baseline.md)
  preserve the twelve-app synthetic dataset independently of the workspace disk.

- `scripts/` — Mac and workspace setup helpers for USB Android devices;
  see [ADB setup and laptop migration](docs/adb.md).

A fresh workspace disk needs a few manual logins and key restores; see the
[new-disk checklist](docs/new-disk-checklist.md).

The workspace has no auto-stop: it runs until stopped manually with
`coder stop dev`. Time-limited Android runs use
`redroid-fleet run --minutes N -- COMMAND`. For unattended work,
see [workspace lifetime and sessions](docs/coder-server.md#workspace-lifetime-and-sessions).

## Deployment facts

Configuration, upgrades, and disk moves are covered in
[the Coder operations notes](docs/coder-server.md).

The template also sets up an Orca remote server on every start; see [Orca server operations](docs/orca-server.md).

- Control plane: `coder-server` VM (e2-medium) in `flight-agi-443602`,
  zone `southamerica-east1-a`, systemd service `coder`, config at
  `/etc/coder.d/coder.env`, embedded Postgres.
- Access URL: `https://coder.theagi.company` (static IP + Cloudflare DNS +
  Caddy/Let's Encrypt). The template's enabled
  [git-clone module](templates/gcp-dev/main.tf) uses Coder's GitHub external
  auth to populate workspace repositories.
- Terminal access: `coder ssh dev`, or `ssh dev.coder` after `coder config-ssh`
  ([connecting](docs/coder-server.md#connecting-to-the-workspace)).
  Tailscale is used for ADB access to local Android devices and for Orca.
- Workspace apps: terminal and file browser, with VS Code desktop and
  code-server under evaluation ([workspace tools](docs/coder-server.md#workspace-tools)).
- Every GCP resource carries the label `purpose=coder-sandbox` for cost
  filtering and cleanup.

## Cloudflare Tunnel

The template installs `cloudflared` at `~/.local/bin/cloudflared` on both
fresh and existing disks. The CLI is ready for use; the bootstrap does not
create or start a tunnel. Wrangler is not required for Cloudflare Tunnel.

For a temporary development URL, start your app on the workspace, then run
(replace port `3000` with your app's port):

```sh
cloudflared tunnel --url http://localhost:3000
```

This [Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
needs no account or domain. The printed URL is public and lasts only while
the process and workspace are running. Quick Tunnels do not support SSE.

For a stable hostname, configure a
[named tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/)
with a Cloudflare account/domain, the origin URL, and tunnel credentials;
run its connector as a service when persistence is needed. Use Cloudflare
Access for apps that require restricted access. Keep credentials outside
this repository. This configuration can wait until a specific app needs it.

## Secrets

The current workspace integration uses 1Password via a service account
token (`op_token` template variable), consumed with `op run --env-file` and
`op://` references. This is the initial implementation; the longer-term
approach for local development, remote workspaces, CI, and other developers
is [still under review](docs/architecture-decisions.md#open-decision-secrets-and-environment-variables).
The memo records the requirements, alternatives, and proposed pilot.
No secrets in this repo, ever.
