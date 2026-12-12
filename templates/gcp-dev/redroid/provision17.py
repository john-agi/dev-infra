#!/usr/bin/env python3
"""One-time protected provisioning from a retained stopped custom container.

Refuses to replace an existing target. Images/data are never removed. Run on
the workspace after host setup; normal app sessions use redroid17 instead.
"""
import argparse
import hashlib
import io
import tarfile
import json
from pathlib import Path
import tempfile
import fleet
import redroid17


def copy_from(container, source, destination):
    fleet.call(['docker', 'cp', f'{container}:{source}', destination])


def replace_file(container, path, artifact):
    """Replace a file in the stopped container, keeping its owner and mode."""
    current = fleet.call(['docker', 'cp', f'{container}:/{path}', '-'], capture=True, text=False).stdout
    with tarfile.open(fileobj=io.BytesIO(current)) as archive:
        member, = archive.getmembers()
    if not member.isfile():
        raise RuntimeError(f'/{path} is not a regular file in {container}')
    data = artifact.read_bytes()
    member.size = len(data)
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as archive:
        archive.addfile(member, io.BytesIO(data))
    parent = str(Path('/', path).parent)
    fleet.call(['docker', 'cp', '-a', '-', f'{container}:{parent}'], input=stream.getvalue(), text=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', choices=redroid17.DEVICES, default='cc')
    parser.add_argument('--source-container', required=True,
                        help='retained stopped container of the device image, for its rc files')
    parser.add_argument('--agiagent-container',
                        help='retained stopped r1 container holding the privileged AGIAgent APK '
                             '(default: the source container)')
    parser.add_argument('--libui-dir', type=Path,
                        help='artifacts produced by build-libui17.sh for this image')
    parser.add_argument('--replaced-dir', type=Path,
                        help='reviewed rebuilt files at their container paths '
                             '(required when the device has replacements)')
    args = parser.parse_args()
    target, port, image = redroid17.DEVICES[args.device]
    libui_dir = args.libui_dir or Path.home() / ('.local/share/redroid17-libui'
                                                 + ('' if args.device == 'cc' else '-' + args.device))
    agiagent = args.agiagent_container or args.source_container
    if fleet.call(['docker', 'inspect', target], capture=True, check=False).returncode == 0:
        parser.error(f'{target} already exists; provisioning never replaces an active or retained target')
    volume = redroid17.VOLUMES[args.device]
    if fleet.call(['docker', 'volume', 'inspect', volume], capture=True, check=False).returncode == 0 \
            and args.device != 'cc':
        parser.error(f'{volume} already exists; a new device starts from an empty data volume')
    source, = json.loads(fleet.call(['docker', 'inspect', args.source_container], capture=True).stdout)
    if source['State']['Running'] or source['Image'] != image:
        parser.error(f'Source must be stopped and use the pinned {args.device} image')
    apk_source, = json.loads(fleet.call(['docker', 'inspect', agiagent], capture=True).stdout)
    if apk_source['State']['Running'] or apk_source['Image'] != redroid17.IMAGE_R1:
        parser.error('AGIAgent source must be a stopped container of the pinned r1 image')
    for arch, expected in redroid17.LIBUI[args.device].items():
        library = libui_dir / arch / 'libui.so'
        if not library.is_file() or hashlib.sha256(library.read_bytes()).hexdigest() != expected:
            parser.error(f'{library} differs from the validated Android 17 compatibility build')
    replaced = redroid17.REPLACED[args.device]
    if replaced and not args.replaced_dir:
        parser.error(f'{args.device} needs --replaced-dir with its reviewed rebuilt files')
    for path, expected in replaced.items():
        artifact = args.replaced_dir / path
        if not artifact.is_file() or hashlib.sha256(artifact.read_bytes()).hexdigest() != expected:
            parser.error(f'{artifact} differs from the reviewed build')
    fleet.probe_guard(image)
    for unit in ('redroid-fleet.slice', redroid17.SLICES[args.device]):
        fleet.call(['systemctl', 'is-active', '--quiet', unit])
    with tempfile.TemporaryDirectory(prefix='redroid17-provision-') as directory:
        work = Path(directory)
        copy_from(args.source_container, '/system/etc/init/hw/init.rc', work / 'init.rc')
        copy_from(args.source_container, '/system/etc/init/netd.rc', work / 'netd.rc')
        copy_from(args.source_container, '/vendor/etc/init/allocator.rc', work / 'allocator.rc')
        for fragment in ('allocator.xml', 'mapper.minigbm.xml'):
            copy_from(args.source_container, '/vendor/etc/vintf/manifest/' + fragment, work / fragment)
        copy_from(agiagent, '/system/system_ext/priv-app/AGIAgent', work / 'AGIAgent')
        copy_from(agiagent, '/system/system_ext/etc/permissions/privapp-permissions-agiagent.xml',
                  work / 'privapp-permissions-agiagent.xml')
        if args.device == 'r2':
            allowlist = work / 'privapp-permissions-agiagent.xml'
            granted = '        <permission name="android.permission.ACCESS_COMPUTER_CONTROL"/>\n'
            text = allowlist.read_text()
            if text.count(granted) != 1:
                raise RuntimeError('Unexpected AGIAgent privapp allowlist; review it before patching')
            allowlist.write_text(text.replace(
                granted, granted + '        <permission name="android.permission.REAL_GET_TASKS"/>\n'))
        fleet.call(['python3', fleet.ROOT / 'patch-android17.py', work])
        command = ['docker', 'create', '--name', target, '--pull=never', '--privileged',
                   '--label=dev-infra.redroid-guard=2026-12-11', '--restart=no', '--stop-signal=SIGKILL',
                   '--cgroupns=private', f'--cgroup-parent={redroid17.SLICES[args.device]}',
                   '--cpus=4', '--memory=8g', '--memory-swap=8g', f'--pids-limit={redroid17.PIDS[args.device]}',
                   *fleet.guard_options(), '--publish', f'127.0.0.1:{port}:5555',
                   '--mount', f'type=volume,src={volume},dst=/data',
                   '--log-opt=max-size=10m', '--log-opt=max-file=3', '--entrypoint=/guard-init']
        for source_name, destination in [('host-guard-probe', '/guard-probe'),
                                         ('host-guard-probe32', '/guard-probe32'),
                                         ('android17-init', '/guard-init')]:
            command += ['--mount', f'type=bind,src=/etc/redroid/{source_name},dst={destination},readonly']
        command += [image, 'androidboot.use_memfd=1', 'androidboot.redroid_gpu_mode=guest',
                    'androidboot.redroid_width=720', 'androidboot.redroid_height=1280',
                    'androidboot.redroid_dpi=320', 'androidboot.redroid_fps=15']
        fleet.call(command)
        for path, destination in [('init.rc', '/system/etc/init/hw/init.rc'),
                                  ('netd.rc', '/system/etc/init/netd.rc'),
                                  ('allocator.rc', '/vendor/etc/init/allocator.rc'),
                                  ('allocator.xml', '/vendor/etc/vintf/manifest/allocator.xml'),
                                  ('mapper.minigbm.xml', '/vendor/etc/vintf/manifest/mapper.minigbm.xml'),
                                  ('AGIAgent', '/system/system_ext/priv-app/'),
                                  ('privapp-permissions-agiagent.xml', '/system/system_ext/etc/permissions/')]:
            fleet.call(['docker', 'cp', work / path, f'{target}:{destination}'])
        for arch in redroid17.LIBUI[args.device]:
            fleet.call(['docker', 'cp', libui_dir / arch / 'libui.so',
                        f'{target}:/{arch}/libui.so'])
        for path in replaced:
            replace_file(target, path, args.replaced_dir / path)
    redroid17.inspect_device(args.device)
    print(f'Provisioned {args.device}, left stopped. Run redroid17 start {args.device}, '
          'then validate app-specific behavior.')


if __name__ == '__main__':
    main()
