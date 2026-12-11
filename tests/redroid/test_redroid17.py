"""Custom-device routing must fail closed instead of adopting old containers."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2] / 'templates/gcp-dev/redroid'
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location('redroid17', ROOT / 'redroid17.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
patch_spec = importlib.util.spec_from_file_location('patch17', ROOT / 'patch-android17.py')
patch17 = importlib.util.module_from_spec(patch_spec)
patch_spec.loader.exec_module(patch17)


class CustomDeviceTests(unittest.TestCase):
    def container(self):
        return {'Id': 'protected-id', 'Name': '/redroid17-cc', 'Image': r.IMAGE_R1,
                'Config': {'StopSignal': 'SIGKILL', 'Entrypoint': ['/guard-init']}, 'State': {'Running': False},
                'Mounts': [{'Destination': dest, 'Source': source, 'RW': False} for dest, source in
                    [('/guard-init', '/etc/redroid/android17-init'),
                     ('/guard-probe', '/etc/redroid/host-guard-probe'),
                     ('/guard-probe32', '/etc/redroid/host-guard-probe32')]],
                'HostConfig': {'SecurityOpt': ['apparmor=redroid-host-guard',
                    'seccomp=' + (ROOT / 'shutdown-seccomp.json').read_text()],
                    'RestartPolicy': {'Name': 'no'}, 'CgroupnsMode': 'private',
                    'CgroupParent': 'redroid-fleet-cc.slice', 'Memory': 8 * 1024**3,
                    'MemorySwap': 8 * 1024**3, 'NanoCpus': 4 * 10**9, 'PidsLimit': 2048,
                    'PortBindings': {'5555/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '5617'}]}}}

    def inspect(self, container):
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps([container]))
        with patch.object(r.fleet, 'call', return_value=result):
            return r.inspect_device('cc')

    def test_pinned_protected_device_is_accepted(self):
        self.assertEqual(self.inspect(self.container())['Id'], 'protected-id')

    def test_unreviewed_image_or_public_port_is_rejected(self):
        image = self.container()
        image['Image'] = 'sha256:unreviewed'
        with self.assertRaises(RuntimeError):
            self.inspect(image)
        port = self.container()
        port['HostConfig']['PortBindings']['5555/tcp'][0]['HostIp'] = '0.0.0.0'
        with self.assertRaises(RuntimeError):
            self.inspect(port)

    def test_missing_container_does_not_create_or_start_anything(self):
        result = subprocess.CompletedProcess([], 1, stdout='')
        with patch.object(r.fleet, 'call', return_value=result) as call:
            with self.assertRaises(RuntimeError):
                r.inspect_device('cc')
            call.assert_called_once_with(['docker', 'inspect', 'redroid17-cc'], capture=True, check=False)

    def test_quarantined_r2_is_not_an_available_device(self):
        self.assertNotIn('r2', r.DEVICES)

    def test_bpf_capability_is_added_only_to_netd_services(self):
        source = ('service unrelated /bin/other\n    capabilities CHOWN\n\n'
                  'service netd1shot /system/bin/netd oneshot\n    capabilities NET_ADMIN\n\n'
                  'service netd /system/bin/netd\n    capabilities NET_ADMIN\n')
        result = patch17.netd_capabilities(source)
        self.assertIn('    capabilities CHOWN\n', result)
        self.assertEqual(result.count('capabilities NET_ADMIN BPF\n'), 2)
        self.assertEqual(patch17.netd_capabilities(result), result)
        with self.assertRaises(RuntimeError):
            patch17.netd_capabilities('service different /bin/other\n    capabilities CHOWN\n')

    def test_headless_init_patch_is_idempotent_and_preserves_existing_init(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'init.rc').write_text('on init\n    write /dev/example 1\n')
            (root / 'init.rc').chmod(0o664)
            (root / 'netd.rc').write_text(
                'service netd1shot /system/bin/netd oneshot\n    capabilities NET_ADMIN\n'
                'service netd /system/bin/netd\n    capabilities NET_ADMIN\n')
            (root / 'allocator.rc').write_text(
                'service vendor.graphics.allocator /vendor/bin/hw/android.hardware.graphics.allocator-service.minigbm\n'
                '    class hal animation\n')
            (root / 'allocator.xml').write_text('<name>android.hardware.graphics.allocator</name>')
            (root / 'mapper.minigbm.xml').write_text('<fqname>@5.0/minigbm</fqname>')
            with patch.object(patch17.sys, 'argv', ['patch-android17.py', directory]):
                patch17.main()
                first = {p.name: p.read_text() for p in root.iterdir()}
                patch17.main()
                self.assertEqual(first, {p.name: p.read_text() for p in root.iterdir()})
            self.assertTrue(first['init.rc'].endswith('on init\n    write /dev/example 1\n'))
            self.assertEqual((root / 'init.rc').stat().st_mode & 0o777, 0o644)
            self.assertEqual(first['allocator.rc'].count('    disabled\n'), 1)
            self.assertEqual(first['mapper.minigbm.xml'], '<manifest version="1.0" type="device"/>\n')


if __name__ == '__main__':
    unittest.main()
