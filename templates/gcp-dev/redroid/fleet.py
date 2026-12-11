#!/usr/bin/env python3
"""Local Redroid fleet. Python standard library + Docker Compose + SDK adb."""
import argparse
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import zlib

ROOT = Path(__file__).resolve().parent
STATE = Path.home() / '.local/state/redroid-fleet'
ADB_SOCKET = 'tcp:127.0.0.1:5038'
ENV = dict(os.environ, ADB_SERVER_SOCKET=ADB_SOCKET,
           ANDROID_ADB_SERVER_PORT='5038', ADB_SERVER_PORT='5038')
# Ignore environment that could redirect an otherwise local adb command.
ENV.pop('ANDROID_SERIAL', None)
ENV.pop('ADB_SERVER_HOST', None)
ADB = shutil.which('adb') or str(Path.home() / 'android-sdk/platform-tools/adb')
ENV['PATH'] = str(Path(ADB).parent) + os.pathsep + ENV.get('PATH', '')
COMPOSE = ['docker', 'compose', '--project-name', 'redroid-fleet',
           '--file', str(ROOT / 'compose.yaml')]
# Compose installs /data/local.prop to turn this off; see docs/redroid.md.
PREDICTION = 'debug.sf.predict_hwc_composition_strategy'
GUARD = 'redroid-host-guard'
SECCOMP = Path('/etc/redroid/shutdown-seccomp.json')
PROBE = Path('/etc/redroid/host-guard-probe')
STOCK_IMAGE = 'redroid/redroid@sha256:18eaf7058f1fbe17378106daa9c02936a7d293e71325db432462086854d9e9f0'


def guard_options():
    return ['--security-opt', f'apparmor={GUARD}',
            '--security-opt', f'seccomp={SECCOMP}']


def check_guard_config(container):
    """Refuse legacy containers even if a current Compose file is safe."""
    host = container['HostConfig']
    options = host.get('SecurityOpt') or []
    policies = [x.split('=', 1)[1] for x in options if x.startswith('seccomp=')]
    expected = json.loads((ROOT / 'shutdown-seccomp.json').read_text())
    try:
        policy_ok = len(policies) == 1 and json.loads(policies[0]) == expected
    except (ValueError, TypeError):
        policy_ok = False
    if (f'apparmor={GUARD}' not in options or not policy_ok
            or container['Config'].get('StopSignal') != 'SIGKILL'
            or host.get('RestartPolicy', {}).get('Name') != 'no'
            or host.get('PidMode') == 'host' or host.get('CgroupnsMode') != 'private'):
        raise RuntimeError(f'{container["Name"]} lacks reviewed host protection; '
                           'do not start it directly. Recreate through the managed runtime.')


def probe_guard(image):
    """Only the static probe runs; Android init never runs in this container."""
    if json.loads(SECCOMP.read_text()) != json.loads((ROOT / 'shutdown-seccomp.json').read_text()):
        raise RuntimeError('Installed seccomp policy differs; run managed host setup')
    for binary in (PROBE, PROBE.with_name('host-guard-probe32')):
        call(['docker', 'run', '--rm', '--pull=never', '--privileged', '--network=none',
              '--restart=no', *guard_options(), '--mount',
              f'type=bind,src={binary},dst=/guard-probe,readonly',
              '--entrypoint=/guard-probe', image], timeout=30)


def stop_devices(ids):
    selected = {name(i) for i in ids}
    running = [x['Id'] for x in inspect()
               if x['Name'].lstrip('/') in selected and x['State']['Running']]
    if running:
        call(['docker', 'kill', '--signal=KILL', *running], timeout=30)


def call(args, capture=False, check=True, timeout=120, text=True, **kwargs):
    return subprocess.run([str(a) for a in args], env=ENV, check=check,
                          capture_output=capture, text=text, timeout=timeout, **kwargs)


_adb_lock = threading.Lock()
_adb_started = False


