#!/usr/bin/env bash
# Workspace bootstrap for gcp-dev template. Runs as the workspace user
# (passwordless sudo) on every start; the marker below skips the base setup
# after a successful run of the current BOOTSTRAP_VERSION on this root disk.
# Installation sources are noted inline. Tool inventory and rationale:
# docs/architecture-decisions.md#tools-and-access (repo-relative path).
set -euo pipefail

# --- Always-run section: cheap, executes on every boot (before marker gate) --
# Notifications use the current 1Password integration. Future secrets and
# multi-agent coordination workflows remain open in the decision memo.
mkdir -p "$HOME/bin"
cat > "$HOME/bin/slackme" <<'SLACKME'
#!/usr/bin/env bash
# Run a command, then DM the result via the Command Notify Slack app.
# Usage: slackme <command> [args...]
set -uo pipefail
start=$(date +%s)
"$@"
code=$?
dur=$(( $(date +%s) - start ))
if [ "$code" -eq 0 ]; then icon="✅"; else icon="❌"; fi
text="$icon \`$*\` finished in ${dur}s (exit $code) on $(hostname)"
TOKEN=$(op read "op://workspace-env/slack-notify/token" 2>/dev/null)
USERID=$(op read "op://workspace-env/slack-notify/member_id" 2>/dev/null)
if [ -n "$TOKEN" ] && [ -n "$USERID" ]; then
  curl -s -X POST https://slack.com/api/chat.postMessage \
    -H "Authorization: Bearer $TOKEN" -H "Content-type: application/json" \
    -d "{\"channel\":\"$USERID\",\"text\":\"$text\"}" > /dev/null
fi
exit $code
SLACKME
chmod +x "$HOME/bin/slackme"

# --- Sentry CLI (https://docs.sentry.io/cli/installation/) ---------------------
# Also runs for bootstrapped disks so existing workspaces get the CLI.
# curl is provided by the base packages on fresh disks.
ensure_sentry_cli() {
  if ! command -v sentry-cli > /dev/null 2>&1; then
    curl -fsSL https://sentry.io/get-cli/ | sh
  fi
}

# --- Terraform (https://developer.hashicorp.com/terraform/install#linux) -------
# Also runs for bootstrapped disks so existing workspaces get Terraform.
ensure_terraform() {
  if ! command -v terraform > /dev/null 2>&1; then
    sudo mkdir -p -m 755 /usr/share/keyrings
    wget -qO - https://apt.releases.hashicorp.com/gpg \
      | sudo gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg --yes
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") main" \
      | sudo tee /etc/apt/sources.list.d/hashicorp.list > /dev/null
    sudo DEBIAN_FRONTEND=noninteractive apt-get update -y
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y terraform
  fi
}

# --- Coder CLI (https://coder.com/docs/install/cli) ----------------------------
# Also runs for bootstrapped disks. Downloaded from this deployment whenever the
# versions differ, so the CLI follows server upgrades. Pushing templates from
# the workspace needs a one-time `coder login`.
# Callers use `|| echo`, which disables set -e here, hence the explicit chains.
ensure_coder_cli() {
  local url="${CODER_AGENT_URL%/}" want have
  want=$(curl -fsS "$url/api/v2/buildinfo" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])') || return 1
  have=$("$HOME/.local/bin/coder" version --output json 2>/dev/null \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])' 2>/dev/null || true)
  [ "$want" = "$have" ] && return 0
  mkdir -p "$HOME/.local/bin" &&
    curl -fsSL "$url/bin/coder-linux-amd64" -o "$HOME/.local/bin/coder.download" &&
    chmod 755 "$HOME/.local/bin/coder.download" &&
    mv "$HOME/.local/bin/coder.download" "$HOME/.local/bin/coder"
}

# --- Workspace CLIs and libraries ----------------------------------------------
# Each check is cheap, so these also run on bootstrapped disks. User-local tools
# go to ~/.local/bin, which the startup environment does not put on PATH, so
# they are checked by full path.

# --- cloudflared (https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/)
# Official release binary in ~/.local/bin for Cloudflare Tunnel and the
# `mini-cloudflare` SSH host (docs/new-disk-checklist.md). Installed on fresh
# and existing disks; tunnel creation, credentials, and service setup are
# opt-in. See README.md#cloudflare-tunnel for usage.
ensure_cloudflared() {
  if [ ! -x "$HOME/.local/bin/cloudflared" ]; then
    mkdir -p "$HOME/.local/bin"
    curl -fsSL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 \
      -o "$HOME/.local/bin/cloudflared.download"
    chmod 755 "$HOME/.local/bin/cloudflared.download"
    mv "$HOME/.local/bin/cloudflared.download" "$HOME/.local/bin/cloudflared"
  fi
}

