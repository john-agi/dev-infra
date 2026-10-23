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
import uuid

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


def call(args, capture=False, check=True, timeout=120, **kwargs):
    return subprocess.run([str(a) for a in args], env=ENV, check=check,
                          capture_output=capture, text=True, timeout=timeout, **kwargs)


_adb_lock = threading.Lock()
_adb_started = False


def adb(*args, **kwargs):
    global _adb_started
    with _adb_lock:
        if not _adb_started:
            # ADB treats an explicit TCP hostname as remote and won't spawn a
            # server there. Bootstrap locally with tcp:5038 (loopback default).
            clean = {k: v for k, v in ENV.items() if k not in (
                'ADB_SERVER_SOCKET', 'ANDROID_ADB_SERVER_PORT', 'ADB_SERVER_PORT', 'ADB_SERVER_HOST')}
            subprocess.run([ADB, '-L', 'tcp:5038', 'start-server'], env=clean,
                           check=True, capture_output=True, timeout=20)
            _adb_started = True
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


def ready(i, seconds=240):
    end = time.monotonic() + seconds
    last = ''
    while time.monotonic() < end:
        try:
            adb('connect', serial(i), capture=True, check=False, timeout=8)
            r = adb('-s', serial(i), 'shell',
                    'getprop sys.boot_completed; cmd package path android; echo fleet-adb-ok',
                    capture=True, check=False, timeout=10)
            last = r.stdout.strip()
            if r.returncode == 0 and last.startswith('1\n') and 'package:' in last and last.endswith('fleet-adb-ok'):
                print(f'{name(i)} ready {serial(i)}', flush=True)
                return
        except subprocess.TimeoutExpired:
            pass
        time.sleep(2)
    raise RuntimeError(f'{name(i)} not ready after {seconds}s: {last}')


def preflight(ids):
    call(['systemctl', 'is-active', '--quiet', 'redroid-fleet.slice'])
    running = {x['Name'].lstrip('/') for x in inspect() if x['State']['Running']}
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
    keepalive = Path.home() / '.local/bin/workspace-keepalive'
    if not keepalive.is_file() or 'redroid-fleet/runs' not in keepalive.read_text():
        raise RuntimeError('Install the template keepalive with Redroid run support first')
    runs = STATE / 'runs'
    runs.mkdir(parents=True, exist_ok=True, mode=0o700)
    lease = runs / f'{uuid.uuid4().hex}.json'
    expiry = time.time() + minutes * 60
    proc = subprocess.Popen(command, env=ENV, start_new_session=True)
    def cancel(*_):
        raise KeyboardInterrupt
    previous = {s: signal.signal(s, cancel) for s in (signal.SIGTERM, signal.SIGINT)}
    started = Path(f'/proc/{os.getpid()}/stat').read_text().rsplit(')', 1)[1].split()[19]
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    try:
        last_check = 0
        while proc.poll() is None:
            now = time.time()
            if now >= expiry:
                raise TimeoutError(f'Run reached {minutes}-minute limit')
            tmp = lease.with_suffix('.tmp')
            tmp.write_text(json.dumps(dict(pid=os.getpid(), start=started, boot=boot,
                                           heartbeat=now, expires=expiry)))
            tmp.replace(lease)
            if now - last_check >= 60:
                # Fail closed if the deadline cannot be maintained.
                call([keepalive], timeout=55)
                last_check = now
            try:
                proc.wait(timeout=min(30, max(0.1, expiry - time.time())))
            except subprocess.TimeoutExpired:
                pass
        return proc.returncode
    finally:
        lease.unlink(missing_ok=True)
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
    s = sub.add_parser('run', help='bounded workload + workspace lease; use inside tmux')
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
            call(COMPOSE + ['stop', *map(name, a.devices)])
        elif a.action in ('restart', 'recreate'):
            preflight([a.device])
            cmd = ['restart'] if a.action == 'restart' else ['up', '-d', '--pull', 'never', '--force-recreate']
            call(COMPOSE + cmd + [name(a.device)])
            ready(a.device)
        elif a.action == 'reset':
            if a.confirm != name(a.device):
                p.error('--confirm must equal the exact device name, e.g. redroid-01')
            call(COMPOSE + ['stop', name(a.device)])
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
