# dev-infra

Infrastructure-as-code for the AGI Inc remote dev environment (Coder on GCP).

## Why this setup

I moved development to a persistent remote workspace so agents and heavy
builds can run independently of my laptop, while I keep using Codex and
Claude Code with the tools and subscriptions I already have.

See [the architecture decision memo](docs/architecture-decisions.md) for
the original problems, alternatives I tried, tradeoffs, and open questions
around managing many agents, automation, and secrets. Phone access remains
an optional follow-up.

## Layout

- `templates/gcp-dev/` — the Coder workspace template. One big N2 VM per
  workspace in `us-west1-a` (Oregon), full-root-disk persistence,
  auto-stop on idle. A one-shot ephemeral `restore_snapshot` parameter seeds
  the root disk from a GCE snapshot when the disk is (re)created (region
  moves, disaster recovery). Pushed with:

  ```bash
  coder templates push gcp-dev \
    --directory templates/gcp-dev \
    --variable project_id=flight-agi-443602
  ```

## Deployment facts

For USB Android devices attached to a local Mac, see
[ADB setup and laptop migration](docs/adb.md).

- Control plane: `coder-server` VM (e2-medium) in `flight-agi-443602`,
  zone `us-west1-a`, systemd service `coder`, config at
  `/etc/coder.d/coder.env`, embedded Postgres.
- Access URL: `https://coder.theagi.company` (static IP + Cloudflare DNS +
  Caddy/Let's Encrypt; see `docs/coder-server.md`). This is the stable URL
  that unblocks enabling the GitHub-App external auth + git-clone modules
  (see comments in `main.tf`).
- Every GCP resource carries the label `purpose=coder-sandbox` for cost
  filtering and cleanup.

## Secrets

The current workspace integration uses 1Password via a service account
token (`op_token` template variable), consumed with `op run --env-file` and
`op://` references. This is the initial implementation; the longer-term
approach for local development, remote workspaces, CI, and other developers
is [still under review](docs/architecture-decisions.md#open-decision-secrets-and-environment-variables).
The target is one central home for application secrets, fetched when needed,
with only access identities or bootstrap credentials at each destination.
1Password, Infisical, Doppler, and SOPS remain under consideration.
No secrets in this repo, ever.
