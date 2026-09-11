# USB Android devices from Coder

For the reasoning behind the remote workspace and its laptop dependencies,
see [the architecture decision memo](architecture-decisions.md#tradeoffs-i-accepted).

The device plugs into the Mac. Its ADB server listens on `127.0.0.1:5037`.
Tailscale Serve forwards the Mac's tailnet port `5037` to that local server.
Coder connects directly to the Mac's MagicDNS hostname:

```sh
export ADB_SERVER_SOCKET=tcp:johns-macbook-pro-2.tail7b2361.ts.net:5037
```

This enables ADB device control for peers permitted by the tailnet policy.
The laptop must remain awake and connected to Tailscale, with ADB running
and the USB device authorized for debugging. No SSH tunnel or additional
macOS login service is installed.
This Tailscale connection is for ADB. Terminal sessions use the
[direct SSH path through GCP IAP](coder-server.md#direct-ssh-bypass-dev-direct).

## Setup or laptop migration

On the Mac, install Android SDK platform-tools and connect Tailscale. From
this checkout:

```sh
bash scripts/setup-macos-adb.sh
adb devices -l
```

The script uses `ANDROID_HOME`, falling back to `~/Library/Android/sdk`.
It starts local ADB and configures persistent forwarding with
`tailscale serve --bg --tcp=5037 tcp://127.0.0.1:5037`.
Use the MagicDNS name printed by Serve when configuring Coder.

On Coder, from a checkout of this repo:

```sh
bash scripts/setup-coder-adb.sh johns-macbook-pro-2.tail7b2361.ts.net
. "$HOME/.config/dev-infra/adb.env"
"$HOME/android-sdk/platform-tools/adb" devices -l
```

The Coder installer replaces previous ADB settings, saves backups, and
sources `~/.config/dev-infra/adb.env` from both `.bashrc` and `.profile`.
Existing shells must source that file or reconnect. Noninteractive commands
that do not load either shell file must source it explicitly. The setting
persists on the workspace disk; no template push or rebuild is required.
`adb.env` contains the machine-specific ADB endpoint, with no secret values.
This local connection setting is separate from the
[application-secret design under review](architecture-decisions.md#open-decision-secrets-and-environment-variables).

Tailscale preserves the Serve configuration across restarts. ADB itself
must be started again after a Mac reboot, with `adb start-server` or by
opening Android Studio. See the [Tailscale Serve reference](https://tailscale.com/docs/reference/tailscale-cli/serve).

## Verify and troubleshoot

On the Mac:

```sh
adb start-server
adb devices -l
tailscale serve status
```

On Coder:

```sh
. "$HOME/.config/dev-infra/adb.env"
printf '%s\n' "$ADB_SERVER_SOCKET"
"$HOME/android-sdk/platform-tools/adb" devices -l
"$HOME/android-sdk/platform-tools/adb" -s SERIAL shell getprop ro.product.model
```

If direct access fails, confirm the Mac is online in Tailscale, its local
ADB lists the device, Serve forwards port `5037`, and the tailnet policy
permits the workspace to reach that port.

To stop sharing ADB on a Mac:

```sh
tailscale serve --tcp=5037 off
```

## Migration record

2026-09-09: migrated `john-agi/dev` from
`johns-personal-macbook-pro.tail7b2361.ts.net:5037` to direct ADB on
`johns-macbook-pro-2.tail7b2361.ts.net:5037` (`100.106.171.61`), with the
user's approval. Removed the temporary `coder-adb-tunnel` helper and its
`company.theagi.coder-adb` LaunchAgent.