def bounded_timeout(deadline: float | None, limit: float | None) -> float | None:
    if deadline is None:
        return limit
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired('readiness deadline', 0)
    return min(remaining, limit) if limit is not None else remaining


def adb(*args, deadline=None, **kwargs):
    global _adb_started
    lock_timeout = bounded_timeout(deadline, None)
    if not _adb_lock.acquire(timeout=lock_timeout if lock_timeout is not None else -1):
        raise subprocess.TimeoutExpired('ADB startup lock', lock_timeout)
    try:
        if not _adb_started:
            # ADB treats an explicit TCP hostname as remote and won't spawn a
            # server there. Bootstrap locally with tcp:5038 (loopback default).
            clean = {k: v for k, v in ENV.items() if k not in (
                'ADB_SERVER_SOCKET', 'ANDROID_ADB_SERVER_PORT', 'ADB_SERVER_PORT', 'ADB_SERVER_HOST')}
            subprocess.run([ADB, '-L', 'tcp:5038', 'start-server'], env=clean,
                           check=True, capture_output=True, timeout=bounded_timeout(deadline, 20))
            _adb_started = True
    finally:
        _adb_lock.release()
    if deadline is not None:
        kwargs['timeout'] = bounded_timeout(deadline, kwargs.get('timeout', 120))
    return call([ADB, '-H', '127.0.0.1', '-P', '5038', *args], **kwargs)


def serial(i):
    return f'127.0.0.1:{15554+i}'


def name(i):
    return f'redroid-{i:02d}'


def device_id(value):
    n = int(value)
    if not 1 <= n <= 20:
        raise argparse.ArgumentTypeError('device/count must be 1..20')
    return n


def inspect():
    ids = call(COMPOSE + ['ps', '-aq'], capture=True).stdout.split()
    return json.loads(call(['docker', 'inspect', *ids], capture=True).stdout) if ids else []