# --- sops (https://github.com/getsops/sops/releases/tag/v3.13.3) ---------------
# Release binary, checked against the release's checksums file.
ensure_sops() {
  local version=3.13.3
  local sha256=e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b
  if [ ! -x "$HOME/.local/bin/sops" ]; then
    mkdir -p "$HOME/.local/bin"
    curl -fsSL "https://github.com/getsops/sops/releases/download/v$version/sops-v$version.linux.amd64" \
      -o "$HOME/.local/bin/sops.download"
    echo "$sha256  $HOME/.local/bin/sops.download" | sha256sum -c -
    chmod 755 "$HOME/.local/bin/sops.download"
    mv "$HOME/.local/bin/sops.download" "$HOME/.local/bin/sops"
  fi
}

# --- Ubuntu packages -------------------------------------------------------------
# age (https://github.com/FiloSottile/age#installation) decrypts sops files;
# libssl-dev builds OpenSSL-linked Rust crates; fuse3 provides FUSE mounts.
ensure_apt_packages() {
  local pkg missing=()
  for pkg in age libssl-dev fuse3; do
    dpkg -s "$pkg" > /dev/null 2>&1 || missing+=("$pkg")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    sudo DEBIAN_FRONTEND=noninteractive apt-get update -y
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}"
  fi
}

# --- ngrok (https://ngrok.com/downloads/linux) -----------------------------------
ensure_ngrok() {
  if ! dpkg -s ngrok > /dev/null 2>&1; then
    curl -sSL https://ngrok-agent.s3.amazonaws.com/ngrok.asc \
      | sudo tee /etc/apt/trusted.gpg.d/ngrok.asc > /dev/null
    echo "deb https://ngrok-agent.s3.amazonaws.com bookworm main" \
      | sudo tee /etc/apt/sources.list.d/ngrok.list > /dev/null
    sudo DEBIAN_FRONTEND=noninteractive apt-get update -y
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y ngrok
  fi
}

# --- Braintrust CLI (https://github.com/braintrustdata/bt#install) -------------
# ~/.local/bin is already on PATH through ~/.bashrc, so the installer leaves
# shell profiles alone.
ensure_bt() {
  if [ ! -x "$HOME/.local/bin/bt" ]; then
    curl -fsSL https://bt.dev/cli/install.sh | bash -s -- --no-modify-path
  fi
}

# --- Blacksmith CLI (https://docs.blacksmith.sh/blacksmith-cli/overview) -------
# The installer picks ~/.local/bin when it exists; the CLI updates itself.
# With that directory on PATH the installer leaves ~/.bashrc alone (it already
# has the PATH entry).
ensure_blacksmith() {
  if [ ! -x "$HOME/.local/bin/blacksmith" ]; then
    mkdir -p "$HOME/.local/bin"
    curl -fsSL https://get.blacksmith.sh | PATH="$HOME/.local/bin:$PATH" sh
  fi
}

# --- pnpm via Corepack (https://pnpm.io/installation#using-corepack) -----------
# Corepack ships with the NodeSource Node.js 24 below; shims go to ~/.local/bin
# so no root-owned global state is needed.
ensure_pnpm() {
  if [ ! -e "$HOME/.local/bin/pnpm" ]; then
    mkdir -p "$HOME/.local/bin"
    corepack enable --install-directory "$HOME/.local/bin" pnpm
  fi
}

# --- detect-secrets (https://github.com/Yelp/detect-secrets#installation) ------
# Installed as an isolated uv tool (https://docs.astral.sh/uv/guides/tools/).
ensure_detect_secrets() {
  if [ ! -x "$HOME/.local/bin/detect-secrets" ]; then
    "$HOME/.local/bin/uv" tool install detect-secrets
  fi
}

# --- agent-browser (https://github.com/vercel-labs/agent-browser#linux-dependencies)
# Agents run agent-browser through npx. `install --with-deps` downloads Chrome
# for Testing to ~/.agent-browser/browsers and apt-installs the libraries it
# needs (libgbm1, libnss3, libatk*, libcups2t64, libpango, fonts-liberation...).
ensure_agent_browser() {
  if [ ! -d "$HOME/.agent-browser/browsers" ] || ! dpkg -s libgbm1 > /dev/null 2>&1; then
    npx -y agent-browser install --with-deps
  fi
}

