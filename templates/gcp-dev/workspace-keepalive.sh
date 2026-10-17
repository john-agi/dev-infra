#!/usr/bin/env bash
# Keeps the workspace from auto-stopping while Orca is in use:
# docs/orca-server.md#keep-alive.
# Coder extends its auto-stop deadline only for traffic through its own tunnel,
# and Orca clients connect over Tailscale, so Coder never sees them. A systemd
# user timer runs this every five minutes. If an Orca client is connected, or
# an Orca terminal printed output in the last 30 minutes, it moves the Coder
# deadline to an hour from now. It never moves a deadline earlier.
#
#   workspace-keepalive [--dry-run]   check once (what the timer runs)
#   workspace-keepalive install       install this job, its config, and the
#                                     timer; the gcp-dev template runs this on
#                                     every start with WORKSPACE_KEEPALIVE_*
set -euo pipefail

CONFIG="$HOME/.config/workspace-keepalive/env"
ORCA_PORT="${ORCA_PORT:-6768}"
OUTPUT_WINDOW_MINUTES="${OUTPUT_WINDOW_MINUTES:-30}"
EXTEND_MINUTES="${EXTEND_MINUTES:-60}"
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
Description=Extend the Coder workspace deadline while Orca is in use
[Service]
Type=oneshot
ExecStart=%h/.local/bin/workspace-keepalive
EOF
  cat > "$units/workspace-keepalive.timer" <<'EOF'
[Unit]
Description=Check Orca activity every five minutes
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
  local now reasons=() idle=()
  now=$(date +%s)

  # Orca clients (laptop, phone) on the server port. Connections from this
  # machine itself, such as the orca CLI, don't count.
  local local_ips=" 127.0.0.1 ::1 $(hostname -I) " clients=0 peer ip
  while read -r peer; do
    ip=${peer%:*}; ip=${ip#[}; ip=${ip%]}; ip=${ip#::ffff:}
    [[ $local_ips == *" $ip "* ]] || clients=$((clients + 1))
  done < <(ss -Htn state established "( sport = :$ORCA_PORT )" | awk '{print $4}')
  if (( clients )); then reasons+=("$clients Orca client connection(s)")
  else idle+=("no Orca clients"); fi

  # Output from any Orca terminal, such as a working agent.
  local last_ms=0 age
  if [[ -x $HOME/.local/bin/orca ]]; then
    last_ms=$("$HOME/.local/bin/orca" terminal list --json --limit 1000 2>/dev/null \
      | python3 -c '
import json, sys
ts = json.load(sys.stdin)["result"]["terminals"]
print(max([t.get("lastOutputAt") or 0 for t in ts] or [0]))
' 2>/dev/null) || last_ms=0
  fi
  if (( last_ms == 0 )); then
    idle+=("no Orca terminal output found")
  else
    age=$((now - last_ms / 1000))
    if (( age <= OUTPUT_WINDOW_MINUTES * 60 )); then
      reasons+=("terminal output $((age / 60))m ago")
    else
      idle+=("last terminal output $((age / 60))m ago")
    fi
  fi

  if (( ${#reasons[@]} == 0 )); then
    echo "idle ($(join "${idle[@]}")): deadline unchanged"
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
