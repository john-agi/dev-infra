#!/usr/bin/env python3
"""Run synthetic UI load, record host/cgroup pressure, and fail on probe errors.
Run one stage at a time: validate.py --count 4 --apk /path/fleet-smoke.apk --out /path/stage4
This does not measure production benchmark/model workload capacity.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import statistics
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

spec = importlib.util.spec_from_file_location('fleet', Path(__file__).resolve().parents[2] / 'templates/gcp-dev/redroid/fleet.py')
f = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f)


def shell(i, command):
    return f.adb('-s', f.serial(i), 'shell', command, capture=True, timeout=45).stdout


def xml(i):
    shell(i, 'uiautomator dump /sdcard/fleet-window.xml')
    return shell(i, 'cat /sdcard/fleet-window.xml')


def tap_node(i, root, attr, value):
    import re
    node = next(n for n in root.iter('node') if n.get(attr) == value)
    x1, y1, x2, y2 = map(int, re.findall(r'\d+', node.attrib['bounds']))
    shell(i, f'input tap {(x1+x2)//2} {(y1+y2)//2}')


def screenshot(i, path):
    r = subprocess.run([f.ADB, '-H', '127.0.0.1', '-P', '5038', '-s', f.serial(i),
                        'exec-out', 'screencap', '-p'], env=f.ENV, check=True, capture_output=True, timeout=45)
    assert r.stdout.startswith(b'\x89PNG\r\n\x1a\n'), 'invalid screenshot'
    path.write_bytes(r.stdout)


def probe(i, apk, out, rounds):
    start = time.monotonic()
    f.ready(i)
    f.adb('-s', f.serial(i), 'install', '-r', apk, capture=True, timeout=90)
    component = 'company.theagi.fleetsmoke/.MainActivity'
    launch = shell(i, f'am start -W -n {component}')
    assert 'Status: ok' in launch, launch
    root = ET.fromstring(xml(i))
    tap_node(i, root, 'class', 'android.widget.EditText')
    # Clear the input without changing persisted data until the Save tap.
    # Select all using a key combination supported by Android input.
    shell(i, 'input keycombination 113 29; input keyevent 67')
    marker = f'fleet{i:02d}-{int(time.time())}'
    shell(i, f'input text {marker}; input keyevent 111')
    root = ET.fromstring(xml(i))
    tap_node(i, root, 'class', 'android.widget.Button')
    view = xml(i)
    assert f'Saved: {marker}' in view, view
    # Network from Android application UID (DNS + TLS + HTTP), not root ping alone.
    for _ in range(8):
        if 'HTTPS 200' in view:
            break
        time.sleep(2)
        view = xml(i)
    assert 'HTTPS 200' in view, view
    (out / f'{i:02d}-ui.xml').write_text(view)
    screenshot(i, out / f'{i:02d}.png')
    timings = []
    for _ in range(rounds):
        t = time.monotonic()
        launch = shell(i, f'am force-stop company.theagi.fleetsmoke; am start -W -n {component}')
        assert 'Status: ok' in launch, launch
        shell(i, 'input tap 360 240')
        screenshot(i, out / f'{i:02d}.png')
        assert shell(i, 'getprop sys.boot_completed').strip() == '1'
        timings.append(time.monotonic() - t)
    persisted = shell(i, 'run-as company.theagi.fleetsmoke cat shared_prefs/probe.xml')
    assert marker in persisted
    crashes = shell(i, 'logcat -b crash -d -t 300')
    (out / f'{i:02d}-crash.txt').write_text(crashes)
    events = shell(i, 'logcat -b events -d -s am_anr:I am_crash:I')
    (out / f'{i:02d}-events.txt').write_text(events)
    assert 'am_anr' not in events and 'am_crash' not in events, events
    assert 'FATAL EXCEPTION' not in crashes and 'Fatal signal' not in crashes, crashes
    return dict(device=i, marker=marker, seconds=time.monotonic()-start, task_seconds=timings)


def sample():
    host = {p: Path('/proc/' + p).read_text() for p in ['stat', 'meminfo', 'loadavg', 'diskstats', 'pressure/cpu', 'pressure/memory', 'pressure/io']}
    cgroups = {}
    root = Path('/sys/fs/cgroup/redroid.slice/redroid-fleet.slice')
    for p in [root / 'cpu.stat', *root.glob('docker-*.scope/cpu.stat')]:
        cgroups[str(p.parent)] = {x: (p.parent / x).read_text() for x in ['cpu.stat', 'memory.current', 'memory.events'] if (p.parent / x).exists()}
    return dict(at=time.time(), host=host, cgroups=cgroups,
                disk_free=f.call(['df', '-B1', '/'], capture=True).stdout)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--count', type=f.device_id, required=True)
    p.add_argument('--apk', required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--rounds', type=int, default=10)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=False)
    done = threading.Event()
    samples = []
    def monitor():
        while not done.is_set():
            samples.append(sample())
            done.wait(2)
    t = threading.Thread(target=monitor)
    t.start()
    results = []
    errors = []
    before = f.inspect()
    try:
        with ThreadPoolExecutor(max_workers=a.count) as pool:
            jobs = {i: pool.submit(probe, i, a.apk, a.out, a.rounds) for i in range(1, a.count+1)}
            for i, job in jobs.items():
                try:
                    result = job.result()
                    results.append(result)
                    print(json.dumps(result), flush=True)
                except Exception as e:
                    import traceback
                    errors.append(dict(device=i, error=repr(e), traceback=traceback.format_exc()))
                    print(f'Device {i} FAILED: {e}', flush=True)
    finally:
        done.set()
        t.join()
        samples.append(sample())
        after = f.inspect()
        for c in after:
            if c['State']['OOMKilled'] or c['RestartCount'] or not c['State']['Running']:
                errors.append(dict(container=c['Name'], state=c['State'], restarts=c['RestartCount']))
        (a.out / 'metrics.json').write_text(json.dumps(dict(samples=samples, before=before, after=after)))
        durations = sorted(v for r in results for v in r['task_seconds'])
        summary = dict(count=a.count, rounds=a.rounds, results=results, errors=errors,
                       median=statistics.median(durations) if durations else None,
                       p95=durations[int((len(durations)-1)*.95)] if durations else None)
        (a.out / 'summary.json').write_text(json.dumps(summary, indent=2))
        print(json.dumps({k:v for k,v in summary.items() if k != 'results'}), flush=True)
    return bool(errors)


if __name__ == '__main__':
    raise SystemExit(main())
