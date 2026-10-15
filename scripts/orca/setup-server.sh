#!/usr/bin/env bash
# Run on the Ubuntu Coder workspace as its normal development user.
set -euo pipefail

ORCA_VERSION="${ORCA_VERSION:-1.4.224}"
ORCA_PORT="${ORCA_PORT:-6768}"
ORCA_PROJECT="${ORCA_PROJECT:-$HOME/dev/dev-infra}"
ORCA_PROFILE="$HOME/.config/orca"
ORCA_INSTALL="$HOME/.local/opt/orca-$ORCA_VERSION"

[[ $(uname -sm) == 'Linux x86_64' ]] || { echo 'Requires Linux x86_64.' >&2; exit 1; }
[[ $ORCA_VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 1
[[ $ORCA_PORT =~ ^[0-9]+$ ]] && (( ORCA_PORT > 0 && ORCA_PORT < 65536 )) || exit 1
command -v tailscale >/dev/null
ORCA_ADDRESS=$(tailscale ip -4)
[[ -n $ORCA_ADDRESS ]] || { echo 'Connect Tailscale first.' >&2; exit 1; }
git -C "$ORCA_PROJECT" rev-parse --show-toplevel >/dev/null

sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends curl python3 libgtk-3-0 \
  libnotify4 libnss3 libxss1 libxtst6 libatspi2.0-0 libsecret-1-0 libasound2t64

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
cat > "$HOME/.config/systemd/user/orca-server.service" <<EOF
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
sudo loginctl enable-linger "$(id -un)"
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
systemctl --user daemon-reload
systemctl --user enable orca-server
systemctl --user restart orca-server
for attempt in {1..30}; do
  if "$HOME/.local/bin/orca" status --json 2>/dev/null | python3 -c \
    'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("result",{}).get("runtime",{}).get("reachable") else 1)' \
    2>/dev/null; then break; fi
  sleep 1
done
"$HOME/.local/bin/orca" status --json
"$HOME/.local/bin/orca" repo add --path "$ORCA_PROJECT" --json
"$HOME/.local/bin/orca" repo set --repo "path:$ORCA_PROJECT" --external-worktree-visibility show --json
printf '\nReady at ws://%s:%s. Uses original checkout: %s\n' "$ORCA_ADDRESS" "$ORCA_PORT" "$ORCA_PROJECT"
