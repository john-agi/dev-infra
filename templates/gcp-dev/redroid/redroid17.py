#!/usr/bin/env python3
"""Operate provisioned, protected custom Android 17 devices; never create images."""
import argparse
import fcntl
import json
import sys
import subprocess
import fleet

IMAGE_R1 = 'sha256:cfe5c272ad10367dcfcab2f2b40db32fe721e4959a423d1c48fd07ce139f3153'
LIBUI_HASHES = {
    'system/lib': '18e4da09cca23608f624b922a402523ae23a9acc7df0c6f3a7e424246697a485',
    'system/lib64': 'a9fda532387c2bb3bd9bf99a09a43537a6b7b99875900656cd0292f95c1a8d22',
    'vendor/lib': 'b9f64fe5e861f757ed99c9e5bc8ba0b9f89e46256b25127da472134ba310fae6',
    'vendor/lib64': '1688de72c2a7932e54f43fa0aa516f60d7183efaeac8ef8a4368bae91a35a211',
}
DEVICES = {'cc': ('redroid17-cc', 5617, IMAGE_R1)}
# Add edge/r2 devices only after protected provisioning and Android validation.
# The original r2 has an unresolved early-init cgroup failure.


def inspect_device(key):
    name, _, image = DEVICES[key]
    result = fleet.call(['docker', 'inspect', name], capture=True, check=False)
    if result.returncode:
        raise RuntimeError(f'{name} is not provisioned; do not start a quarantined replacement')
    container, = json.loads(result.stdout)
    fleet.check_guard_config(container)
    host = container['HostConfig']
    bindings = host.get('PortBindings', {}).get('5555/tcp')
    if (container['Image'] != image
            or bindings != [{'HostIp': '127.0.0.1', 'HostPort': str(DEVICES[key][1])}]
            or host.get('CgroupParent') != 'redroid-fleet-cc.slice'
            or host.get('Memory') != 8 * 1024**3
            or host.get('MemorySwap') != 8 * 1024**3
            or host.get('NanoCpus') != 4 * 10**9
            or host.get('PidsLimit') != 2048):
        raise RuntimeError(f'{name} differs from the reviewed image, port or resource limits')
    if container['Config'].get('Entrypoint') != ['/guard-init']:
        raise RuntimeError('Custom Android requires the guarded entrypoint')
    mounts = {item['Destination']: item for item in container.get('Mounts', [])}
    for destination, source in (('/guard-init', '/etc/redroid/android17-init'),
            ('/guard-probe', '/etc/redroid/host-guard-probe'),
            ('/guard-probe32', '/etc/redroid/host-guard-probe32')):
        mount = mounts.get(destination, {})
        if mount.get('Source') != source or mount.get('RW') is not False:
            raise RuntimeError(f'{name} lacks the reviewed read-only {destination} mount')
    return container


def ready(key):
    container = inspect_device(key)
    if not container['State']['Running']:
        raise RuntimeError(f'{key} is stopped; use redroid17 start {key}')
    for probe in ('/guard-probe', '/guard-probe32'):
        fleet.call(['docker', 'exec', container['Id'], probe], timeout=15)
    pid = container['State']['Pid']
    profile = fleet.call(['sudo', '-n', 'cat', f'/proc/{pid}/attr/current'], capture=True).stdout.strip()
    status = fleet.call(['sudo', '-n', 'cat', f'/proc/{pid}/status'], capture=True).stdout
    if profile != f'{fleet.GUARD} (enforce)' or 'Seccomp:\t2\n' not in status:
        raise RuntimeError('Android PID 1 lost the host guard')
    name, port, _ = DEVICES[key]
    serial = f'127.0.0.1:{port}'
    # The legacy Redroid HWC2 driver also needs prediction disabled on API 37.
    def alive():
        return fleet.call(['docker', 'inspect', '--format', '{{.State.Running}}', container['Id']],
                          capture=True, timeout=5).stdout.strip() == 'true'
    fleet.ready(0, device_name=name, device_serial=serial, alive=alive)
    # Android's dynamic linker/APEX mounts must be ready before invoking toybox.
    for arch, expected in LIBUI_HASHES.items():
        digest = fleet.call(['docker', 'exec', container['Id'], '/system/bin/sha256sum',
                             f'/{arch}/libui.so'], capture=True, timeout=15).stdout.split()[0]
        if digest != expected:
            raise RuntimeError(f'Android 17 {arch}/libui.so differs from the reviewed compatibility build')
    fleet.call(['docker', 'exec', container['Id'], '/guard-init', '--check'], timeout=10)
    sdk = fleet.adb('-s', serial, 'shell', 'getprop', 'ro.build.version.sdk', capture=True).stdout.strip()
    if sdk != '37':
        raise RuntimeError(f'Expected custom Android 17 / API 37, found API {sdk}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'start', 'stop', 'ready', 'adb', 'logs', 'env'))
    parser.add_argument('device', choices=DEVICES, nargs='?', default='cc')
    parser.add_argument('args', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if sys.platform != 'linux':
        parser.error('Run inside the Coder Linux workspace')
    name, port, image = DEVICES[args.device]
    serial = f'127.0.0.1:{port}'
    if args.action == 'env':
        print(f'export ADB_SERVER_SOCKET={fleet.ADB_SOCKET}\nexport ANDROID_ADB_SERVER_PORT=5038\n'
              f'export ANDROID_SERIAL={serial}\nunset ADB_SERVER_HOST')
        return 0
    container = inspect_device(args.device)
    if args.action == 'status':
        print(name, serial, container['State']['Status'], 'protected custom Android 17')
    elif args.action == 'ready':
        ready(args.device)
    elif args.action == 'logs':
        fleet.call(['docker', 'logs', '--tail=200', container['Id']])
    elif args.action == 'adb':
        if not container['State']['Running']:
            raise RuntimeError('Device is stopped')
        fleet.adb('connect', serial, capture=True)
        return fleet.adb('-s', serial, *args.args, check=False, timeout=None).returncode
    else:
        fleet.STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (fleet.STATE / 'management.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            container = inspect_device(args.device)
            if args.action == 'stop':
                if container['State']['Running']:
                    fleet.call(['docker', 'kill', '--signal=KILL', container['Id']], timeout=30)
            else:
                fleet.probe_guard(image)
                fleet.call(['systemctl', 'is-active', '--quiet', 'redroid-fleet.slice'])
                fleet.call(['systemctl', 'is-active', '--quiet', 'redroid-fleet-cc.slice'])
                started = not container['State']['Running']
                if started:
                    free = int(fleet.call(['sudo', '-n', 'python3', '-c',
                        'import shutil; print(shutil.disk_usage("/var/lib/docker").free)'], capture=True).stdout)
                    if free < 22 * 1024**3:
                        raise RuntimeError('Need 22 GiB disk reserve to start a device')
                    available = int(next(line.split()[1] for line in
                        fleet.Path('/proc/meminfo').read_text().splitlines()
                        if line.startswith('MemAvailable:'))) * 1024
                    if available < 24 * 1024**3:
                        raise RuntimeError('Need 16 GiB host reserve plus 8 GiB for the device')
                    fleet.call(['docker', 'start', container['Id']])
                try:
                    ready(args.device)
                except (RuntimeError, OSError, subprocess.SubprocessError, KeyboardInterrupt):
                    if started:
                        fleet.call(['docker', 'kill', '--signal=KILL', container['Id']],
                                   check=False, timeout=30)
                    raise
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f'error: {error}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
