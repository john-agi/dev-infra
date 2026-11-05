#!/usr/bin/env python3
"""Host-only Android readiness checks with recorded failure responses."""
import ast
import importlib.util
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / 'fixtures/readiness'
SPEC = importlib.util.spec_from_file_location('fleet', ROOT / 'templates/gcp-dev/redroid/fleet.py')
f = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(f)


def png():
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\0\0\0\0')) + chunk(b'IEND', b''))


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.responses = {
            'boot': (0, '1\npackage:/system/framework/framework-res.apk\nfleet-adb-ok\n', ''),
            'prediction': (0, '0\n', ''),
            'window': (0, 'WINDOW MANAGER WINDOWS (dumpsys window windows)\n  Window #0 Window{launcher}\n', ''),
            'display': (0, png(), b''),
        }
        self.calls = []

    def sleep(self, seconds):
        self.now += seconds

    def adb(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if args[0] == 'connect':
            return subprocess.CompletedProcess(args, 0, 'already connected', '')
        self.assertEqual(args[:2], ('-s', '127.0.0.1:15558'))
        if args[2:] == ('exec-out', 'screencap', '-p'):
            kind = 'display'
        elif args[2:] == ('shell', 'dumpsys', 'window', 'windows'):
            kind = 'window'
        elif args[2:] == ('shell', 'getprop', 'debug.sf.predict_hwc_composition_strategy'):
            kind = 'prediction'
        else:
            self.assertEqual(args[2:], ('shell', 'getprop sys.boot_completed; cmd package path android; echo fleet-adb-ok'))
            kind = 'boot'
        reply = self.responses[kind]
        if isinstance(reply, Exception):
            self.now += kwargs['timeout']
            raise reply
        return subprocess.CompletedProcess(args, *reply)

    def ready(self, seconds=1):
        with patch.object(f, 'adb', side_effect=self.adb), \
                patch.object(f.time, 'monotonic', side_effect=lambda: self.now), \
                patch.object(f.time, 'sleep', side_effect=self.sleep):
            f.ready(4, seconds=seconds)

    def test_missing_window_service_refuses_healthy_boot_and_package(self):
        self.responses['window'] = (0, '', (FIXTURES / 'window-missing.stderr').read_text())
        with self.assertRaisesRegex(RuntimeError, "Can't find service: window"):
            self.ready()
        self.assertFalse(any(args[2:] == ('exec-out', 'screencap', '-p') for args, _ in self.calls))

    def test_rc_zero_display_error_refuses_healthy_window(self):
        data = (FIXTURES / 'display-error.stdout').read_bytes()
        self.assertEqual(len(data), 35)
        self.responses['display'] = (0, data, b'')
        with self.assertRaisesRegex(RuntimeError, 'Failed to get ID for any displays'):
            self.ready()

    def test_healthy_readiness_checks_window_and_binary_display(self):
        self.ready()
        self.assertEqual(len(self.calls), 5)
        self.assertFalse(self.calls[-1][1]['text'])

    def test_empty_malformed_truncated_and_stderr_responses_refuse(self):
        controls = [
            ('boot', (0, self.responses['boot'][1], 'package warning')),
            ('boot', (1, self.responses['boot'][1], '')),
            ('boot', (0, '0\npackage:/system/framework/framework-res.apk\nfleet-adb-ok', '')),
            ('prediction', (1, '0\n', '')),
            ('prediction', (0, '0\n', 'getprop warning')),
            ('window', (0, '', '')),
            ('window', (0, 'random text', '')),
            ('window', (1, self.responses['window'][1], '')),
            ('window', (0, self.responses['window'][1] + "*** SERVICE 'window' DUMP TIMEOUT (2s) EXPIRED ***", '')),
            ('display', (0, b'', b'')),
            ('display', (0, png()[:-1], b'')),
            ('display', (0, png(), b'display warning')),
            ('display', (1, png(), b'')),
        ]
        for kind, response in controls:
            with self.subTest(kind=kind, response=response):
                self.setUp()
                self.responses[kind] = response
                with self.assertRaises(RuntimeError):
                    self.ready()

    def test_composition_prediction_left_on_fails_without_waiting(self):
        for value in ('\n', '1\n', 'true\n'):
            with self.subTest(value=value):
                self.setUp()
                self.responses['prediction'] = (0, value, '')
                with self.assertRaisesRegex(RuntimeError, 'redroid-fleet recreate 4'):
                    self.ready(seconds=60)
                self.assertEqual(self.now, 0)
                self.assertFalse(any(args[2:] == ('shell', 'dumpsys', 'window', 'windows')
                                     for args, _ in self.calls))

    def test_timeout_and_wait_fit_remaining_budget(self):
        self.responses['window'] = subprocess.TimeoutExpired('dumpsys', 1)
        with self.assertRaisesRegex(RuntimeError, 'window'):
            self.ready()
        self.assertLessEqual(self.now, 1)
        self.assertTrue(all(kwargs['timeout'] <= 1 for _, kwargs in self.calls))

    def test_expired_budget_issues_no_commands(self):
        with self.assertRaises(RuntimeError):
            self.ready(seconds=0)
        self.assertEqual(self.calls, [])

    def test_timeout_diagnostic_retains_bounded_stdout_and_stderr(self):
        self.responses['window'] = subprocess.TimeoutExpired(
            'dumpsys', 1, output=b'O' * 4096, stderr=b'E' * 4096)
        with self.assertRaises(RuntimeError) as raised:
            self.ready()
        message = str(raised.exception)
        self.assertIn('O' * 256, message)
        self.assertIn('E' * 256, message)
        self.assertNotIn('O' * 257, message)
        self.assertNotIn('E' * 257, message)

    def test_transient_window_failure_can_recover_within_budget(self):
        good = self.responses['window']
        self.responses['window'] = (0, '', "Can't find service: window\n")
        def settle(seconds):
            self.sleep(seconds)
            self.responses['window'] = good
        with patch.object(f, 'adb', side_effect=self.adb), \
                patch.object(f.time, 'monotonic', side_effect=lambda: self.now), \
                patch.object(f.time, 'sleep', side_effect=settle):
            f.ready(4, seconds=5)
        self.assertEqual(self.now, 2)
        self.assertEqual(len(self.calls), 9)

    def test_expiry_after_successful_capture_cannot_report_ready(self):
        original = self.adb
        def slow_capture(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[2:] == ('exec-out', 'screencap', '-p'):
                self.now = 1
            return result
        with patch.object(f, 'adb', side_effect=slow_capture), \
                patch.object(f.time, 'monotonic', side_effect=lambda: self.now), \
                patch.object(f.time, 'sleep', side_effect=self.sleep):
            with self.assertRaisesRegex(RuntimeError, 'display: timed out'):
                f.ready(4, seconds=1)

    def test_png_checks_crc_dimensions_and_complete_framing(self):
        valid = png()
        zero_width = bytearray(valid)
        zero_width[16:20] = b'\0' * 4
        zero_width[29:33] = struct.pack('!I', zlib.crc32(zero_width[12:29]))
        self.assertTrue(f.complete_png(valid))
        for data in (b'', valid[:-12], valid + b'extra', valid[:8] + valid[33:],
                     valid[:33] + valid[-12:], valid[:40] + b'X' + valid[41:], bytes(zero_width)):
            with self.subTest(data=data):
                self.assertFalse(f.complete_png(data))

    def test_adb_startup_and_command_share_the_remaining_deadline(self):
        def run(command, **kwargs):
            self.assertLessEqual(kwargs['timeout'], 1 - self.now)
            self.now += 0.4
            return subprocess.CompletedProcess(command, 0, b'', b'')
        with patch.object(f, '_adb_started', False), \
                patch.object(f.time, 'monotonic', side_effect=lambda: self.now), \
                patch.object(f.subprocess, 'run', side_effect=run) as calls:
            f.adb('-s', f.serial(4), 'exec-out', 'screencap', '-p',
                  deadline=1, timeout=10, capture=True, text=False)
        self.assertEqual(len(calls.call_args_list), 2)
        start, capture = calls.call_args_list
        self.assertEqual(start.args[0][1:], ['-L', 'tcp:5038', 'start-server'])
        self.assertNotIn('ADB_SERVER_SOCKET', start.kwargs['env'])
        self.assertEqual(capture.args[0][1:5], ['-H', '127.0.0.1', '-P', '5038'])
        self.assertFalse(capture.kwargs['text'])

    def test_startup_exhausting_deadline_cannot_start_capture(self):
        def run(command, **kwargs):
            self.now = 1
            return subprocess.CompletedProcess(command, 0, b'', b'')
        with patch.object(f, '_adb_started', False), \
                patch.object(f.time, 'monotonic', side_effect=lambda: self.now), \
                patch.object(f.subprocess, 'run', side_effect=run) as calls:
            with self.assertRaises(subprocess.TimeoutExpired):
                f.adb('-s', f.serial(4), 'exec-out', 'screencap', '-p', deadline=1)
        self.assertEqual(calls.call_count, 1)

    def test_busy_startup_lock_respects_deadline_without_native_calls(self):
        with f._adb_lock, patch.object(f.subprocess, 'run') as run:
            with self.assertRaisesRegex(subprocess.TimeoutExpired, 'startup lock'):
                f.adb('-s', f.serial(4), 'get-state', deadline=time.monotonic() + 0.01)
        run.assert_not_called()


class HealthcheckTests(unittest.TestCase):
    def healthcheck(self, window, code=0):
        compose = (ROOT / 'templates/gcp-dev/redroid/compose.yaml').read_text()
        line = next(line for line in compose.splitlines() if line.strip().startswith('test:'))
        command = ast.literal_eval(line.split('test:', 1)[1].strip())[1].replace('$$', '$')
        with tempfile.TemporaryDirectory() as directory:
            bindir = Path(directory)
            (bindir / 'getprop').write_text('#!/bin/sh\ncase "$1" in sys.boot_completed) echo 1;; init.svc.adbd) echo running;; esac\n')
            (bindir / 'dumpsys').write_text('#!/bin/sh\n[ "$*" = "-t 2 window windows" ] || exit 97\nprintf "%s" "$WINDOW_RESPONSE"\nexit "$WINDOW_CODE"\n')
            for path in bindir.iterdir():
                path.chmod(0o755)
            env = dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ['PATH'],
                       WINDOW_RESPONSE=window, WINDOW_CODE=str(code))
            return subprocess.run(['/bin/sh', '-c', command], env=env, capture_output=True, timeout=3)

    def test_boot_and_adbd_do_not_mask_missing_window_service(self):
        result = self.healthcheck((FIXTURES / 'window-missing.stderr').read_text())
        self.assertNotEqual(result.returncode, 0)

    def test_responsive_window_service_is_healthy(self):
        result = self.healthcheck('WINDOW MANAGER WINDOWS (dumpsys window windows)\n')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_empty_or_failed_window_dump_is_unhealthy(self):
        for output, code in [('', 0), ('WINDOW MANAGER WINDOWS (dumpsys window windows)\n', 1),
                             ("WINDOW MANAGER WINDOWS (dumpsys window windows)\n*** SERVICE 'window' DUMP TIMEOUT (2s) EXPIRED ***", 0)]:
            with self.subTest(output=output, code=code):
                self.assertNotEqual(self.healthcheck(output, code).returncode, 0)


if __name__ == '__main__':
    unittest.main()
