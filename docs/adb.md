# USB Android devices from Coder

The device plugs into the Mac. Its ADB server stays on `127.0.0.1:5037`.
An authenticated reverse SSH tunnel makes that server available at
`127.0.0.1:15037` inside the Coder workspace. The VM's ADB clients use
`ADB_SERVER_SOCKET=tcp:127.0.0.1:15037`.

The macOS LaunchAgent reconnects when SSH disconnects, including after a VM
reboot. It starts at Mac login. The laptop must remain awake, signed in,
and connected to the network, with the USB device authorized for debugging.
Only one laptop should run the tunnel for a given workspace at a time.

## Setup or laptop migration

On the Mac, install Android SDK platform-tools and configure an authenticated
SSH host for the workspace (for example, `coder config-ssh` creates
`coder.dev`). Ensure `ssh coder.dev true` succeeds without interaction.
On an old laptop, unload the tunnel first if it was installed there:

```sh
launchctl bootout "gui/$(id -u)/company.theagi.coder-adb"
rm "$HOME/Library/LaunchAgents/company.theagi.coder-adb.plist"
```

From this checkout on the new Mac:

```sh
bash scripts/setup-macos-adb.sh coder.dev
adb devices -l
```

The installer records the absolute SDK path from `ANDROID_HOME`, falling
back to `~/Library/Android/sdk`. It installs
`~/.local/bin/coder-adb-tunnel` and
`~/Library/LaunchAgents/company.theagi.coder-adb.plist`. Rerun it if the SDK
or SSH host changes. An existing direct SSH/IAP host such as `dev-direct`
can be passed instead of `coder.dev`; see [Coder networking notes](coder-server.md).

On Coder, from a checkout of this repo:

```sh
bash scripts/setup-coder-adb.sh
. "$HOME/.config/dev-infra/adb.env"
"$HOME/android-sdk/platform-tools/adb" devices -l
```

The Coder installer removes the old `export ADB_SERVER_SOCKET=...` settings
from `.bashrc` and `.profile`, saves backups, and sources a shared
`~/.config/dev-infra/adb.env` file in both. Noninteractive commands that do
not load either shell file must source that file explicitly. This setting
persists on the workspace disk; no template push or rebuild is required.

## Verify and troubleshoot

On the Mac:

```sh
launchctl print "gui/$(id -u)/company.theagi.coder-adb"
tail -n 30 "$HOME/Library/Logs/coder-adb.log"
adb devices -l
```

On Coder:

```sh
. "$HOME/.config/dev-infra/adb.env"
ss -ltnp | grep ':15037'
"$HOME/android-sdk/platform-tools/adb" devices -l
"$HOME/android-sdk/platform-tools/adb" -s SERIAL shell getprop ro.product.model
```

The VM listener must be `127.0.0.1:15037`. A forwarding bind failure means
another tunnel or service already owns that port. Stop the old laptop's
tunnel before starting a replacement. The LaunchAgent retries every ten
seconds after a failure; SSH keepalives detect a lost connection.

If ADB on the Mac is killed while SSH remains connected, run
`adb start-server` locally or restart the LaunchAgent:

```sh
launchctl kickstart -k "gui/$(id -u)/company.theagi.coder-adb"
```

## Migration record

2026-09-09: migrated `john-agi/dev` from direct ADB at
`johns-personal-macbook-pro.tail7b2361.ts.net:5037` to the SSH tunnel from
`johns-macbook-pro-2` (Tailscale IP `100.106.171.61`). Neither Tailscale
Serve nor a wildcard ADB listener is needed for this connection.
