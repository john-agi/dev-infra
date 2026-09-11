#!/bin/bash
# Select the Mac's direct Tailscale ADB endpoint.
# Setup and laptop requirements: docs/adb.md (relative to the repo root).
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <Mac-Tailscale-hostname-or-IPv4>" >&2
  exit 1
fi

python3 - "$1" <<'PY'
import pathlib
import re
import shutil
import sys
import time

host = sys.argv[1].rstrip('.')
if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', host):
    raise SystemExit('Expected a Tailscale hostname or IPv4 address, without a port.')
socket = f'tcp:{host}:5037'
stamp = time.strftime('%Y%m%d-%H%M%S')
home = pathlib.Path.home()
config = home / '.config/dev-infra/adb.env'
# Machine-local connection configuration only; this file contains no secrets.
config.parent.mkdir(parents=True, exist_ok=True)
env = f'export ADB_SERVER_SOCKET={socket}\n'
if not config.exists() or config.read_text() != env:
    if config.exists():
        shutil.copy2(config, config.with_name(f'adb.env.backup-{stamp}'))
    config.write_text(env)
source = '[ ! -f "$HOME/.config/dev-infra/adb.env" ] || . "$HOME/.config/dev-infra/adb.env"'
for name in ['.bashrc', '.profile']:
    path = home / name
    old = path.read_text() if path.exists() else ''
    # Replace the previous direct connection to the old laptop, preserving
    # unrelated shell configuration. Keep backups for rollback.
    new = re.sub(r'^\s*export ADB_SERVER_SOCKET=.*\n?', '', old, flags=re.M)
    new = new.replace('# dev-infra: USB ADB via the laptop SSH tunnel',
                      '# dev-infra: USB ADB via the laptop Tailscale address')
    if source not in new:
        new = new.rstrip('\n') + '\n\n# dev-infra: USB ADB via the laptop Tailscale address\n' + source + '\n'
    if new != old:
        if path.exists():
            shutil.copy2(path, path.with_name(f'{name}.pre-coder-adb-{stamp}'))
        path.write_text(new)
print(f'Configured {config}: {socket}')
print('Open a new shell or run: . "$HOME/.config/dev-infra/adb.env"')
PY