def complete_png(data: bytes) -> bool:
    """Check PNG framing and chunk CRCs without interpreting the screen contents."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return False
    offset = 8
    image_data = False
    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset:offset + 4], 'big')
        kind = data[offset + 4:offset + 8]
        end = offset + 12 + size
        if end > len(data):
            return False
        payload = data[offset + 8:end - 4]
        if zlib.crc32(kind + payload) != int.from_bytes(data[end - 4:end], 'big'):
            return False
        if offset == 8:
            if kind != b'IHDR' or size != 13:
                return False
            if not int.from_bytes(payload[:4], 'big') or not int.from_bytes(payload[4:8], 'big'):
                return False
        elif kind == b'IHDR':
            return False
        if kind == b'IDAT' and size:
            image_data = True
        if kind == b'IEND':
            return size == 0 and image_data and end == len(data)
        offset = end
    return False


def ready(i: int, seconds: float = 240, *, device_name=None, device_serial=None,
          require_prediction=True, alive=None) -> None:
    device_name = device_name or name(i)
    device_serial = device_serial or serial(i)
    end = time.monotonic() + seconds
    last = 'deadline expired'
    probes = (
        ('boot/package', ('shell', 'getprop sys.boot_completed; cmd package path android; echo fleet-adb-ok'), False),
        ('prediction', ('shell', 'getprop', PREDICTION), False),
        ('window', ('shell', 'dumpsys', 'window', 'windows'), False),
        ('display', ('exec-out', 'screencap', '-p'), True),
    )
    while time.monotonic() < end:
        if alive is not None and not alive():
            raise RuntimeError(f'{device_name} exited during boot; inspect logs before another start')
        stage = 'ADB connect'
        try:
            adb('connect', device_serial, capture=True, check=False,
                timeout=bounded_timeout(end, 8), deadline=end)
            for stage, command, binary in probes:
                if stage == 'prediction' and not require_prediction:
                    continue
                r = adb('-s', device_serial, *command, capture=True, check=False,
                        timeout=bounded_timeout(end, 10), deadline=end, text=not binary)
                last = f'{stage}: rc={r.returncode}, stdout={r.stdout[:256]!r}, stderr={r.stderr[:256]!r}'
                if r.returncode != 0 or r.stderr:
                    break
                if stage == 'boot/package':
                    output = r.stdout.strip()
                    if not (output.startswith('1\n') and 'package:' in output and output.endswith('fleet-adb-ok')):
                        break
                elif stage == 'prediction':
                    # Init loads /data/local.prop before boot completes, so
                    # waiting cannot change this value during this boot.
                    if r.stdout.strip() != '0':
                        raise RuntimeError(
                            f'{device_name} has {PREDICTION}={r.stdout.strip()!r}, not 0; '
                            f'run `redroid-fleet recreate {i}` to install /data/local.prop')
                elif stage == 'window':
                    if (not r.stdout.lstrip().startswith('WINDOW MANAGER WINDOWS (dumpsys window windows)')
                            or 'DUMP TIMEOUT' in r.stdout):
                        break
                elif not complete_png(r.stdout):
                    break
            else:
                bounded_timeout(end, None)
                print(f'{device_name} ready {device_serial}', flush=True)
                return
        except subprocess.TimeoutExpired as error:
            stdout = error.stdout[:256] if error.stdout is not None else None
            stderr = error.stderr[:256] if error.stderr is not None else None
            last = f'{stage}: timed out; stdout={stdout!r}, stderr={stderr!r}'
        time.sleep(min(2, max(0, end - time.monotonic())))
    raise RuntimeError(f'{device_name} not ready after {seconds}s: {last}')


def preflight(ids, replacing=False):
    call(['systemctl', 'is-active', '--quiet', 'redroid-fleet.slice'])
    containers = inspect()
    if not replacing:
        for container in containers:
            if container['Name'].lstrip('/') in {name(i) for i in ids}:
                check_guard_config(container)
    probe_guard(STOCK_IMAGE)
    running = {x['Name'].lstrip('/') for x in containers if x['State']['Running']}
    missing = [i for i in ids if name(i) not in running]
    for i in missing:
        with socket.socket() as s:
            s.bind(('127.0.0.1', 15554+i))
    docker_root = call(['docker', 'info', '--format', '{{.DockerRootDir}}'], capture=True).stdout.strip()
    # The Docker root is root-only; statvfs via sudo doesn't enumerate any data.
    free = int(call(['sudo', '-n', 'python3', '-c',
                     'import shutil,sys; print(shutil.disk_usage(sys.argv[1]).free)',
                     docker_root], capture=True).stdout)
    required = (20 + 2 * len(missing)) * 1024**3
    if free < required:
        raise RuntimeError(f'Disk guard: {free / 1024**3:.1f} GiB free; need {required / 1024**3:.0f} GiB (20 GiB reserve + 2/new device)')
    available = int(next(x.split()[1] for x in Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:'))) * 1024
    if available < (16 + 2 * len(missing)) * 1024**3:
        raise RuntimeError('Memory guard: retain 16 GiB plus 2 GiB per new device')


def run_bounded(minutes, command):
    if command and command[0] == '--':
        command = command[1:]
    if not command or not 1 <= minutes <= 720:
        raise RuntimeError('run requires --minutes 1..720 -- COMMAND [ARGS]')
    expiry = time.time() + minutes * 60
    proc = subprocess.Popen(command, env=ENV, start_new_session=True)
    def cancel(*_):
        raise KeyboardInterrupt
    previous = {s: signal.signal(s, cancel) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        while proc.poll() is None:
            if time.time() >= expiry:
                raise TimeoutError(f'Run reached {minutes}-minute limit')
            try:
                proc.wait(timeout=min(30, max(0.1, expiry - time.time())))
            except subprocess.TimeoutExpired:
                pass
        return proc.returncode
    finally:
        # Kill remaining descendants even if their immediate parent exited.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            time.sleep(1)
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        for s, handler in previous.items():
            signal.signal(s, handler)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action', required=True)
    sub.add_parser('setup', help='install Binder boot config and fleet resource slice')
    sub.add_parser('pull', help='explicitly fetch the pinned digest')
    s = sub.add_parser('start', help='start devices 1..COUNT; never stops higher IDs')
    s.add_argument('count', type=device_id, nargs='?', default=1)
    for action in ('ready', 'restart', 'recreate', 'logs', 'reset'):
        s = sub.add_parser(action)
        s.add_argument('device', type=device_id)
        if action == 'reset':
            s.add_argument('--confirm', required=True, help='exact container name; ERASES that device data')
    s = sub.add_parser('stop')
    s.add_argument('devices', type=device_id, nargs='*', help='empty = all fleet devices')
    sub.add_parser('status')
    sub.add_parser('env', help='print environment for a dedicated runner subshell')
    s = sub.add_parser('adb')
    s.add_argument('device', type=device_id)
    s.add_argument('args', nargs=argparse.REMAINDER)
    s = sub.add_parser('run', help='time-limited workload; use inside tmux')
    s.add_argument('--minutes', type=int, required=True)
    s.add_argument('command', nargs=argparse.REMAINDER)
    a = p.parse_args()
    if sys.platform != 'linux':
        p.error('Run on the Coder Linux VM; use SSH forwarding for Mac viewing')
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    if a.action == 'env':
        print(f'export ADB_SERVER_SOCKET={ADB_SOCKET}\nexport ANDROID_ADB_SERVER_PORT=5038\nunset ANDROID_SERIAL ADB_SERVER_HOST')
        return 0
    if a.action == 'run':
        return run_bounded(a.minutes, a.command)
    if a.action == 'adb':
        adb('connect', serial(a.device), capture=True)
        return adb('-s', serial(a.device), *a.args, check=False, timeout=None).returncode
    if a.action == 'logs':
        return call(['docker', 'logs', '--tail', '200', name(a.device)], check=False).returncode
    if a.action == 'ready':
        ready(a.device)
        return 0
    if a.action == 'status':
        for x in sorted(inspect(), key=lambda c: c['Name']):
            state = x['State']
            i = int(x['Name'].split('-')[-1])
            print(name(i), serial(i), state['Status'], state.get('Health', {}).get('Status', '-') if state['Running'] else '-',
                  f'restarts={x["RestartCount"]}', f'oom={state["OOMKilled"]}')
        return 0
    with (STATE / 'management.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if a.action == 'setup':
            call(['sudo', '-n', 'bash', ROOT / 'setup-host.sh'])
        elif a.action == 'pull':
            call(COMPOSE + ['pull', '--policy', 'always', 'redroid-01'], timeout=900)
        elif a.action == 'start':
            ids = list(range(1, a.count + 1))
            preflight(ids)
            # Boot in small batches so cold starts don't swamp coding workloads.
            for offset in range(0, len(ids), 4):
                batch = ids[offset:offset+4]
                call(COMPOSE + ['up', '-d', '--pull', 'never', *map(name, batch)])
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                    list(pool.map(ready, batch))
        elif a.action == 'stop':
            stop_devices(a.devices or range(1, 21))
        elif a.action in ('restart', 'recreate'):
            stop_devices([a.device])
            preflight([a.device], replacing=True)
            call(COMPOSE + ['up', '-d', '--pull', 'never', '--force-recreate', name(a.device)])
            ready(a.device)
        elif a.action == 'reset':
            if a.confirm != name(a.device):
                p.error('--confirm must equal the exact device name, e.g. redroid-01')
            stop_devices([a.device])
            call(COMPOSE + ['rm', '-f', name(a.device)])
            call(['docker', 'volume', 'rm', f'redroid-data-{a.device:02d}'])
            print(f'{name(a.device)} reset; start it explicitly when needed')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except TimeoutError as e:
        print(f'error: {e}', file=sys.stderr)
        sys.exit(124)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f'error: {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
