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
  (the VM is also on the Tailscale tailnet as backup access)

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
  `CODER_HTTP_ADDRESS=127.0.0.1:3000`). Pre-migration backup:
  `/etc/coder.d/coder.env.bak-tsnet`.
- **Legacy URL:** `https://coder-server.tail7b2361.ts.net` still served via
  `tailscale serve` (tailnet-only proxy to :3000), kept as a backup path.
  Retire it with `sudo tailscale serve reset` on the VM; re-add with
  `sudo tailscale serve --bg --https=443 http://127.0.0.1:3000`.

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
