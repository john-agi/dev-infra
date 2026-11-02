#!/usr/bin/env bash
# Installs and starts the Orca remote server: docs/orca-server.md.
# The gcp-dev template runs this as the workspace user on every start, so a
# recreated workspace sets the server up again. Safe to re-run: the server is
# restarted only when its service definition changes, and paired clients are
# kept. On a new disk, join Tailscale first, then run this script by hand.
set -euo pipefail

ORCA_VERSION="${ORCA_VERSION:-1.4.246}"
ORCA_PORT="${ORCA_PORT:-6768}"
ORCA_PROFILE="$HOME/.config/orca"
ORCA_INSTALL="$HOME/.local/opt/orca-$ORCA_VERSION"

[[ $(uname -sm) == 'Linux x86_64' ]] || { echo 'Requires Linux x86_64.' >&2; exit 1; }
[[ $ORCA_VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 1
[[ $ORCA_PORT =~ ^[0-9]+$ ]] && (( ORCA_PORT > 0 && ORCA_PORT < 65536 )) || exit 1
# Joining Tailscale needs browser sign-in, so a new disk has no address yet.
# Skip instead of failing the workspace start.
ORCA_ADDRESS=$(tailscale ip -4 2>/dev/null || true)
if [[ -z $ORCA_ADDRESS ]]; then
  echo 'Tailscale is not connected; skipping the Orca server.'
  echo "Run 'sudo tailscale up', then re-run this script or restart the workspace."
  exit 0
fi

# Ubuntu 24.04 package names. The packaged launcher needs GTK and the real ALSA
# library even though orcad runs without a display.
packages=(curl python3 libgtk-3-0t64 libnotify4 libnss3 libxss1 libxtst6
  libatspi2.0-0t64 libsecret-1-0 libasound2t64)
missing=()
for package in "${packages[@]}"; do
  dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -q 'install ok installed' \
    || missing+=("$package")
done
if (( ${#missing[@]} )); then
  # The lock timeout waits out the template's bootstrap apt runs.
  sudo apt-get -o DPkg::Lock::Timeout=600 update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 \
    install -y --no-install-recommends "${missing[@]}"
fi

if [[ ! -x $ORCA_INSTALL/opt/Orca/orca-ide ]]; then
  package=$(mktemp --suffix=.deb)
  trap 'rm -f "$package"' EXIT
  curl -fL --retry 2 \
    "https://github.com/stablyai/orca/releases/download/v$ORCA_VERSION/orca-ide_${ORCA_VERSION}_amd64.deb" \
    -o "$package"
  mkdir -p "$ORCA_INSTALL"
  dpkg-deb -x "$package" "$ORCA_INSTALL"
fi

app="$ORCA_INSTALL/opt/Orca/orca-ide"
app_root="$ORCA_INSTALL/opt/Orca/resources/app.asar"
# Ask the version-matched packaged selector to provision and verify orcad and
# its pinned Node runtime. Fail instead of falling back to a graphical server.
# This internal selector was verified with 1.4.246; review it before changing
# the version.
selection=$(ELECTRON_RUN_AS_NODE=1 "$app" \
  "$app_root/out/main/orcad/orcad-local-serve-selection-entry.js" \
  --user-data "$ORCA_PROFILE" --app-root "$app_root")
runtime=$(printf '%s\n' "$selection" | python3 -c '
import json, sys
line = next(x for x in reversed(sys.stdin.read().splitlines()) if x.startswith("ORCA_SERVE_RUNTIME "))
d = json.loads(line.split(" ", 1)[1])
if d["kind"] != "orcad": raise SystemExit("Headless runtime unavailable: " + str(d))
print(d["runtime"])
')
entry=$(printf '%s\n' "$selection" | python3 -c '
import json, sys
line = next(x for x in reversed(sys.stdin.read().splitlines()) if x.startswith("ORCA_SERVE_RUNTIME "))
print(json.loads(line.split(" ", 1)[1])["entry"])
')

mkdir -p "$HOME/.local/bin" "$HOME/.config/systemd/user"
cat > "$HOME/.local/bin/orca" <<EOF
#!/bin/sh
export ELECTRON_RUN_AS_NODE=1
exec "$app" "$app_root/out/cli/index.js" "\$@"
EOF
chmod 755 "$HOME/.local/bin/orca"

# Bound only to the Tailscale address. The unit pins the runtime path, so
# upgrading Orca means changing ORCA_VERSION here and re-running.
unit="$HOME/.config/systemd/user/orca-server.service"
new_unit=$(cat <<EOF
[Unit]
Description=Orca remote development server (Tailscale)
After=network-online.target
[Service]
Type=simple
Environment=ORCA_USER_DATA=$ORCA_PROFILE
Environment=ORCA_VERSION=$ORCA_VERSION
Environment=PATH=$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=$runtime $entry --bind $ORCA_ADDRESS --port $ORCA_PORT --pairing-address $ORCA_ADDRESS --no-pairing
Restart=on-failure
RestartSec=10
[Install]
WantedBy=default.target
EOF
)
unit_changed=false
if [[ ! -f $unit || $(<"$unit") != "$new_unit" ]]; then
  printf '%s\n' "$new_unit" > "$unit"
  unit_changed=true
fi

# Lingering keeps user services running without a login session.
[[ -f /var/lib/systemd/linger/$(id -un) ]] || sudo loginctl enable-linger "$(id -un)"
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
for attempt in {1..30}; do
  systemctl --user show-environment >/dev/null 2>&1 && break
  sleep 1
done
systemctl --user daemon-reload
systemctl --user enable orca-server
if $unit_changed; then
  systemctl --user restart orca-server
else
  systemctl --user start orca-server
fi

for attempt in {1..30}; do
  if "$HOME/.local/bin/orca" status --json 2>/dev/null | python3 -c \
    'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("result",{}).get("runtime",{}).get("reachable") else 1)' \
    2>/dev/null; then
    printf 'Orca server ready at ws://%s:%s\n' "$ORCA_ADDRESS" "$ORCA_PORT"
    exit 0
  fi
  sleep 1
done
echo 'Orca server did not become reachable; see: journalctl --user -u orca-server' >&2
exit 1
