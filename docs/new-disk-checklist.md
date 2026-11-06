# New-disk checklist

The template rebuilds tools, repositories, the Orca service, the keepalive and
the Redroid host setup on every start. A brand-new root disk (new workspace,
or one created without `restore_snapshot`) also needs the manual steps below,
run on the workspace after its first start. A disk restored from a snapshot
already has all of them.

## 1. Logins

```sh
gh auth login
gcloud auth login
claude                      # then /login
codex login
neon auth
coder login https://coder.theagi.company
sentry-cli login
sudo tailscale up           # browser sign-in; needed for ADB and Orca
```

## 2. Keys from 1Password

The template's 1Password service account reads the `workspace-env` vault, so
`op` works on the workspace without signing in.

sops age key:

```sh
mkdir -p ~/.config/sops/age
op document get "workspace sops age key" --vault workspace-env \
  --out-file ~/.config/sops/age/keys.txt
chmod 700 ~/.config/sops/age
chmod 600 ~/.config/sops/age/keys.txt
```

SSH key for the Mac mini (`~/.ssh/mini-access/`) and its `mini` and
`mini-cloudflare` host entries:

```sh
mkdir -p -m 700 ~/.ssh
op document get "workspace mini-access ssh key" --vault workspace-env \
  | tar -C ~/.ssh -xzf -
op read "op://workspace-env/workspace mini-access ssh key/notesPlain" \
  | sed -n '/^Host /,$p' >> ~/.ssh/config
```

`mini-cloudflare` runs `~/.local/bin/cloudflared`, which the template installs.

## 3. USB Android devices

From the `~/dev/dev-infra` clone, point ADB at the Mac
([details](adb.md)):

```sh
bash ~/dev/dev-infra/scripts/setup-coder-adb.sh johns-macbook-pro-2.tail7b2361.ts.net
```

## 4. Orca

After Tailscale is up, restart the workspace (or run
`templates/gcp-dev/orca-server.sh`), then pair the Mac and phone and add
projects; see [Orca: new disk](orca-server.md#new-disk).

## 5. Android App Graph

Initialize the repository's required model selections from its maintained example:

```sh
cd ~/dev/Android-App-Graph
if [ ! -e .env ]; then
  (umask 077; cp .env.example .env)
fi
```

The existing `.env` stays intact. Follow the repository's
[credential setup](https://github.com/agi-inc/Android-App-Graph#configure-api-credentials)
to supply the OpenRouter credential and review the six required model choices.
