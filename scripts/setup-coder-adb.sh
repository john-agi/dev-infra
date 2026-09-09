#!/bin/bash
# Select the loopback endpoint of the Mac's authenticated reverse SSH tunnel.
set -euo pipefail

python3 - <<'PY'
import pathlib
import re
import shutil
import time

home = pathlib.Path.home()
config = home / '.config/dev-infra/adb.env'
config.parent.mkdir(parents=True, exist_ok=True)
config.write_text('export ADB_SERVER_SOCKET=tcp:127.0.0.1:15037\n')
source = '[ ! -f "$HOME/.config/dev-infra/adb.env" ] || . "$HOME/.config/dev-infra/adb.env"'
stamp = time.strftime('%Y%m%d-%H%M%S')
for name in ['.bashrc', '.profile']:
    path = home / name
    old = path.read_text() if path.exists() else ''
    # Replace the previous direct connection to the old laptop, preserving
    # unrelated shell configuration. Keep backups for rollback.
    new = re.sub(r'^\s*export ADB_SERVER_SOCKET=.*\n?', '', old, flags=re.M)
    if source not in new:
        new = new.rstrip('\n') + '\n\n# dev-infra: USB ADB via the laptop SSH tunnel\n' + source + '\n'
    if new != old:
        if path.exists():
            shutil.copy2(path, path.with_name(f'{name}.pre-coder-adb-{stamp}'))
        path.write_text(new)
print(f'Configured {config}: tcp:127.0.0.1:15037')
print('Open a new shell or run: . "$HOME/.config/dev-infra/adb.env"')
PY
