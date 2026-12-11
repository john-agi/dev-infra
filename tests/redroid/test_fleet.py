#!/usr/bin/env python3
"""Safety regressions for fleet routing, persistence and bounded execution."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('fleet', Path(__file__).resolve().parents[2] / 'templates/gcp-dev/redroid/fleet.py')
f = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f)


class FleetTests(unittest.TestCase):
    def test_every_device_has_unique_local_serial(self):
        self.assertEqual(len({f.serial(i) for i in range(1,21)}), 20)
        self.assertEqual(f.serial(1), '127.0.0.1:15555')
        self.assertEqual(f.serial(20), '127.0.0.1:15574')
        for value in ('0', '21', '-1'):
            with self.assertRaises(Exception):
                f.device_id(value)

    def test_adb_never_inherits_mac_endpoint(self):
        self.assertEqual(f.ENV['ADB_SERVER_SOCKET'], 'tcp:127.0.0.1:5038')
        self.assertNotIn('ANDROID_SERIAL', f.ENV)
        self.assertNotIn('ADB_SERVER_HOST', f.ENV)
        with patch.object(f, '_adb_started', False), patch.object(f.subprocess, 'run') as run:
            f.adb('-s', f.serial(1), 'shell', 'true')
            start, command = run.call_args_list
            self.assertEqual(start.args[0][1:], ['-L', 'tcp:5038', 'start-server'])
            self.assertNotIn('ADB_SERVER_SOCKET', start.kwargs['env'])
            self.assertEqual(command.args[0][1:5], ['-H', '127.0.0.1', '-P', '5038'])

    def test_wrong_reset_confirmation_does_not_call_docker(self):
        with tempfile.TemporaryDirectory() as d, patch.object(f, 'STATE', Path(d)), \
                patch.object(f.sys, 'platform', 'linux'), \
                patch.object(f.sys, 'argv', ['fleet', 'reset', '1', '--confirm', 'redroid-02']), \
                patch.object(f, 'call') as call:
            with self.assertRaises(SystemExit):
                f.main()
            call.assert_not_called()

    def test_reset_removes_only_confirmed_device_volume(self):
        with tempfile.TemporaryDirectory() as d, patch.object(f, 'STATE', Path(d)), \
                patch.object(f.sys, 'platform', 'linux'), \
                patch.object(f.sys, 'argv', ['fleet', 'reset', '20', '--confirm', 'redroid-20']), \
                patch.object(f, 'call') as call, patch.object(f, 'stop_devices') as stop:
            f.main()
            stop.assert_called_once_with([20])
            self.assertEqual([c.args[0] for c in call.call_args_list], [
                f.COMPOSE + ['rm', '-f', 'redroid-20'],
                ['docker', 'volume', 'rm', 'redroid-data-20']])

    def test_recreate_does_not_remove_data(self):
        with tempfile.TemporaryDirectory() as d, patch.object(f, 'STATE', Path(d)), \
                patch.object(f.sys, 'platform', 'linux'), \
                patch.object(f.sys, 'argv', ['fleet', 'recreate', '2']), \
                patch.object(f, 'call') as call, patch.object(f, 'preflight'), patch.object(f, 'ready'), \
                patch.object(f, 'stop_devices') as stop:
            f.main()
            stop.assert_called_once_with([2])
            self.assertEqual(call.call_args.args[0][-6:],
                             ['up', '-d', '--pull', 'never', '--force-recreate', 'redroid-02'])

    @unittest.skipUnless(shutil.which('docker'), 'Docker Compose renders the merged services')
    def test_every_device_starts_with_composition_prediction_off(self):
        compose = Path(__file__).resolve().parents[2] / 'templates/gcp-dev/redroid/compose.yaml'
        rendered = json.loads(subprocess.run(
            ['docker', 'compose', '--project-name', 'redroid-config-test', '--file', str(compose),
             'config', '--format', 'json'], capture_output=True, text=True, check=True, timeout=30).stdout)
        self.assertEqual(sorted(rendered['services']), [f.name(i) for i in range(1, 21)])
        for service in rendered['services'].values():
            self.assertEqual(service['configs'], [{'source': 'local-prop', 'target': '/data/local.prop'}])
            self.assertEqual(service['stop_signal'], 'SIGKILL')
            self.assertEqual(service['restart'], 'no')
            self.assertEqual(service['cgroup'], 'private')
            self.assertIn('apparmor=redroid-host-guard', service['security_opt'])
            self.assertIn('seccomp=/etc/redroid/shutdown-seccomp.json', service['security_opt'])
        self.assertEqual(rendered['configs']['local-prop']['content'], f'{f.PREDICTION}=0\n')

    def test_stop_kills_only_selected_running_devices(self):
        containers = [
            {'Id': 'one', 'Name': '/redroid-01', 'State': {'Running': True}},
            {'Id': 'two', 'Name': '/redroid-02', 'State': {'Running': False}},
            {'Id': 'three', 'Name': '/redroid-03', 'State': {'Running': True}},
        ]
        with patch.object(f, 'inspect', return_value=containers), patch.object(f, 'call') as call:
            f.stop_devices([1, 2])
            self.assertEqual(call.call_args.args[0], ['docker', 'kill', '--signal=KILL', 'one'])
            call.reset_mock()
            f.stop_devices([2])
            call.assert_not_called()

    def test_legacy_or_weakened_container_is_rejected(self):
        policy = json.loads((f.ROOT / 'shutdown-seccomp.json').read_text())
        safe = {'Name': '/redroid-01', 'Config': {'StopSignal': 'SIGKILL'},
                'HostConfig': {'SecurityOpt': ['apparmor=redroid-host-guard', 'seccomp=' + json.dumps(policy)],
                               'RestartPolicy': {'Name': 'no'}, 'CgroupnsMode': 'private'}}
        f.check_guard_config(safe)
        for field, value in [('SecurityOpt', ['label=disable']), ('RestartPolicy', {'Name': 'always'}),
                             ('PidMode', 'host'), ('CgroupnsMode', 'host')]:
            changed = json.loads(json.dumps(safe))
            changed['HostConfig'][field] = value
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                f.check_guard_config(changed)
        changed = json.loads(json.dumps(safe))
        changed['Config']['StopSignal'] = 'SIGTERM'
        with self.assertRaises(RuntimeError):
            f.check_guard_config(changed)

    def test_management_lock_prevents_concurrent_mutations(self):
        with tempfile.TemporaryDirectory() as d, patch.object(f, 'STATE', Path(d)), \
                patch.object(f.sys, 'platform', 'linux'), \
                patch.object(f.sys, 'argv', ['fleet', 'stop']), patch.object(f, 'call') as call:
            with (Path(d) / 'management.lock').open('w') as lock:
                f.fcntl.flock(lock, f.fcntl.LOCK_EX | f.fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    f.main()
                call.assert_not_called()


if __name__ == '__main__':
    unittest.main()