# --- Timezone ------------------------------------------------------------------
# Local time follows the workspace's region; the template derives
# WORKSPACE_TIMEZONE from its zone variable.
ensure_timezone() {
  local tz="${WORKSPACE_TIMEZONE:-UTC}"
  if [ "$(timedatectl show -p Timezone --value)" != "$tz" ]; then
    sudo timedatectl set-timezone "$tz"
  fi
}

# Needs Node.js and uv, so fresh disks call it after installing them.
ensure_workspace_tools() {
  ensure_timezone
  ensure_apt_packages
  ensure_cloudflared
  ensure_sops
  ensure_ngrok
  ensure_bt
  ensure_blacksmith
  ensure_pnpm
  ensure_detect_secrets
  ensure_agent_browser
}

BOOTSTRAP_VERSION=5
MARKER="$HOME/.bootstrap-done"
if [ -f "$MARKER" ] && [ "$(cat "$MARKER")" = "$BOOTSTRAP_VERSION" ]; then
  ensure_sentry_cli
  ensure_terraform
  ensure_coder_cli || echo "warning: Coder CLI not updated"
  ensure_workspace_tools
  echo "bootstrap v$BOOTSTRAP_VERSION already done; skipping"
  exit 0
fi

export DEBIAN_FRONTEND=noninteractive

# --- Base packages -----------------------------------------------------------
sudo apt-get update -y
sudo apt-get install -y build-essential unzip zip tmux ripgrep jq git \
  ca-certificates curl wget gpg apt-transport-https pkg-config

ensure_sentry_cli
ensure_terraform
ensure_coder_cli || echo "warning: Coder CLI not updated"

# --- GitHub CLI (https://github.com/cli/cli/blob/trunk/docs/install_linux.md) -
sudo mkdir -p -m 755 /etc/apt/keyrings
GH_KEYRING_TMP=$(mktemp)
trap 'rm -f "$GH_KEYRING_TMP"' EXIT
wget -nv -O "$GH_KEYRING_TMP" \
  https://cli.github.com/packages/githubcli-archive-keyring.gpg
sudo install -m 0644 "$GH_KEYRING_TMP" \
  /etc/apt/keyrings/githubcli-archive-keyring.gpg
rm -f "$GH_KEYRING_TMP"
trap - EXIT
sudo mkdir -p -m 755 /etc/apt/sources.list.d
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
  | sudo tee /etc/apt/sources.list.d/github-cli.list > /dev/null
sudo apt-get update -y
sudo apt-get install -y gh

# --- Google Cloud CLI (https://docs.cloud.google.com/sdk/docs/install-sdk#deb)
# Plain `tee` (not -a) so re-runs don't duplicate the repo entry, which the
# docs warn against. SKIP_PY_COMPILATION is the docs' recommendation for VMs:
# skips byte-compiling for a much faster install.
curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg \
  | sudo gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg --yes
echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
  | sudo tee /etc/apt/sources.list.d/google-cloud-sdk.list > /dev/null
sudo apt-get update -y
sudo CLOUDSDK_SKIP_PY_COMPILATION=1 apt-get install -y google-cloud-cli

# --- Temurin JDK 21 (https://adoptium.net/installation/linux/) ---------------
wget -qO - https://packages.adoptium.net/artifactory/api/gpg/key/public \
  | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/adoptium.gpg > /dev/null
echo "deb https://packages.adoptium.net/artifactory/deb $(awk -F= '/^VERSION_CODENAME/{print$2}' /etc/os-release) main" \
  | sudo tee /etc/apt/sources.list.d/adoptium.list
sudo apt-get update -y
sudo apt-get install -y temurin-21-jdk

# --- Android SDK cmdline-tools (https://developer.android.com/studio) --------
# Layout must be cmdline-tools/latest/ or sdkmanager misbehaves (per docs).
ANDROID_HOME="$HOME/android-sdk"
if [ ! -d "$ANDROID_HOME/cmdline-tools/latest" ]; then
  mkdir -p "$ANDROID_HOME/cmdline-tools"
  cd "$ANDROID_HOME/cmdline-tools"
  curl -fsSL -o cmdline-tools.zip \
    https://dl.google.com/android/repository/commandlinetools-linux-15859902_latest.zip
  echo "4e4c464f145a7512b57d088ac6c278c03c9eea610886b35a5e0804e74eedf583  cmdline-tools.zip" | sha256sum -c -
  unzip -q cmdline-tools.zip
  mv cmdline-tools latest
  rm cmdline-tools.zip
  cd "$HOME"
