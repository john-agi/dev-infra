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
  (Tailscale was fully removed from Coder infra on 2026-08-04; both the
  coder-server VM and workspace VMs are logged out of the tailnet)

## Access URL / TLS (migrated 2026-08-04)

- **Access URL:** `https://coder.theagi.company`
  - DNS: Cloudflare zone `theagi.company`, `A coder → 35.198.14.214`,
    **DNS only** (grey cloud — do not enable the Cloudflare proxy; it
    interferes with Coder's DERP/WebSocket traffic)
- **TLS:** Caddy (`/etc/caddy/Caddyfile`) with automatic Let's Encrypt,
  reverse-proxying to Coder on `127.0.0.1:3000`. Caddy binds `10.158.0.2`
  specifically because Tailscale Serve holds 443 on the tailnet IP.
- **Coder config:** `/etc/coder.d/coder.env`
  (`CODER_ACCESS_URL=https://coder.theagi.company`,
  `CODER_HTTP_ADDRESS=127.0.0.1:3000`,
  `CODER_DERP_FORCE_WEBSOCKETS=true`). Pre-migration backup:
  `/etc/coder.d/coder.env.bak-tsnet`.
- **DERP over WebSockets is required:** with any proxy in front of Coder
  (Caddy now, Tailscale Serve before), the raw `Upgrade: derp` relay
  connection dies silently mid-life — heartbeats stay green while new
  tunnel handshakes blackhole for ~15-30 min (TCP retransmit timeout),
  seen as silent `coder ssh` hangs and "agent is unreachable" 500s in
  `journalctl -u coder`. `CODER_DERP_FORCE_WEBSOCKETS=true` fixes it.
- **Legacy URL retired 2026-08-04:** `https://coder-server.tail7b2361.ts.net`
  is gone — the serve config was reset and the VM logged out of the tailnet.

## Why the migration

With the access URL on `.ts.net`, all Coder traffic (agent RPC, DERP relay,
direct-connection candidates) rode inside the Tailscale tunnel (MTU 1280,
below the ~1378 Coder needs). Coder's own WireGuard packets did not fit:
agents logged `sendto: message too long` on disco pings and the embedded
DERP relay dropped peer routes, causing silent SSH hangs and "stale" agent
stats in the dashboard. Serving Coder on a plain public endpoint gives the
full 1500 MTU; Coder's built-in WireGuard already encrypts client↔agent
traffic, so Tailscale added no security for this path.

## Rollback

```sh
gcloud compute ssh coder-server --zone=southamerica-east1-a --tunnel-through-iap \
  --command='sudo cp /etc/coder.d/coder.env.bak-tsnet /etc/coder.d/coder.env && sudo systemctl restart coder'
```

Then `coder login https://coder-server.tail7b2361.ts.net` on clients.
