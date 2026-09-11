#!/bin/bash
# Share local USB ADB with permitted tailnet peers using Tailscale Serve.
# Setup and laptop requirements: docs/adb.md (relative to the repo root).
set -euo pipefail

if [[ $(uname -s) != Darwin ]]; then
  echo 'Run this script on the Mac with the USB device attached.' >&2
  exit 1
fi

adb_path=${ANDROID_HOME:-"$HOME/Library/Android/sdk"}/platform-tools/adb
if [[ ! -x "$adb_path" ]]; then
  echo "ADB is missing: $adb_path" >&2
  exit 1
fi
command -v tailscale >/dev/null

# Pin the server to this Mac even if the invoking shell has a remote target.
env -u ADB_SERVER_SOCKET -u ANDROID_ADB_SERVER_PORT \
  "$adb_path" -H 127.0.0.1 -P 5037 start-server

# This permits ADB device control by peers allowed by the tailnet policy.
# Serve persists in Tailscale; no additional login service is installed.
tailscale serve --bg --tcp=5037 tcp://127.0.0.1:5037
echo 'Configure Coder with: bash scripts/setup-coder-adb.sh <this-Mac-MagicDNS-name>'
