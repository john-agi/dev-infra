# coder-server deployment notes

The Coder control plane is a hand-managed GCE VM (not Terraform-managed).
This file records its configuration so changes survive session context.

## Instance

- **VM:** `coder-server`, `e2-medium`, zone `southamerica-east1-a`, project `flight-agi-443602`
- **IPs:** internal `10.158.0.2`, external `35.198.14.214` (reserved as
  static address `coder-server-ip` in `southamerica-east1` on 2026-08-04 —
  do not release it; DNS points at it)
- **Network tags:** `http-server`, `https-server` (required — GCP's
  `default-allow-http/https` firewall rules are tag-gated; without these
  ports 80/443 are blocked and Let's Encrypt renewal fails)
- **Admin access:** `gcloud compute ssh coder-server --zone=southamerica-east1-a --tunnel-through-iap`

## Access URL / TLS (migrated 2026-08-04)

- **Access URL:** `https://coder.theagi.company`
  - DNS: Cloudflare zone `theagi.company`, `A coder → 35.198.14.214`,
    **DNS only** (grey cloud — do not enable the Cloudflare proxy; it
    interferes with Coder's DERP/WebSocket traffic)
- **TLS:** Caddy (`/etc/caddy/Caddyfile`) with automatic Let's Encrypt,
  reverse-proxying to Coder on `127.0.0.1:3000`. Caddy binds `10.158.0.2`
  explicitly rather than the wildcard address.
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
(IAP ProxyCommand, user john-agi, key `~/.ssh/id_ed25519`).

If a rebuild wipes the home dir, re-install the key:

```sh
gcloud compute ssh coder-john-agi-dev --zone=southamerica-east1-a --tunnel-through-iap \
  --command="echo '<contents of ~/.ssh/id_ed25519.pub>' | sudo tee -a /home/john-agi/.ssh/authorized_keys"
```
