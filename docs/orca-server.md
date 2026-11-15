# Orca remote server

Orca runs as a remote server on the Coder workspace VM, so agents keep running
when the laptop sleeps. The Mac and phone Orca apps connect to it over
Tailscale.

The gcp-dev template sets it up on every workspace start with
[`orca-server.sh`](../templates/gcp-dev/orca-server.sh), together with a
[keep-alive](#keep-alive) that stops Coder's one-hour auto-stop from shutting
the VM down while agents are working or someone is typing. A recreated workspace rebuilds both; only the
steps under [New disk](#new-disk) are manual.

- Version: 1.4.246, official `stablyai/orca` Linux amd64 deb, extracted under
  `~/.local/opt/orca-1.4.246`.
- CLI wrapper: `~/.local/bin/orca`, using the packaged Electron executable in
  Node mode to access the CLI inside `app.asar`.
- Headless runtime: Orca-provisioned orcad with pinned Node 24.22.1 under
  `~/.config/orca/orcad-artifacts`. Profile: `~/.config/orca`.
- User service: `~/.config/systemd/user/orca-server.service`; lingering keeps
  it running without a login session.
- Listener: `ws://<tailscale-ip>:6768`, currently `ws://100.94.35.47:6768`,
  bound only to the VM's Tailscale address. Orca recommends Tailscale for
  remote servers; it does not support Coder's tunnel, which would also cut
  off the phone.
- Projects are added from an Orca client (or `orca repo add`); the installer
  does not register any. The existing profile has `~/dev/dev-infra` and others.

## Operations

```sh
export XDG_RUNTIME_DIR=/run/user/$(id -u)
systemctl --user status orca-server
journalctl --user -u orca-server
systemctl --user restart orca-server
orca status --json
```

Re-running `orca-server.sh` is safe. It restarts the server only when the
service definition changes; terminals survive a server restart because they
run in a separate daemon. On workspace start, its output is in the agent's
"Orca server" script log in the Coder dashboard.

To upgrade Orca, change `ORCA_VERSION` in `orca-server.sh`, review the
internal runtime selector it calls, push the template, and re-run the script.
Headless auto-update is unavailable in this installation. Keep the desktop
and mobile apps on a compatible version.

## Pairing

Pairing URLs are credentials: keep them out of this repository and chat logs.
The service runs with `--no-pairing`, so it never offers new pairings. To pair
a client, stop the service, run the unit's `ExecStart` command in a private
terminal without `--no-pairing`, and use the printed link. For the phone, add
`--mobile-pairing` and scan the QR code with the phone on the same tailnet.
Then stop that foreground server and start the service again. Each client
keeps its own revocable grant.

The Mac is paired as **Coder VM**.

## Keep-alive

The same job also honors bounded [Redroid run leases](redroid.md#isolated-adb-and-workspace-lifetime).
Idle Android containers do not count as work.

Coder stops the workspace an hour after the last activity it can see, and it
only sees traffic through its own tunnel: `coder ssh`, the web terminal, and
IDE connections. Orca's Tailscale connections never reach the Coder agent, so
without this job the VM would stop an hour after every start even while Orca
is in use.

[`workspace-keepalive`](../templates/gcp-dev/workspace-keepalive.sh) runs every
five minutes from a systemd user timer. The workspace counts as in use when,
in the last 10 minutes:

- a Claude Code or Codex session recorded work (a prompt, reply, tool call, or
  tool result) in its log under `~/.claude/projects` or `~/.codex/sessions`, or
- someone typed in a terminal on the VM other than one running Claude Code or
  Codex: Orca, SSH, or tmux. Linux updates a terminal's access time whenever a
  program reads input from it.

It also counts a command that Claude Code is running, foreground or
background, at any agent depth, whose process tree averaged at least 3% of a
core since the previous check. An agent waiting on a command writes nothing
to its log until the command finishes, so before this a long build, test, or
eval run by a subagent's subagent looked idle, and the VM could stop partway
through it. Wait loops that only poll for something else (`sleep`, `grep`,
`pgrep`, `gh pr checks`) measured under 1% of a core and don't count, so a
forgotten watcher can't keep the VM up. A command counts only during its
first 12 hours. Long jobs started outside Claude Code (Codex commands,
`nohup`, tmux) and low-CPU work such as an eval mostly waiting on remote
APIs still need a [Redroid lease](redroid.md#isolated-adb-and-workspace-lifetime)
or a manual extension.

While in use, it moves the Coder deadline to an hour from now. It never moves a
deadline earlier, so manual extensions still work. When no activity check or
bounded Redroid lease applies, it leaves the deadline alone. Without a lease,
the workspace stops 60 to 70 minutes after the last work.

A connected Orca app and terminal output deliberately don't count, because
both happen with nobody working:

- An idle Claude Code session redraws its screen every 30 minutes, which looks
  like output.
- A Mac with its lid closed still wakes briefly in the background, and the Orca
  app reconnects each time. On the charger, a stuck macOS background task can
  hold those wakes for more than an hour at a time.

A turn that a Claude Code scheduled task starts doesn't count on its own
either; otherwise a cron job polling for work (say, checking for merged PRs
every 20 minutes) would keep the VM running all night. Such a turn counts once anything else
arrives during it, such as a typed message or an agent finishing, and agents
it launches count through their own logs. Claude Code marks these turns with
`scheduledTaskId` in the session log.

Input to a Claude Code or Codex terminal doesn't count as typing. Their logs
record what was typed, and they also read input nobody typed, such as mouse
and terminal reports, for example each time an Orca app reconnects.

Not covered unless wrapped in a bounded Redroid run: a job that runs for
more than an hour with no agent activity or typing, such as an agent waiting
on a long background command or a scheduled
task doing long work itself rather than in agents, and reading in the Orca app
without typing. Extend the deadline manually for those, and for scheduled
checks that should keep running while you're away.

Connecting from Orca does not start a stopped workspace. `coder ssh` starts one
by calling the Coder API before it connects, but Orca connects straight to the
VM over Tailscale. Start it from the Coder dashboard or with `coder start dev`;
Orca apps reconnect on their own within a few minutes.

The template passes the workspace owner's Coder session token, which Coder
regenerates on every start, and the install step writes it to
`~/.config/workspace-keepalive/env` (mode 600). The token carries the owner's
full Coder permissions, and anything running as the workspace user can read
it. That was accepted to avoid a manual token step.

```sh
export XDG_RUNTIME_DIR=/run/user/$(id -u)
systemctl --user list-timers workspace-keepalive.timer
journalctl --user -u workspace-keepalive -n 20
workspace-keepalive --dry-run   # report the decision without changing anything
```

`WORK_WINDOW_MINUTES` (10) and `EXTEND_MINUTES` (60) override the defaults
when set in the environment.

## New disk

After a workspace is recreated or restored onto a new disk (also listed in
the [new-disk checklist](new-disk-checklist.md)):

1. Join Tailscale with `sudo tailscale up` and browser sign-in. Until then the
   installer skips the Orca server without failing the workspace start.
2. Restart the workspace, or run `templates/gcp-dev/orca-server.sh` from a
   dev-infra checkout.
3. Pair the Mac and phone (see [Pairing](#pairing)) and add projects.

The keep-alive needs no manual step.

## Notes

The packaged launcher requires GTK and related libraries plus the real
`libasound2t64` library (replacing the OSS compatibility provider), even
though orcad runs without a display. Browser automation needs a separately
configured Chromium executable; terminals and Git do not require it.

References: [remote servers](https://www.onorca.dev/docs/remote-servers),
[mobile](https://www.onorca.dev/docs/mobile),
[official releases](https://github.com/stablyai/orca/releases).
