#!/usr/bin/env bash
# Keeps the workspace from auto-stopping while work is happening on it:
# docs/orca-server.md#keep-alive.
# Coder extends its auto-stop deadline only for traffic through its own tunnel,
# and Orca clients connect over Tailscale, so Coder never sees them. A systemd
# user timer runs this every five minutes. If a Claude Code or Codex session
# recorded work, or someone typed in a terminal, in the last 10 minutes, it
# moves the Coder deadline to an hour from now. It never moves a deadline
# earlier. Bounded Redroid run leases also count (see docs/redroid.md), as do
# Claude Code commands (build, test, eval) that are busy using CPU, since an
# agent waiting on a command writes nothing to its log.
# A connected app, screen redraws, scheduled checks, and input to an
# agent's terminal don't count: an idle agent redraws its screen and can run
# checks on a timer, and a sleeping laptop briefly reconnects.
#
#   workspace-keepalive [--dry-run]   check once (what the timer runs)
#   workspace-keepalive install       install this job, its config, and the
#                                     timer; the gcp-dev template runs this on
#                                     every start with WORKSPACE_KEEPALIVE_*
set -euo pipefail

CONFIG="$HOME/.config/workspace-keepalive/env"
WORK_WINDOW_MINUTES="${WORK_WINDOW_MINUTES:-10}"
EXTEND_MINUTES="${EXTEND_MINUTES:-60}"
AGENT_CPU_PERCENT="${AGENT_CPU_PERCENT:-3}"
# Leave the deadline alone when it is already within this of the target, so
# the API is written about once per timer run at most.
SLACK_MINUTES=5

install_job() {
  : "${WORKSPACE_KEEPALIVE_CODER_URL:?set by the gcp-dev template}"
  : "${WORKSPACE_KEEPALIVE_WORKSPACE_ID:?set by the gcp-dev template}"
  : "${WORKSPACE_KEEPALIVE_TOKEN:?set by the gcp-dev template}"
  local bin="$HOME/.local/bin/workspace-keepalive" units="$HOME/.config/systemd/user"
  mkdir -p "$HOME/.local/bin" "$units" "$(dirname "$CONFIG")"
  # The owner session token is regenerated on every workspace start.
  (umask 077 && printf 'CODER_URL=%q\nWORKSPACE_ID=%q\nCODER_TOKEN=%q\n' \
    "${WORKSPACE_KEEPALIVE_CODER_URL%/}" "$WORKSPACE_KEEPALIVE_WORKSPACE_ID" \
    "$WORKSPACE_KEEPALIVE_TOKEN" > "$CONFIG")
  [[ $0 -ef $bin ]] || install -m 755 "$0" "$bin"
  cat > "$units/workspace-keepalive.service" <<'EOF'
[Unit]
Description=Extend the Coder workspace deadline while agents work or you type
[Service]
Type=oneshot
ExecStart=%h/.local/bin/workspace-keepalive
EOF
  cat > "$units/workspace-keepalive.timer" <<'EOF'
[Unit]
Description=Check for work every five minutes
[Timer]
OnActiveSec=1min
OnUnitActiveSec=5min
AccuracySec=30s
[Install]
WantedBy=timers.target
EOF
  [[ -f /var/lib/systemd/linger/$(id -un) ]] || sudo loginctl enable-linger "$(id -un)"
  export XDG_RUNTIME_DIR="/run/user/$(id -u)"
  for attempt in {1..30}; do
    systemctl --user show-environment >/dev/null 2>&1 && break
    sleep 1
  done
  systemctl --user daemon-reload
  systemctl --user enable --now workspace-keepalive.timer
  echo "workspace-keepalive installed; logs: journalctl --user -u workspace-keepalive"
}

# api METHOD PATH [JSON]: prints the response body, then the HTTP status on its
# own line. The token goes in through a file descriptor, not the command line.
api() {
  curl -sS --max-time 20 -X "$1" \
    -H @<(printf 'Coder-Session-Token: %s\n' "$CODER_TOKEN") \
    -H 'Content-Type: application/json' ${3:+--data "$3"} \
    -w '\n%{http_code}' "$CODER_URL/api/v2/$2"
}

