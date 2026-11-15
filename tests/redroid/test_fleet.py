#!/usr/bin/env python3
"""Safety regressions for fleet routing, persistence and bounded execution."""
import importlib.util
import os
import json
import time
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
                patch.object(f, 'call') as call:
            f.main()
            self.assertEqual([c.args[0] for c in call.call_args_list], [
                f.COMPOSE + ['stop', 'redroid-20'], f.COMPOSE + ['rm', '-f', 'redroid-20'],
                ['docker', 'volume', 'rm', 'redroid-data-20']])

    def test_recreate_does_not_remove_data(self):
        with tempfile.TemporaryDirectory() as d, patch.object(f, 'STATE', Path(d)), \
                patch.object(f.sys, 'platform', 'linux'), \
                patch.object(f.sys, 'argv', ['fleet', 'recreate', '2']), \
                patch.object(f, 'call') as call, patch.object(f, 'preflight'), patch.object(f, 'ready'):
            f.main()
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
        self.assertEqual(rendered['configs']['local-prop']['content'], f'{f.PREDICTION}=0\n')

    @unittest.skipUnless(Path('/proc/sys/kernel/random/boot_id').exists(), 'Linux lease identity')
    def test_keepalive_rejects_stale_and_reused_pid_leases(self):
        job = Path(__file__).resolve().parents[2] / 'templates/gcp-dev/workspace-keepalive.sh'
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            config = home / '.config/workspace-keepalive/env'
            config.parent.mkdir(parents=True)
            config.write_text('CODER_URL=http://unused.invalid\nWORKSPACE_ID=test\nCODER_TOKEN=test\n')
            bindir = home / 'bin'
            bindir.mkdir()
            curl = bindir / 'curl'
            body = json.dumps(dict(latest_build=dict(transition="start", status="running", deadline="2099-01-01T00:00:00Z")))
            curl.write_text("#!/usr/bin/env python3\nprint(" + repr(body) + ")\nprint(200)\n")
            curl.chmod(0o755)
            lease = home / '.local/state/redroid-fleet/runs/test.json'
            lease.parent.mkdir(parents=True)
            data = dict(pid=os.getpid(), start=Path(f'/proc/{os.getpid()}/stat').read_text().rsplit(')',1)[1].split()[19],
                        boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                        heartbeat=time.time(), expires=time.time()+300)
            env = dict(os.environ, HOME=d, PATH=str(bindir)+os.pathsep+os.environ['PATH'])
            for changes, accepted in [({}, True), ({'heartbeat': time.time()-181}, False),
                                      ({'expires': time.time()-1}, False), ({'start': '0'}, False),
                                      ({'boot': 'old-boot'}, False), ({'expires': time.time()+50000}, False)]:
                lease.write_text(json.dumps(dict(data, **changes)))
                r = subprocess.run(['bash', str(job), '--dry-run'], env=env, text=True, capture_output=True, check=True)
                self.assertEqual('bounded Redroid run(s)' in r.stdout, accepted, r.stdout)

    @unittest.skipUnless(Path('/proc/uptime').exists(), 'Linux /proc')
    def test_keepalive_counts_busy_agent_commands_not_wait_loops(self):
        # An agent blocked on a long command writes nothing to its log; the
        # command itself must keep the workspace up, but only while it works.
        job = Path(__file__).resolve().parents[2] / 'templates/gcp-dev/workspace-keepalive.sh'
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            config = home / '.config/workspace-keepalive/env'
            config.parent.mkdir(parents=True)
            config.write_text('CODER_URL=http://unused.invalid\nWORKSPACE_ID=test\nCODER_TOKEN=test\n')
            bindir = home / 'bin'
            bindir.mkdir()
            curl = bindir / 'curl'
            body = json.dumps(dict(latest_build=dict(transition="start", status="running", deadline="2099-01-01T00:00:00Z")))
            curl.write_text("#!/usr/bin/env python3\nprint(" + repr(body) + ")\nprint(200)\n")
            curl.chmod(0o755)
            (bindir / 'claude').symlink_to(shutil.which('bash'))  # process name "claude"
            env = dict(os.environ, HOME=d, PATH=str(bindir)+os.pathsep+os.environ['PATH'])
            wrap = f'bash -c "source {d}/.claude/shell-snapshots/snapshot-bash-1.sh 2>/dev/null; {{}}"; true'
            for command, counted in [('while :; do :; done', True), ('while :; do sleep 1; done', False)]:
                agent = subprocess.Popen([str(bindir / 'claude'), '-c', wrap.format(command)], start_new_session=True)
                try:
                    time.sleep(0.5)
                    run = lambda: subprocess.run(['bash', str(job), '--dry-run'], env=env, text=True,
                                                 capture_output=True, check=True).stdout
                    self.assertNotIn('Claude Code command', run())  # first sight: no average yet
                    time.sleep(11)
                    self.assertEqual('Claude Code command' in run(), counted)
                finally:
                    os.killpg(agent.pid, 9)
                    agent.wait()
                (home / '.local/state/workspace-keepalive/agent-cpu.json').unlink()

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
