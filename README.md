# dev-infra

Infrastructure-as-code for the AGI Inc remote dev environment (Coder on GCP).

## Why this setup

I moved development to a persistent remote workspace so agents and heavy
builds can run independently of my laptop, while I keep using Codex and
Claude Code with the tools and subscriptions I already have.

See [the architecture decision memo](docs/architecture-decisions.md) for
the original problems, alternatives I tried, tradeoffs, and open questions
around managing many agents, automation, and secrets. Phone access remains
an optional follow-up. Keep the reasoning and status of those decisions in
that memo as the environment evolves.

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

- `scripts/` — Mac and workspace setup helpers for USB Android devices;
  see [ADB setup and laptop migration](docs/adb.md).

Workspace shutdown deadlines are managed in Coder. For unattended work,
see [workspace lifetime and sessions](docs/coder-server.md#workspace-lifetime-and-sessions).

## Deployment facts

Configuration, connection workarounds, and recovery history are recorded in
[the Coder operations notes](docs/coder-server.md).

- Control plane: `coder-server` VM (e2-medium) in `flight-agi-443602`,
  zone `us-west1-a`, systemd service `coder`, config at
  `/etc/coder.d/coder.env`, embedded Postgres.
- Access URL: `https://coder.theagi.company` (static IP + Cloudflare DNS +
  Caddy/Let's Encrypt). The template's enabled
  [git-clone module](templates/gcp-dev/main.tf) uses Coder's GitHub external
  auth to populate workspace repositories.
- Daily terminal access: cmux over [direct SSH through GCP IAP](docs/coder-server.md#direct-ssh-bypass-dev-direct).
  Tailscale is used for ADB access to local Android devices.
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
