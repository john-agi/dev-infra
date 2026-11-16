# Orca remote server

Orca runs as a remote server on the Coder workspace VM, so agents keep running
when the laptop sleeps. The Mac and phone Orca apps connect to it over
Tailscale.

The gcp-dev template sets it up on every workspace start with
[`orca-server.sh`](../templates/gcp-dev/orca-server.sh). A recreated
workspace rebuilds it; only the steps under [New disk](#new-disk) are manual.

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

Connecting from Orca does not start a stopped workspace. `coder ssh` starts one
by calling the Coder API before it connects, but Orca connects straight to the
VM over Tailscale. Start it from the Coder dashboard or with `coder start dev`;
Orca apps reconnect on their own within a few minutes.

## Pairing

Pairing URLs are credentials: keep them out of this repository and chat logs.
The service runs with `--no-pairing`, so it never offers new pairings. To pair
a client, stop the service, run the unit's `ExecStart` command in a private
terminal without `--no-pairing`, and use the printed link. For the phone, add
`--mobile-pairing` and scan the QR code with the phone on the same tailnet.
Then stop that foreground server and start the service again. Each client
keeps its own revocable grant.

The Mac is paired as **Coder VM**.

## New disk

After a workspace is recreated or restored onto a new disk (also listed in
the [new-disk checklist](new-disk-checklist.md)):

1. Join Tailscale with `sudo tailscale up` and browser sign-in. Until then the
   installer skips the Orca server without failing the workspace start.
2. Restart the workspace, or run `templates/gcp-dev/orca-server.sh` from a
   dev-infra checkout.
3. Pair the Mac and phone (see [Pairing](#pairing)) and add projects.

## Notes

The packaged launcher requires GTK and related libraries plus the real
`libasound2t64` library (replacing the OSS compatibility provider), even
though orcad runs without a display. Browser automation needs a separately
configured Chromium executable; terminals and Git do not require it.

References: [remote servers](https://www.onorca.dev/docs/remote-servers),
[mobile](https://www.onorca.dev/docs/mobile),
[official releases](https://github.com/stablyai/orca/releases).
