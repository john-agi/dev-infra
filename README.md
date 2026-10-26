# dev-infra

Infrastructure-as-code for the AGI Inc remote dev environment (Coder on GCP).

## Why this setup

I moved development to a persistent remote workspace so agents and heavy
builds can continue when I close and secure my laptop, while reducing heat
and battery use. I keep using Codex and Claude Code with my existing
subscriptions. GCP was convenient because the company account was already
connected; I usually keep a large VM rather than resize frequently.

See [the architecture decision memo](docs/architecture-decisions.md) for a
quick summary, current decisions, and expandable supporting detail. Keep
that record current as the environment evolves.

## Layout

- `templates/gcp-dev/` — the Coder workspace template. One configurable N2
  VM per workspace in `us-west1-a` (Oregon), with full-root-disk persistence.
  A one-shot ephemeral `restore_snapshot` parameter seeds
  the root disk from a GCE snapshot when the disk is (re)created (region
  moves, disaster recovery). Pushed with:

  ```bash
  coder templates push gcp-dev \
    --directory templates/gcp-dev \
    --variable project_id=flight-agi-443602
  ```

- `templates/gcp-dev/redroid/` — a digest-pinned local Android fleet; see
  [Redroid setup and commands](docs/redroid.md) and the
  [measured validation results](docs/redroid-validation-20261023.md).
  The [sealed app baseline and recovery command](docs/redroid-baseline.md)
  preserve the twelve-app synthetic dataset independently of the workspace disk.

- `scripts/` — Mac and workspace setup helpers for USB Android devices;
  see [ADB setup and laptop migration](docs/adb.md).

The workspace uses one-hour auto-stop. A template-installed keep-alive extends
the deadline while Claude Code or Codex is working or someone is typing in a
terminal; other long tasks need manual extensions.
Bounded Android runs use `redroid-fleet run --minutes N -- COMMAND`; idle
containers do not keep the VM awake. For unattended work,
see [workspace lifetime and sessions](docs/coder-server.md#workspace-lifetime-and-sessions).

## Deployment facts

Configuration, connection workarounds, and recovery history are recorded in
[the Coder operations notes](docs/coder-server.md).

The template also sets up an Orca remote server (alongside Herdr) and its
keep-alive on every start; see [Orca server operations](docs/orca-server.md).

- Control plane: `coder-server` VM (e2-medium) in `flight-agi-443602`,
  zone `us-west1-a`, systemd service `coder`, config at
  `/etc/coder.d/coder.env`, embedded Postgres.
- Access URL: `https://coder.theagi.company` (static IP + Cloudflare DNS +
  Caddy/Let's Encrypt). The template's enabled
  [git-clone module](templates/gcp-dev/main.tf) uses Coder's GitHub external
  auth to populate workspace repositories.
- Daily terminal access: cmux over [direct SSH through GCP IAP](docs/coder-server.md#direct-ssh-bypass-dev-direct).
  Tailscale is used for ADB access to local Android devices.
- Workspace tools: terminal and file browser, with VS Code desktop and
  code-server under evaluation. The Cursor desktop module is removed from
  the published template; existing workspaces pick up the removal on their
  next [template update](docs/coder-server.md#workspace-tools).
- Every GCP resource carries the label `purpose=coder-sandbox` for cost
  filtering and cleanup.

## Secrets

The current workspace integration uses 1Password via a service account
token (`op_token` template variable), consumed with `op run --env-file` and
`op://` references. This is the initial implementation; the longer-term
approach for local development, remote workspaces, CI, and other developers
is [still under review](docs/architecture-decisions.md#open-decision-secrets-and-environment-variables).
The memo records the requirements, alternatives, and proposed pilot.
No secrets in this repo, ever.
