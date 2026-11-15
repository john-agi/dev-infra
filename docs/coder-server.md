# coder-server deployment notes

The Coder control plane is a hand-managed GCE VM (not Terraform-managed).
This file records its configuration and how to operate it.
For why this environment was chosen and which decisions remain open, see
[the architecture decision memo](architecture-decisions.md).

## Instance

- **VM:** `coder-server`, `e2-medium`, zone `asia-northeast3-a`, project `flight-agi-443602`
- **Coder:** `2.38.6-1` Debian package (`v2.38.6+db7c30f`); systemd service
  `coder`, binary `/usr/bin/coder`
- **IPs:** internal `10.178.0.2`, external `34.64.48.125` (reserved as
  static address `coder-server-ip` in `asia-northeast3` — do not release
  it; DNS points at it)
- **Service account:** `coder-provisioner@flight-agi-443602.iam.gserviceaccount.com`
  with `cloud-platform` scope — Terraform runs on this VM and creates
  workspace VMs with this identity, so any rebuild must keep it
- **Network tags:** `http-server`, `https-server` (required — GCP's
  `default-allow-http/https` firewall rules are tag-gated; without these
  ports 80/443 are blocked and Let's Encrypt renewal fails)
- **Admin access:** `gcloud compute ssh coder-server --zone=asia-northeast3-a --tunnel-through-iap`

## Access URL / TLS

- **Access URL:** `https://coder.theagi.company`
  - DNS: Cloudflare zone `theagi.company`, `A coder → 34.64.48.125`,
    **DNS only** (grey cloud — do not enable the Cloudflare proxy; it
    interferes with Coder's DERP/WebSocket traffic)
- **TLS:** Caddy (`/etc/caddy/Caddyfile`) with automatic Let's Encrypt,
  reverse-proxying to Coder on `127.0.0.1:3000`. Caddy binds `10.178.0.2`
  (the VM's internal IP) explicitly rather than the wildcard address — if
  the VM is ever recreated with a different internal IP, update the `bind`
  line in the Caddyfile or Caddy will fail to start.
- **Coder config:** `/etc/coder.d/coder.env`
  (`CODER_ACCESS_URL=https://coder.theagi.company`,
  `CODER_HTTP_ADDRESS=127.0.0.1:3000`,
  `CODER_DERP_FORCE_WEBSOCKETS=true`).
- **DERP over WebSockets is required:** with a reverse proxy in front of
  Coder, the raw `Upgrade: derp` relay connection can die silently
  mid-life — agent heartbeats stay green while new tunnel handshakes
  blackhole for ~15-30 min (TCP retransmit timeout), seen as silent
  `coder ssh` hangs and "agent is unreachable" 500s in
  `journalctl -u coder`. `CODER_DERP_FORCE_WEBSOCKETS=true` mitigates it.

## Connecting to the workspace

Use Coder's own SSH path. `coder ssh dev` connects directly (and starts a
stopped workspace first). For OpenSSH clients, run `coder config-ssh` once on
the Mac; it adds `coder.*` and `*.coder` host entries that proxy through the
Coder CLI by its absolute path, so `ssh dev.coder` also works from GUI apps
that don't load the login shell's PATH. Rerun `coder config-ssh` after
reinstalling the Coder CLI.

Tailscale on the workspace is for [Android device access](adb.md) and the
[Orca server](orca-server.md); Coder's own traffic uses the public access URL.

## Upgrading Coder

Check for active `redroid-fleet run` supervisors before stopping Coder. They
call `workspace-keepalive` every minute and terminate their worker processes
if the Coder API is unavailable. Schedule maintenance between runs, or arrange
a bounded pause of just the supervisors with an automatic resume fallback,
after confirming that the workspace deadline and run budgets cover the entire
maintenance window. Resume normal checks as soon as the API is healthy.

1. Download the official `coder_<version>_linux_amd64.deb` and verify it
   against the release's published SHA-256 before any downtime.
2. Stop Coder and its embedded PostgreSQL, then back up
   `/home/coder/.config/coderv2` (embedded PostgreSQL data), `/etc/coder.d/`,
   the Caddy configuration, the systemd unit and the current binary under
   `/var/backups/coder/` (root-only), and take a disk snapshot of
   `coder-server`.
3. Install with `sudo dpkg --force-confold --install <deb>` and restart the
   `coder` service. Expect about 3.5 minutes of downtime.
4. Verify `/healthz`, the dashboard, `/api/v2/buildinfo`, authenticated
   `coder list`, and `coder ssh dev -- hostname`. Check that
   `/etc/coder.d/coder.env` and the Caddyfile kept their checksums.
5. Replace the Mac CLI (`~/.local/bin/coder`) from the server's `/bin/`
   endpoint. The workspace's CLI follows the server on its next start
   (`ensure_coder_cli` in the template), and workspace agents update on their
   next start.

Recovery requires the matching pre-upgrade database and binary; do not
downgrade just the package after database migrations. Delete the backup and
snapshot once the new version has run cleanly for about a week.

### Upgrade on 2026-11-05

- Upgraded from `2.37.9-1` to the stable `2.38.6-1` package after verifying
  the official release SHA-256. Maintenance ran from 20:53:45 to 20:57:09 UTC.
- Cold backup, including the database, configuration and previous binary:
  `/var/backups/coder/pre-v2.38.6-20261105T205345Z` on `coder-server` (root-only).
- Disk snapshot: `coder-pre-v2386-20261105t205345z`, stored in
  `southamerica-east1`; verified `READY` before installing the package.
  Retain both recovery copies until at least 2026-11-12 and a clean week of use.
  As of 2026-11-16 the server still runs 2.38.6 with no rollback, so both are
  due for deletion; no deletion has been recorded.
- `/healthz`, dashboard, build info, authenticated workspace listing and
  `coder ssh dev -- hostname` passed. Coder and Caddy configuration checksums
  matched, and the backup checksums passed.
- Workspace `dev` stayed on build 305. All eight #55 paired-run worker
  processes survived; only their supervisors were paused, with a 15-minute
  automatic resume fallback. The supervisors were resumed and the fallback
  timer stopped after the API recovered.
- The workspace CLI was updated to `2.38.6`. No workspace update was
  triggered; the workspace agent moved to `2.38.6` on a later start
  (confirmed on build 321, 2026-11-15).

## Moving to another zone

Two scripts move the environment; run them from the Mac at the repo root, in
this order. Both check that the target zone offers the machine types and that
the region's `N2_CPUS` quota covers `n2-standard-32` before changing anything.

1. Ask running agents to commit their work and write a handoff note, then stop
   the Redroid fleet (`redroid-fleet stop`).
2. `scripts/move-coder-server.sh <zone>` backs up Coder, snapshots the
   `coder-server` disk, recreates the VM with the same identity, tags, labels
   and metadata, reserves `coder-server-ip` in the new region and updates
   Caddy's `bind`. It checks the new server through its IP, then waits while
   you repoint the Cloudflare record. The old VM stays stopped until you
   delete it with the printed commands.
3. Commit any template changes, then run
   `scripts/move-workspace.sh <zone> [workspace]`. It stops the workspace,
   snapshots its root disk, pushes the template with `--variable zone=<zone>`,
   and rebuilds the workspace from the snapshot in one `coder update`. It
   then checks the timezone, Tailscale, Orca, 1Password and Redroid.
4. Update the zone, IPs and Caddy bind in this file, the README, the
   [decision memo](architecture-decisions.md) and [Redroid notes](redroid.md).

The template's local time follows the zone's region (`region_timezones` in
[`main.tf`](../templates/gcp-dev/main.tf); unlisted regions use UTC). Coder
keeps template variable values between pushes, so later pushes without
`--variable zone` stay in the current zone.

Never push a new zone without the `restore_snapshot` rebuild: the workspace
would get a blank disk and Terraform would delete the old one.

## Restoring the workspace disk

The template's one-shot `restore_snapshot` ephemeral parameter seeds a new
root disk from a GCE snapshot: stop the workspace, then run
`coder update <workspace> --ephemeral-parameter restore_snapshot=<name>`.
A same-zone restore fails on the disk-name clash rather than deleting data;
delete the old disk deliberately first, once the snapshot is `READY`. Terraform keeps the
workspace ID, and later builds leave the disk alone once the parameter
resets. A brand-new disk needs the manual steps in the
[new-disk checklist](new-disk-checklist.md).

## Workspace tools

The workspace offers terminal access, VS Code desktop, code-server, and file
browser. Template changes reach the workspace on its next build:
`coder update` stops a running workspace before updating it, so apply template
updates at a planned restart.

## Local Android fleet

The [Redroid fleet](redroid.md) runs directly on the workspace VM with local
ADB, persistent data, pinned Android 16 and a bounded keepalive for runs. It
uses Binder/ashmem rather than KVM. The template ships the fleet files and
host setup; the running workspace can receive those files without a build.
Publishing a template version does not restart the workspace.

## Workspace lifetime and sessions

The template creates compute while the workspace is started and retains
the root disk when it stops. Disk persistence keeps files and installed
tools; it does not preserve running processes through a VM shutdown.

Use a persistent terminal session such as tmux for work that must survive
disconnecting SSH or closing the laptop. tmux is installed by the
bootstrap, but agents are not automatically launched inside it. The Coder
workspace is configured for one-hour auto-stop. The template's
[keep-alive](orca-server.md#keep-alive) extends the deadline while a Claude
Code or Codex session is working or someone is typing in a terminal on the VM,
including tmux sessions over SSH. Long jobs that run without either
still need manual extensions. This schedule is configured in Coder, outside the
Terraform template.

Completion alerts from `slackme` do not extend the deadline or keep the
workspace running.

This addresses remote agent and build execution. USB Android device access
still requires the Mac to be awake and connected, as described in
[the ADB guide](adb.md). The [decision memo](architecture-decisions.md#tradeoffs-i-accepted)
records this tradeoff and the remaining workflow limitations.
