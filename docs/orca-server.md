# Orca remote-server trial

Installed October 15, 2026 alongside Herdr on the existing Coder VM.

Reproducible installer and instructions: [scripts/orca](../scripts/orca/README.md).
Run `bash scripts/orca/setup-server.sh` on the VM to install or refresh it.

- Desktop/package version: 1.4.224; official `stablyai/orca` Linux amd64 deb.
- Application extracted under `~/.local/opt/orca-1.4.224`.
- CLI wrapper: `~/.local/bin/orca`, using the packaged Electron executable in
  Node mode to access the CLI inside `app.asar`.
- Headless runtime: Orca-provisioned orcad with pinned Node 24.21.0 under
  `~/.config/orca/orcad-artifacts`.
- Profile: `~/.config/orca`.
- User service: `~/.config/systemd/user/orca-server.service`; lingering enabled
  for `john-agi` so the service continues after SSH logout.
- Listener: `ws://100.94.35.47:6768`, bound only to the VM's Tailscale IP.
- Project and working checkout: `/home/john-agi/dev/dev-infra`. Use the
  original checkout directly; the initial trial worktree was removed at
  John's request. Existing worktrees are visible in Orca.

## Operations

After `ssh coder.dev`:

```sh
export XDG_RUNTIME_DIR=/run/user/$(id -u)
systemctl --user status orca-server
systemctl --user restart orca-server
systemctl --user stop orca-server
orca status --json
```

The unit pins the runtime artifact path. Upgrading the desktop package alone
does not upgrade this service; provision the new runtime and update the unit
together. Headless auto-update is unavailable in this installation.

Pairing URLs are credentials: keep them out of this repository and chat logs.
The initial offer is emitted in the user journal; disable new offers with
`--no-pairing` after clients are paired. Existing paired grants persist.

The Mac is paired through Orca's CLI as **Coder VM**. New pairing offers are
disabled in the service. Verification from the Mac created a remote terminal,
read its hostname and clean Git status, then confirmed the same terminal and
saved pairing still worked after an orcad service restart. The temporary
verification worktree was subsequently removed and a terminal opened in the
original checkout. Agent account
authentication and an actual coding-agent turn have not yet been tested.

Coder still controls VM lifetime. Orca does not extend the Coder shutdown
deadline, and running processes do not survive VM shutdown.

The packaged launcher required GTK and related Linux libraries plus the real
`libasound2t64` library (replacing the OSS compatibility provider). Orcad runs
without a graphical display. Browser automation needs a separately configured
Chromium executable; terminals and Git do not require it.

References: [remote servers](https://www.onorca.dev/docs/remote-servers),
[official releases](https://github.com/stablyai/orca/releases).
