#!/bin/bash
# Keep USB ADB available to a Coder workspace over authenticated SSH.
set -euo pipefail

if [[ $(uname -s) != Darwin ]]; then
  echo 'Run this script on the Mac with the USB device attached.' >&2
  exit 1
fi

ssh_host=${1:-coder.dev}
adb_path=${ANDROID_HOME:-"$HOME/Library/Android/sdk"}/platform-tools/adb
if [[ ! -x "$adb_path" ]]; then
  echo "ADB is missing: $adb_path" >&2
  exit 1
fi
command -v python3 >/dev/null

# Pin the server to this Mac even if the invoking shell has a remote target.
env -u ADB_SERVER_SOCKET -u ANDROID_ADB_SERVER_PORT \
  "$adb_path" -H 127.0.0.1 -P 5037 start-server

label=company.theagi.coder-adb
plist="$HOME/Library/LaunchAgents/$label.plist"
runner="$HOME/.local/bin/coder-adb-tunnel"
mkdir -p "$(dirname "$plist")" "$(dirname "$runner")" "$HOME/Library/Logs"

python3 - "$adb_path" "$ssh_host" "$runner" "$plist" "$label" <<'PY'
import os
import pathlib
import plistlib
import shlex
import sys

adb, host, runner, plist, label = sys.argv[1:]
command = [
    '/usr/bin/ssh', '-N', '-T', '-o', 'BatchMode=yes',
    '-o', 'ConnectTimeout=20', '-o', 'ExitOnForwardFailure=yes',
    '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
    '-R', '127.0.0.1:15037:127.0.0.1:5037', host,
]
pathlib.Path(runner).write_text(
    '#!/bin/bash\nset -euo pipefail\n'
    'unset ADB_SERVER_SOCKET ANDROID_ADB_SERVER_PORT\n'
    f'{shlex.quote(adb)} -H 127.0.0.1 -P 5037 start-server\n'
    'exec ' + shlex.join(command) + '\n'
)
os.chmod(runner, 0o700)
log = str(pathlib.Path.home() / 'Library/Logs/coder-adb.log')
with open(plist, 'wb') as f:
    plistlib.dump({
        'Label': label,
        'ProgramArguments': [runner],
        'RunAtLoad': True,
        'KeepAlive': True,
        'ThrottleInterval': 10,
        'StandardOutPath': log,
        'StandardErrorPath': log,
    }, f)
PY

plutil -lint "$plist"
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$plist"
echo "Installed ADB tunnel to $ssh_host (workspace 127.0.0.1:15037)."
echo "Logs: $HOME/Library/Logs/coder-adb.log"
