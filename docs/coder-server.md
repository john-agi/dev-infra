# coder-server deployment notes

The Coder control plane is a hand-managed GCE VM (not Terraform-managed).
This file records its configuration so changes survive session context.
For why this environment was chosen and which decisions remain open, see
[the architecture decision memo](architecture-decisions.md).

## Instance

- **VM:** `coder-server`, `e2-medium`, zone `us-west1-a`, project `flight-agi-443602`
  (moved from `southamerica-east1-a` on 2026-08-17 — see History)
- **Coder:** `2.37.9-1` Debian package (`v2.37.9+f120507`), upgraded
  2026-11-02; systemd service `coder`, binary `/usr/bin/coder`
- **IPs:** internal `10.138.0.2`, external `34.145.101.64` (reserved as
  static address `coder-server-ip` in `us-west1` on 2026-08-17 — do not
  release it; DNS points at it)
- **Service account:** `coder-provisioner@flight-agi-443602.iam.gserviceaccount.com`
  with `cloud-platform` scope — Terraform runs on this VM and creates
  workspace VMs with this identity, so any rebuild must keep it
- **Network tags:** `http-server`, `https-server` (required — GCP's
  `default-allow-http/https` firewall rules are tag-gated; without these
  ports 80/443 are blocked and Let's Encrypt renewal fails)
- **Admin access:** `gcloud compute ssh coder-server --zone=us-west1-a --tunnel-through-iap`

## Access URL / TLS (migrated 2026-08-04)

- **Access URL:** `https://coder.theagi.company`
  - DNS: Cloudflare zone `theagi.company`, `A coder → 34.145.101.64`,
    **DNS only** (grey cloud — do not enable the Cloudflare proxy; it
    interferes with Coder's DERP/WebSocket traffic)
- **TLS:** Caddy (`/etc/caddy/Caddyfile`) with automatic Let's Encrypt,
  reverse-proxying to Coder on `127.0.0.1:3000`. Caddy binds `10.138.0.2`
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

## History

**2026-11-02 — upgraded Coder 2.37.4 → 2.37.9 (stable).** Patch releases
only (security and dependency fixes; 2.38.5 is mainline). Followed the
2026-10-17 procedure: verified `coder_2.37.9_linux_amd64.deb` against the
release's published SHA-256, stopped Coder and its embedded PostgreSQL, backed
up, took a disk snapshot, installed with `dpkg --force-confold --install`, and
restarted. Coder was down about 3.5 minutes. The environment file and Caddy
configuration kept their checksums; `/healthz`, the dashboard,
`/api/v2/buildinfo`, authenticated workspace listing, and
`coder ssh dev -- hostname` passed. The Mac CLI (`~/.local/bin/coder`) and the
workspace's `~/.local/bin/coder` were replaced with 2.37.9 from the server's
`/bin/` endpoint; the `dev` agent stays on 2.37.4 until its next start.

Pre-upgrade recovery copies:

- GCE disk snapshot: `coder-server-pre-2379-20261102`, stored in `us-west1`,
  label `purpose=coder-sandbox`.
- On the VM: `/var/backups/coder/pre-2.37.9-20261102-XETbQM/` (root-only),
  same layout as below.

**2026-10-17 — upgraded Coder 2.36.5 → 2.37.4 (stable).** 2.38.0 is the
mainline release. Followed the 2026-09-11 procedure: verified the official
`coder_2.37.4_linux_amd64.deb` against the release's published SHA-256 before
any downtime, stopped Coder and its embedded PostgreSQL, backed up, took a disk
snapshot, installed with `dpkg --force-confold --install`, and restarted. Coder
was down about 3.5 minutes. The Coder environment file and Caddy configuration
kept their checksums; `/healthz`, the public dashboard, and
`/api/v2/buildinfo` passed, the `john-agi/dev` agent reconnected, and the new
server process logged no errors. Authenticated workspace listing and
`coder ssh dev -- hostname` also passed. Workspace agents update on their next
start; `dev` ran agent 2.37.4 after an auto-stop and restart the same night.

Pre-upgrade recovery copies:

- GCE disk snapshot: `coder-server-pre-2374-20261017`, stored in `us-west1`,
  source disk `coder-server`, with the VM's labels. Deleted
  2026-11-02 after the 2.37.9 upgrade.
- On the VM: `/var/backups/coder/pre-2.37.4-20261017-6bv2d4/` (root-only),
  same layout as the previous backup below. Deleted 2026-11-02.

**2026-09-11 — upgraded Coder 2.35.3 → 2.36.5 (stable).** Installed the
official `coder_2.36.5_linux_amd64.deb` after verifying its published SHA-256.
Stopped Coder and its embedded PostgreSQL before backing up, then installed
with `dpkg --force-confold --install` and restarted the service. The Coder
environment file and Caddy configuration retained their original checksums.
Public dashboard, health endpoint, authenticated workspace listing, and
`coder ssh dev -- hostname` passed verification; `john-agi/dev` remained
running and healthy.

Pre-upgrade recovery copies:

- GCE disk snapshot: `coder-server-pre-2365-20260911`, stored in `us-west1`,
  source disk `coder-server`, label `purpose=coder-sandbox`. Deleted
  2026-10-17 after the 2.37.4 upgrade.
- On the VM: `/var/backups/coder/pre-2.36.5-20260911-M0nISB/` (root-only),
  containing verified `coder-state.tar.gz`, checksum, archive index, and
  original configuration checksums. The archive includes the embedded
  PostgreSQL data under `/home/coder/.config/coderv2`, Coder/Caddy settings,
  systemd unit, and old Coder binary. Deleted 2026-11-02.

Recovery requires the matching pre-upgrade database and binary; do not
downgrade just the package after database migrations. Review these backups
for removal after the upgrade has been in use for at least a week.

**2026-08-17 — moved from São Paulo to Oregon.** Both the control plane and
the `john-agi/dev` workspace moved `southamerica-east1-a` → `us-west1-a`
(≈35 % cheaper, ~30 ms from SF instead of ~180 ms). Control plane: boot-disk
snapshot → new disk/VM in `us-west1-a` with the same SA/tags/labels, new
static IP `34.145.101.64`, Caddy `bind` updated, Cloudflare A record
flipped. Workspace: root-disk snapshot `dev-root-premove-20260817` restored
through the template's new `restore_snapshot` ephemeral parameter in a
single `coder update` (same workspace ID; Terraform replaced the disk
create-before-destroy; a later stop build confirmed the disk is left alone
once the parameter resets). São Paulo VM, disk and static IP
`35.198.14.214` were deleted the same day. The two safety snapshots,
`coder-server-premove-20260817` and `dev-root-premove-20260817`, were deleted
on 2026-10-17.
The template's `restore_snapshot` parameter is the reusable path for any
future zone move or disaster recovery: stop workspace → snapshot the
`coder-<id>-root` disk → change `zone` in `main.tf` → push → `coder update
<ws> --ephemeral-parameter restore_snapshot=<name>`.

Before 2026-08-04 the deployment was reachable only through a private VPN
overlay whose tunnel interface had MTU 1280 — below the ~1378 Coder's own
WireGuard needs — so direct connections failed (`sendto: message too long`
in agent logs) and all traffic fell back to the embedded relay, which was
itself unreliable behind the overlay's proxy. Symptoms: silent SSH hangs
and "stale" agent stats in the dashboard. The overlay was fully removed
from Coder infra (server and workspaces) as part of the migration.
Tailscale was later reintroduced in workspaces for
[Android device access](adb.md); Coder's serving path uses the public URL,
and the direct SSH workaround below uses GCP IAP.

## Rollback (to pre-migration config)

`/etc/coder.d/coder.env.bak-tsnet` on the VM preserves the pre-migration
environment file, but note the old access URL it references no longer
exists — rolling back requires re-creating a serving path for it first.

## Direct SSH bypass (dev-direct)

The August 2026 investigation recorded relay stalls under peer churn,
attributed to coder/coder#22864: new SSH connections hung for 15-30 min
while the dashboard stayed green with stale stats. The resulting daily
SSH path goes direct to the VM over GCP IAP, bypassing Coder networking:
the `dev-direct` host entry in `~/.ssh/config`
(IAP ProxyCommand, user john-agi, key `~/.ssh/id_ed25519`). The
ProxyCommand must use the **absolute** gcloud path
(`~/google-cloud-sdk/bin/gcloud`): GUI apps such as cmux spawn `ssh` without
the login shell's PATH, and a bare `gcloud` fails with `exec: gcloud: not
found` → "remote session disconnected" (`coder config-ssh` avoids the same
trap by writing the absolute CLI path, `~/.local/bin/coder`).
The successful `coder ssh` check during the September upgrade records a
working connection at that time; the intermittent relay behavior has not
been reassessed here.

Every workspace start is a brand-new GCE instance on the persistent disk,
and cloud-init regenerates the SSH host keys when it sees a new
instance-id — so `ssh dev-direct` can report "REMOTE HOST IDENTIFICATION HAS
CHANGED" after a start. Once the expected instance recreation is confirmed,
clear the old entry with `ssh-keygen -R coder-john-agi-dev`.

Ordinary stops and starts retain the home directory on the persistent root
disk. If a fresh disk or restored snapshot lacks the SSH key, re-install it:

```sh
gcloud compute ssh coder-john-agi-dev --zone=us-west1-a --tunnel-through-iap \
  --command="echo '<contents of ~/.ssh/id_ed25519.pub>' | sudo tee -a /home/john-agi/.ssh/authorized_keys"
```

## Workspace tools

The workspace retains terminal access, VS Code desktop, code-server, and
file browser. Template version `remove-cursor-desktop-20260911`, published
September 11, removes the Cursor desktop module. Existing workspaces pick
up the removal when updated to that version.

`coder update` stops a running workspace before updating it. Apply the
template update at a planned restart so current tasks can finish first.

## Local Android fleet

Template version `redroid-fleet-20261023` was published and activated on
October 23. Its fleet files and keepalive were also installed live on
`john-agi/dev`, without a workspace update/restart.

The [Redroid fleet](redroid.md) runs directly on the workspace VM with local
ADB, persistent data, pinned Android 16 and a bounded keepalive for runs. It
uses Binder/ashmem rather than KVM. The template ships the fleet files and
host setup; the running workspace can receive those files without a build.
Publishing a template version does not restart the workspace. See the
[October 23 validation](redroid-validation-20261023.md) for live measurements.

## Workspace lifetime and sessions

The template creates compute while the workspace is started and retains
the root disk when it stops. Disk persistence keeps files and installed
tools; it does not preserve running processes through a VM shutdown.

Use a persistent terminal session such as tmux for work that must survive
disconnecting cmux or closing the laptop. tmux is installed by the
bootstrap, but agents are not automatically launched inside it. The Coder
workspace is configured for one-hour auto-stop. The template's
[keep-alive](orca-server.md#keep-alive) extends the deadline while a Claude
Code or Codex session is working or someone is typing in a terminal on the VM,
including tmux sessions over `dev-direct`. Long jobs that run without either
still need manual extensions. This schedule is configured in Coder, outside the
Terraform template.

Completion alerts from `slackme` do not extend the deadline or keep the
workspace running.

This addresses remote agent and build execution. USB Android device access
still requires the Mac to be awake and connected, as described in
[the ADB guide](adb.md). The [decision memo](architecture-decisions.md#tradeoffs-i-accepted)
records this tradeoff and the remaining workflow limitations.