fi
export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$PATH"
# `yes |` is the standard CI pattern; Google documents only the interactive form.
# pipefail must be off for these: `yes` always dies of SIGPIPE (141) when
# sdkmanager exits, which pipefail would treat as failure even on success.
set +o pipefail
yes | sdkmanager --sdk_root="$ANDROID_HOME" --licenses > /dev/null
yes | sdkmanager --sdk_root="$ANDROID_HOME" \
  "platform-tools" "platforms;android-35" "platforms;android-36" \
  "platforms;android-37.0" "build-tools;36.0.0"
set -o pipefail

# --- Node.js 24 via NodeSource (https://github.com/nodesource/distributions)
# System-wide installation makes Node available to noninteractive agents
# without per-user shell initialization.
curl -fsSL https://deb.nodesource.com/setup_24.x -o /tmp/nodesource_setup.sh
sudo -E bash /tmp/nodesource_setup.sh
sudo apt-get install -y nodejs
rm -f /tmp/nodesource_setup.sh

# --- Neon CLI (https://neon.com/docs/cli/install) -----------------------------
# npm method; requires Node.js >= 20.19.0, satisfied by the NodeSource install
# above. sudo because the NodeSource node installs global packages system-wide.
sudo npm i -g neon

# --- Vercel CLI (https://vercel.com/docs/cli) ---------------------------------
# npm method, same rationale as the Neon CLI above.
sudo npm i -g vercel

# --- uv (https://docs.astral.sh/uv/getting-started/installation/) ------------
curl -LsSf https://astral.sh/uv/install.sh | sh

# --- Rust (https://www.rust-lang.org/tools/install) ---------------------------
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y

# --- Docker Engine (https://docs.docker.com/engine/install/ubuntu/) ----------
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources > /dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt-get update -y
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo groupadd -f docker
sudo usermod -aG docker "$USER"

# --- KVM access for the Android emulator --------------------------------------
sudo usermod -aG kvm "$USER"

# --- Claude Code (https://code.claude.com/docs/en/setup) ----------------------
curl -fsSL https://claude.ai/install.sh | bash

# --- OpenAI Codex CLI (https://developers.openai.com/codex/cli) ---------------
curl -fsSL https://chatgpt.com/codex/install.sh | sh

# --- Codex sandbox prerequisites (https://learn.chatgpt.com/docs/sandboxing) --
# Ubuntu 24.04 restricts unprivileged user namespaces via AppArmor, so Codex's
# bwrap sandbox needs the bwrap-userns-restrict profile loaded; the docs'
# sysctl fallback (disabling the restriction globally) is deliberately avoided.
sudo apt-get install -y bubblewrap apparmor-profiles apparmor-utils
sudo install -m 0644 \
  /usr/share/apparmor/extra-profiles/bwrap-userns-restrict \
  /etc/apparmor.d/bwrap-userns-restrict
sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict

# --- Tailscale (https://tailscale.com/download/linux) -------------------------
# For reaching Android test devices (ADB) on the tailnet. Coder's serving
# path uses the public access URL.
# Join manually with `sudo tailscale up` + browser auth if this disk has no
# Tailscale state. Ordinary workspace restarts retain state on the root disk.
# Configure the Mac's ADB endpoint separately using docs/adb.md.
curl -fsSL https://tailscale.com/install.sh | sh

ensure_workspace_tools

# --- Persist env for interactive shells ---------------------------------------
# Machine-local SDK paths only. Application secrets use the integration in
# main.tf; the proposed replacement is documented in the decision memo.
if ! grep -q ANDROID_HOME "$HOME/.bashrc"; then
  cat >> "$HOME/.bashrc" <<'EOF'

# dev-infra bootstrap
export ANDROID_HOME="$HOME/android-sdk"
export PATH="$HOME/.local/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$PATH"
EOF
fi

echo "$BOOTSTRAP_VERSION" > "$MARKER"
echo "bootstrap v$BOOTSTRAP_VERSION complete"
