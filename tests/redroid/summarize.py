#!/usr/bin/env python3
"""Summarize validation metrics without conflating idle and task capacity."""
import json
from pathlib import Path
import sys


def counters(text):
    return {x.split()[0]: int(x.split()[1]) for x in text.splitlines()}


def cpu_sample(first, last):
    a = list(map(int, first.splitlines()[0].split()[1:9]))
    b = list(map(int, last.splitlines()[0].split()[1:9]))
    d = [y-x for x,y in zip(a,b)]
    total = sum(d)
    return (100*(total-d[3]-d[4])/total if total else 0,
            100*d[4]/total if total else 0)


for path in sorted(Path(sys.argv[1]).glob('stage*/summary.json')):
    summary = json.loads(path.read_text())
    if summary['errors']:
        continue
    metrics = json.loads((path.parent/'metrics.json').read_text())
    s = metrics['samples']
    duration = s[-1]['at'] - s[0]['at']
    parent = '/sys/fs/cgroup/redroid.slice/redroid-fleet.slice'
    first, last = (x['cgroups'][parent] for x in (s[0],s[-1]))
    a,b = (counters(x['cpu.stat']) for x in (first,last))
    host_cpu = [cpu_sample(x['host']['stat'],y['host']['stat'])[0] for x,y in zip(s,s[1:])]
    throttle = []
    for key, value in s[-1]['cgroups'].items():
        if key == parent or key not in s[0]['cgroups'] or not key.endswith('.scope'):
            continue
        ca=counters(s[0]['cgroups'][key]['cpu.stat']);cb=counters(value['cpu.stat'])
        periods=cb['nr_periods']-ca['nr_periods']
        throttle.append(100*(cb['nr_throttled']-ca['nr_throttled'])/periods if periods else 0)
    row=dict(stage=path.parent.name, devices=summary['count'], rounds=summary['rounds'],
             wall_seconds=round(duration,1), median_task_s=round(summary['median'],3), p95_task_s=round(summary['p95'],3),
             fleet_avg_cores=round((b['usage_usec']-a['usage_usec'])/1e6/duration,2),
             host_avg_cpu_pct=round(cpu_sample(s[0]['host']['stat'],s[-1]['host']['stat'])[0],1),
             host_peak_cpu_pct=round(max(host_cpu),1),
             host_iowait_pct=round(cpu_sample(s[0]['host']['stat'],s[-1]['host']['stat'])[1],2),
             fleet_peak_gib=round(max(int(x['cgroups'][parent]['memory.current']) for x in s)/1024**3,2),
             host_min_available_gib=round(min(int(next(v.split()[1] for v in x['host']['meminfo'].splitlines() if v.startswith('MemAvailable:'))) for x in s)/1024**2,2),
             disk_min_free_gib=round(min(int(x['disk_free'].splitlines()[1].split()[3]) for x in s)/1024**3,2),
             fleet_throttled_periods=b['nr_throttled']-a['nr_throttled'],
             max_device_throttled_period_pct=round(max(throttle,default=0),1),
             memory_events={k:v-counters(first['memory.events'])[k] for k,v in counters(last['memory.events']).items()},
             errors=summary['errors'])
    print(json.dumps(row))
