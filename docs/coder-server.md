# coder-server deployment notes

The Coder control plane is a hand-managed GCE VM (not Terraform-managed).
This file records its configuration so changes survive session context.

## Instance

- **VM:** `coder-server`, `e2-medium`, zone `us-west1-a`, project `flight-agi-443602`
  (moved from `southamerica-east1-a` on 2026-08-17 — see History)
- **Coder:** `2.36.5-1` Debian package (`v2.36.5+28c4c83`), upgraded
  2026-09-11; systemd service `coder`, binary `/usr/bin/coder`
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
  source disk `coder-server`, label `purpose=coder-sandbox`.
- On the VM: `/var/backups/coder/pre-2.36.5-20260911-M0nISB/` (root-only),
  containing verified `coder-state.tar.gz`, checksum, archive index, and
  original configuration checksums. The archive includes the embedded
  PostgreSQL data under `/home/coder/.config/coderv2`, Coder/Caddy settings,
  systemd unit, and old Coder binary.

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
`35.198.14.214` were deleted the same day. **Only remaining cleanup:** the
two safety snapshots — delete after ~2026-09-17 with
`gcloud compute snapshots delete coder-server-premove-20260817 dev-root-premove-20260817`.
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

## Rollback (to pre-migration config)

`/etc/coder.d/coder.env.bak-tsnet` on the VM preserves the pre-migration
environment file, but note the old access URL it references no longer
exists — rolling back requires re-creating a serving path for it first.

## Direct SSH bypass (dev-direct)

The Coder agent has an upstream deadlock bug (coder/coder#22864): its relay
reader stalls for 15-30 min under peer churn — new SSH connections hang
silently while the dashboard stays green (stale stats are the tell). Until
fixed upstream, daily SSH goes direct to the VM over GCP IAP, bypassing
Coder networking entirely: the `dev-direct` host entry in `~/.ssh/config`
(IAP ProxyCommand, user john-agi, key `~/.ssh/id_ed25519`). The
ProxyCommand must use the **absolute** gcloud path
(`~/google-cloud-sdk/bin/gcloud`): GUI apps such as cmux spawn `ssh` without
the login shell's PATH, and a bare `gcloud` fails with `exec: gcloud: not
found` → "remote session disconnected" (`coder config-ssh` avoids the same
trap by writing `/opt/homebrew/bin/coder`).

Every workspace start is a brand-new GCE instance on the persistent disk,
and cloud-init regenerates the SSH host keys when it sees a new
instance-id — so `ssh dev-direct` reports "REMOTE HOST IDENTIFICATION HAS
CHANGED" after each start. Clear it with `ssh-keygen -R coder-john-agi-dev`
(the IAP tunnel already pins the target instance, so this is not a MITM
signal).

If a rebuild wipes the home dir, re-install the key:

```sh
gcloud compute ssh coder-john-agi-dev --zone=us-west1-a --tunnel-through-iap \
  --command="echo '<contents of ~/.ssh/id_ed25519.pub>' | sudo tee -a /home/john-agi/.ssh/authorized_keys"
```