join() { local IFS=';' s; s="$*"; echo "${s//;/; }"; }

fail() {
  echo "error: $1: HTTP $2 $(printf '%s' "$3" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin); print(d.get("message", ""), d.get("detail", ""))
except ValueError:
    pass
')" >&2
  exit 1
}

check() {
  local dry_run=${1:-}
  # shellcheck source=/dev/null
  . "$CONFIG"
  local now reasons=()
  now=$(date +%s)

  # Explicit bounded Redroid runs. Containers alone never count. Reject stale
  # heartbeats, reused PIDs, other boots, and leases longer than 12 hours.
  local fleet_runs
  fleet_runs=$(python3 - <<'PYLEASE'
import json, os, pathlib, time
now = time.time()
boot = pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()
count = 0
for path in (pathlib.Path.home() / '.local/state/redroid-fleet/runs').glob('*.json'):
    try:
        d = json.loads(path.read_text())
        stat = pathlib.Path(f'/proc/{int(d["pid"])}/stat')
        start = stat.read_text().rsplit(')', 1)[1].split()[19]
        if (stat.stat().st_uid == os.getuid() and d['boot'] == boot
                and d['start'] == start and 0 <= now - d['heartbeat'] <= 180
                and now < d['expires'] <= now + 12 * 3600):
            count += 1
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        continue
if count:
    print(f'{count} bounded Redroid run(s)')
PYLEASE
)
  [[ -z $fleet_runs ]] || reasons+=("$fleet_runs")

  # Agents: a Claude Code or Codex session log gained a timestamped entry
  # (prompt, reply, tool call, or tool result). Idle sessions write nothing.
  local logs=() dir agents
  for dir in "$HOME/.claude/projects" "$HOME/.codex/sessions"; do
    [[ -d $dir ]] && logs+=("$dir")
  done
  if (( ${#logs[@]} )); then
    agents=$({ find "${logs[@]}" -name '*.jsonl' -mmin "-$WORK_WINDOW_MINUTES" -print0 \
      2>/dev/null || true; } | python3 -c '
import json, os, sys, time
from datetime import datetime

now, window = time.time(), int(sys.argv[1]) * 60
work = []
for path in filter(None, sys.stdin.buffer.read().decode().split("\0")):
    try:
        with open(path, "rb") as f:
            first = f.readline(1 << 20)
            f.seek(max(0, os.path.getsize(path) - (1 << 20)))
            lines = f.read().splitlines()
    except OSError:  # removed since find listed it
        continue
    # Untimed lines, such as the totals Claude Code appends on exit, are
    # bookkeeping rather than work. Some timed entries, such as API requests,
    # have no directory; take it from the nearest entry that does.
    # A turn that a Claude Code scheduled task started does not count on its
    # own: a cron job checking for merged PRs every 20 minutes kept the VM up
    # all night. It counts once anything else arrives during it, such as a
    # typed message or an agent finishing. Agents it launches count through
    # their own logs.
    at = cwd = None
    scheduled = False
    for line in reversed(lines):
        try:
            entry = json.loads(line)
            at = at or datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        cwd = cwd or entry.get("cwd")
        # Walk back to what started the current turn: a prompt, input queued
        # while it ran, or a scheduled task firing before its prompt is logged.
        if entry.get("subtype") == "scheduled_task_fire":
            scheduled = True
        elif "promptSource" in entry:
            scheduled = "scheduledTaskId" in entry
        elif (entry.get("attachment") or {}).get("type") != "queued_command":
            continue
        break
    if at is None or now - at > window or scheduled:
        continue
    try:  # Codex records its directory once, in the first line.
        cwd = cwd or json.loads(first)["payload"]["cwd"]
    except (ValueError, TypeError, KeyError):
        pass
    agent = "Codex" if "/.codex/" in path else "Claude Code"
    work.append((at, agent, (cwd or "?").replace(os.path.expanduser("~"), "~", 1)))
if work:
    at, agent, cwd = max(work)
    more = f" ({len(work)} sessions)" if len(work) > 1 else ""
    print(f"{agent} in {cwd} {int(now - at) // 60}m ago{more}")
' "$WORK_WINDOW_MINUTES")
    [[ -z $agents ]] || reasons+=("$agents")
  fi

  # Agent commands: a Claude Code agent at any depth writes nothing to its log
  # while one of its commands runs, so a long build, test, or eval looks idle
  # above. Count a command Claude Code is running (foreground or background)
  # if its process tree averaged AGENT_CPU_PERCENT of a core since the last
  # check. Wait loops polling for something else (sleep, grep, pgrep, gh pr
  # checks) measured under 1% and don't count, so a forgotten watcher can't
  # keep the VM up. Commands running over 12 hours never count.
  local commands
  commands=$(python3 - "$AGENT_CPU_PERCENT" "$HOME/.local/state/workspace-keepalive/agent-cpu.json" <<'PYCPU'
import json, os, sys, time
threshold, state_path = float(sys.argv[1]), sys.argv[2]
hz, uid, now = os.sysconf('SC_CLK_TCK'), os.getuid(), time.time()
uptime = float(open('/proc/uptime').read().split()[0])
procs = {}
for pid in filter(str.isdigit, os.listdir('/proc')):
    try:
        if os.stat(f'/proc/{pid}').st_uid != uid:
            continue
        stat = open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()
        comm = open(f'/proc/{pid}/comm').read().strip()
        cmd = open(f'/proc/{pid}/cmdline', 'rb').read()
    except OSError:  # exited meanwhile
        continue
    # ppid; CPU of the process and of its finished children; start time.
    procs[int(pid)] = (int(stat[1]), sum(map(int, stat[11:15])), stat[19], comm, cmd)
children = {}
for pid, (ppid, *_) in procs.items():
    children.setdefault(ppid, []).append(pid)
# Claude Code runs each command in a shell that sources its shell snapshot.
marker = os.path.expanduser('~/.claude/shell-snapshots/snapshot-').encode()
cpu, where = {}, {}
for pid, (ppid, _, start, _, cmd) in procs.items():
    if (marker not in cmd
            or procs.get(ppid, (0, 0, '', ''))[3] != 'claude'
            or uptime - int(start) / hz > 12 * 3600):
        continue
    ticks, todo = 0, [pid]
    while todo:
        p = todo.pop()
        ticks += procs[p][1]
        todo += children.get(p, [])
    key = f'{pid}:{start}'
    cpu[key] = ticks
    try:
        where[key] = os.readlink(f'/proc/{pid}/cwd').replace(os.path.expanduser('~'), '~', 1)
    except OSError:
        where[key] = '?'
try:
    with open(state_path) as f:
        prev = json.load(f)
except (OSError, ValueError):
    prev = {}
busy = []
elapsed = now - prev.get('at', 0)
if 10 <= elapsed <= 900:  # otherwise the average is meaningless; next time
    for key, ticks in cpu.items():
        if key in prev.get('cpu', {}):
            percent = (ticks - prev['cpu'][key]) / hz / elapsed * 100
            if percent >= threshold:
                busy.append((percent, where[key]))
# Redroid run supervisors also call this every minute and stop their run if
# it fails, so overlapping checks each write their own temporary file, and a
# failed save only skips one average.
try:
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    tmp = f'{state_path}.{os.getpid()}.tmp'
    with open(tmp, 'w') as f:
        json.dump({'at': now, 'cpu': cpu}, f)
    os.replace(tmp, state_path)
except OSError:
    pass
if busy:
    percent, cwd = max(busy)
    more = f' ({len(busy)} commands)' if len(busy) > 1 else ''
    print(f'Claude Code command in {cwd} using {percent:.0f}% CPU{more}')
PYCPU
) || commands=''  # never fail the check (and a Redroid run) over this signal
  [[ -z $commands ]] || reasons+=("$commands")

  # Typing in any terminal on this machine: Orca, SSH, or tmux. Linux updates
  # a terminal's access time whenever a program reads input from it, and
  # programs only read when there is input. Terminals running Claude Code or
  # Codex are skipped: their logs above record what was typed, and they also
  # read input nobody typed, such as mouse and terminal reports, whenever an
  # Orca app reconnects.
  local -A foreground=()
  local tty stat comm
  while read -r tty stat comm; do
    [[ $stat == *+* ]] || continue
    case $comm in
      claude|codex) foreground[$tty]=$comm ;;
      *) foreground[$tty]=${foreground[$tty]:-$comm} ;;
    esac
  done < <(ps -u "$(id -u)" -o tty=,stat=,comm=)
  local read_at last_read=0 last_tty=""
  for tty in /dev/pts/[0-9]*; do
    [[ -O $tty ]] || continue
    case ${foreground[${tty#/dev/}]:-} in claude|codex) continue ;; esac
    read_at=$(stat -c %X "$tty" 2>/dev/null) || continue  # closed meanwhile
    if (( read_at > last_read )); then last_read=$read_at; last_tty=$tty; fi
  done
  if (( last_read && now - last_read <= WORK_WINDOW_MINUTES * 60 )); then
    reasons+=("typing in ${foreground[${last_tty#/dev/}]:-a terminal} on ${last_tty#/dev/} $(((now - last_read) / 60))m ago")
  fi

  if (( ${#reasons[@]} == 0 )); then
    local typed=never
    (( last_read )) && typed="$(((now - last_read) / 60))m ago"
    echo "idle (no agent work in ${WORK_WINDOW_MINUTES}m; last typing $typed): deadline unchanged"
    return 0
  fi
  local why
  why=$(join "${reasons[@]}")

  local response code body build
  response=$(api GET "workspaces/$WORKSPACE_ID")
  code=${response##*$'\n'}; body=${response%$'\n'*}
  [[ $code == 200 ]] || fail "reading workspace" "$code" "$body"
  build=$(printf '%s' "$body" | python3 -c '
import json, sys
b = json.load(sys.stdin)["latest_build"]
print(b["transition"], b["status"], b.get("deadline") or "none")
')
  local transition status deadline target
  read -r transition status deadline <<< "$build"
  if [[ $transition != start || $status != running ]]; then
    echo "active ($why), but the workspace is $status; nothing to do"
    return 0
  fi
  # Coder reports a zero time when the workspace has no auto-stop.
  if [[ $deadline == none || $deadline == 0001-* ]]; then
    echo "active ($why): no auto-stop deadline set"
    return 0
  fi
  deadline=$(date -d "$deadline" +%s)
  target=$((now + EXTEND_MINUTES * 60))
  if (( target - deadline < SLACK_MINUTES * 60 )); then
    echo "active ($why): deadline $(date -u -d "@$deadline" +%H:%MZ) unchanged"
    return 0
  fi
  local new
  new=$(date -u -d "@$target" +%Y-%m-%dT%H:%M:%SZ)
  if [[ $dry_run == --dry-run ]]; then
    echo "active ($why): would extend deadline $(date -u -d "@$deadline" +%H:%MZ) -> ${new:11:5}Z (dry run)"
    return 0
  fi
  response=$(api PUT "workspaces/$WORKSPACE_ID/extend" "{\"deadline\":\"$new\"}")
  code=${response##*$'\n'}; body=${response%$'\n'*}
  [[ $code == 200 ]] || fail "extending deadline" "$code" "$body"
  echo "active ($why): extended deadline $(date -u -d "@$deadline" +%H:%MZ) -> ${new:11:5}Z"
}

case "${1:-}" in
  install) install_job ;;
  ""|--dry-run) check "${1:-}" ;;
  *) echo "usage: workspace-keepalive [--dry-run] | install" >&2; exit 2 ;;
esac
