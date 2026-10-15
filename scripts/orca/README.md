# Orca server setup

Run on the Ubuntu x86_64 VM as `john-agi`:

```sh
bash scripts/orca/setup-server.sh
```

Requires connected Tailscale, Git, and sudo access. The installer downloads
Orca 1.4.224, provisions its pinned headless runtime, writes the CLI wrapper
and systemd user service, and enables lingering. It binds only to the VM's
Tailscale address. It registers the **original** `$HOME/dev/dev-infra` checkout;
it does not create a worktree or start an agent.

Overrides: `ORCA_VERSION`, `ORCA_PORT`, and `ORCA_PROJECT`. Keep the desktop
and server versions compatible. Re-running refreshes the service and restarts
the server; existing profile data and paired clients are retained. This uses
an internal packaged runtime selector verified with 1.4.224; review it before
changing the version. Paths should not contain whitespace or systemd `%` tokens.

New pairing offers are disabled by default. For first-time pairing, stop the
service, then start the same runtime command from the unit in a private terminal
without `--no-pairing`. Use its printed pairing URL to add the server on your
client. Stop that foreground server and start the service again afterward.
Never commit pairing URLs or tokens.

See [operations notes](../../docs/orca-server.md) for the current deployment.
