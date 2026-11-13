# Workspace architecture, tradeoffs, and open decisions:
# docs/architecture-decisions.md (paths in comments are relative to the repo).
terraform {
  required_providers {
    coder = {
      source = "coder/coder"
    }
    google = {
      source = "hashicorp/google"
    }
  }
}

provider "coder" {}

variable "project_id" {
  description = "Google Cloud project the workspaces live in."
}

# Current secrets integration. The alternatives and pilot in
# docs/architecture-decisions.md#open-decision-secrets-and-environment-variables
# remain under review; this template still uses 1Password.
variable "op_token" {
  description = "1Password service account token (read-only, dev vault). Empty disables op auth."
  type        = string
  default     = ""
  sensitive   = true
}

# Moving regions is a push with a different value; see "Moving to another
# zone" in docs/coder-server.md and scripts/move-workspace.sh.
variable "zone" {
  description = "GCE zone for the workspace VM and its root disk."
  type        = string
  default     = "asia-northeast3-a"
}

locals {
  zone   = var.zone
  region = regex("^(.*)-[a-z]$", var.zone)[0]
  # The workspace's local time follows its region; unlisted regions use UTC.
  region_timezones = {
    "asia-northeast1"    = "Asia/Tokyo"
    "asia-northeast3"    = "Asia/Seoul"
    "southamerica-east1" = "America/Sao_Paulo"
    "us-central1"        = "America/Chicago"
    "us-east1"           = "America/New_York"
    "us-east4"           = "America/New_York"
    "us-west1"           = "America/Los_Angeles"
    "us-west2"           = "America/Los_Angeles"
  }
  timezone = lookup(local.region_timezones, local.region, "UTC")
  # Ensure Coder username is a valid Linux username
  linux_user = lower(substr(data.coder_workspace_owner.me.name, 0, 32))
  # Vanta requires environment/owner/project/dataclassification/application
  # on every GCE instance; values match the coder-server VM.
  labels = {
    purpose            = "coder-sandbox"
    environment        = "dev"
    owner              = "platform"
    project            = "coder"
    application        = "coder-workspace"
    dataclassification = "internal"
  }
}

provider "google" {
  zone    = local.zone
  project = var.project_id
}

data "google_compute_default_service_account" "default" {}

data "coder_workspace" "me" {}
data "coder_workspace_owner" "me" {}

data "coder_parameter" "machine_type" {
  name         = "machine_type"
  display_name = "Machine size"
  description  = "Usually kept at n2-standard-32; smaller sizes are available, but resizing requires a restart."
  default      = "n2-standard-16"
  mutable      = true
  order        = 1
  option {
    name  = "8 vCPU / 32 GB"
    value = "n2-standard-8"
  }
  option {
    name  = "16 vCPU / 64 GB (template default)"
    value = "n2-standard-16"
  }
  option {
    name  = "32 vCPU / 128 GB (usual choice)"
    value = "n2-standard-32"
  }
}

# One-shot: seed the root disk from a GCE snapshot when the disk is (re)created
# (region moves, disaster recovery). Ephemeral, so it resets to "" after every
# build; the disk's ignore_changes keeps that reset from forcing a replacement.
data "coder_parameter" "restore_snapshot" {
  name         = "restore_snapshot"
  display_name = "Restore root disk from snapshot"
  description  = "Name of a GCE snapshot to seed the root disk from when it is (re)created. Leave empty."
  type         = "string"
  default      = ""
  mutable      = true
  ephemeral    = true
  order        = 9
}

# Persistent root disk: the workspace's files and installed environment survive
# compute replacement. Running processes do not survive a workspace stop.
# Session/deadline handling: docs/coder-server.md#workspace-lifetime-and-sessions.
resource "google_compute_disk" "root" {
  name     = "coder-${data.coder_workspace.me.id}-root"
  type     = "pd-balanced"
  size     = 512
  zone     = local.zone
  image    = data.coder_parameter.restore_snapshot.value == "" ? "ubuntu-os-cloud/ubuntu-2404-lts-amd64" : null
  snapshot = data.coder_parameter.restore_snapshot.value == "" ? null : data.coder_parameter.restore_snapshot.value
  labels   = local.labels
  lifecycle {
    ignore_changes = [name, image, snapshot]
    # Build the replacement disk before deleting the old one. Side effect we
    # want: a same-zone replacement now fails on the name clash instead of
    # deleting the data first — snapshot + restore_snapshot is the path then.
    create_before_destroy = true
  }
}

resource "coder_agent" "main" {
  auth           = "google-instance-identity"
  arch           = "amd64"
  os             = "linux"
  startup_script = file("${path.module}/startup.sh")

  metadata {
    key          = "cpu"
    display_name = "CPU Usage"
    interval     = 5
    timeout      = 5
    script       = <<-EOT
      #!/bin/bash
      set -e
      top -bn1 | grep "Cpu(s)" | awk '{print $2 + $4 "%"}'
    EOT
  }
  metadata {
    key          = "memory"
    display_name = "Memory Usage"
    interval     = 5
    timeout      = 5
    script       = <<-EOT
      #!/bin/bash
      set -e
      free -m | awk 'NR==2{printf "%.2f%%\t", $3*100/$2 }'
    EOT
  }
  metadata {
    key          = "disk"
    display_name = "Disk Usage"
    interval     = 600
    timeout      = 30
    script       = <<-EOT
      #!/bin/bash
      set -e
      df /home/${local.linux_user} | awk 'NR==2{printf "%s", $5}'
    EOT
  }
}

# startup.sh sets the system timezone from this on every start.
resource "coder_env" "workspace_timezone" {
  agent_id = coder_agent.main.id
  name     = "WORKSPACE_TIMEZONE"
  value    = local.timezone
}

# Orca remote server and its keep-alive: docs/orca-server.md. Both run on every
# start, so a recreated workspace sets them up again. Joining Tailscale and
# pairing Orca clients stay manual because they need sign-in.
resource "coder_script" "orca_server" {
  agent_id     = coder_agent.main.id
  display_name = "Orca server"
  run_on_start = true
  script       = file("${path.module}/orca-server.sh")
}

# Coder extends the auto-stop deadline only for traffic through its own tunnel
# and never sees Orca's Tailscale connections, so this job extends it instead.
# It authenticates as the workspace owner with the session token Coder
# regenerates on every start; anything on the VM can read it.
resource "coder_env" "keepalive_coder_url" {
  agent_id = coder_agent.main.id
  name     = "WORKSPACE_KEEPALIVE_CODER_URL"
  value    = data.coder_workspace.me.access_url
}

resource "coder_env" "keepalive_workspace_id" {
  agent_id = coder_agent.main.id
  name     = "WORKSPACE_KEEPALIVE_WORKSPACE_ID"
  value    = data.coder_workspace.me.id
}

resource "coder_env" "keepalive_token" {
  agent_id = coder_agent.main.id
  name     = "WORKSPACE_KEEPALIVE_TOKEN"
  value    = data.coder_workspace_owner.me.session_token
}

resource "coder_script" "workspace_keepalive" {
  agent_id     = coder_agent.main.id
  display_name = "Workspace keep-alive"
  run_on_start = true
  script       = <<-EOT
    #!/usr/bin/env bash
    set -euo pipefail
    job=$(mktemp)
    trap 'rm -f "$job"' EXIT
    base64 -d > "$job" <<'JOB'
    ${base64encode(file("${path.module}/workspace-keepalive.sh"))}
    JOB
    bash "$job" install
  EOT
}

# Embed the reviewed fleet files in the template without a runtime Git fetch.
# Devices never auto-start on workspace boot. Binder is loaded before use.
resource "coder_script" "redroid_fleet" {
  agent_id     = coder_agent.main.id
  display_name = "Local Redroid fleet"
  run_on_start = true
  script       = <<-EOT
    #!/usr/bin/env bash
    set -euo pipefail
    dest="$HOME/.local/share/redroid-fleet"
    mkdir -p "$dest" "$HOME/.local/bin"
    %{for name in fileset("${path.module}/redroid", "*")~}
    base64 -d > "$dest/${name}" <<'FLEET_FILE'
    ${filebase64("${path.module}/redroid/${name}")}
    FLEET_FILE
    %{endfor~}
    chmod 755 "$dest/fleet.py" "$dest/setup-host.sh" "$dest/baseline.py"
    ln -sfn "$dest/fleet.py" "$HOME/.local/bin/redroid-fleet"
    ln -sfn "$dest/baseline.py" "$HOME/.local/bin/redroid-baseline"
    sudo -n bash "$dest/setup-host.sh"
  EOT
}

module "code-server" {
  count    = data.coder_workspace.me.start_count
  source   = "registry.coder.com/coder/code-server/coder"
  version  = "1.5.2"
  agent_id = coder_agent.main.id
  folder   = "/home/${local.linux_user}"
  order    = 1
}

module "filebrowser" {
  count      = data.coder_workspace.me.start_count
  source     = "registry.coder.com/coder/filebrowser/coder"
  version    = "1.1.5"
  agent_id   = coder_agent.main.id
  agent_name = "main"
  # No wildcard access URL on this deployment: path-based apps only.
  subdomain = false
  order     = 4
}

module "git-config" {
  count    = data.coder_workspace.me.start_count
  source   = "registry.coder.com/coder/git-config/coder"
  version  = "1.0.34"
  agent_id = coder_agent.main.id
  # Identity comes from the Coder (GitHub) profile; no create-time prompts.
  allow_username_change = false
  allow_email_change    = false
}

module "onepassword" {
  count                 = data.coder_workspace.me.start_count
  source                = "registry.coder.com/bpmct/onepassword/coder"
  version               = "1.0.2"
  agent_id              = coder_agent.main.id
  service_account_token = var.op_token
}

# Clones use Coder's GitHub external auth; repos that already exist locally
# are left untouched. Keep the repository name as the key so Terraform module
# addresses remain stable when a repository URL changes.
module "git-clone" {
  for_each = {
    mobile            = "https://github.com/agi-inc/mobile"
    mobile-vw         = "https://github.com/agi-inc/mobile-vw"
    mobile-research   = "https://github.com/agi-inc/mobile-research"
    mobile-local      = "https://github.com/agi-inc/mobile-local"
    mobile-partner    = "https://github.com/agi-inc/mobile-partner"
    agi-backend-rust  = "https://github.com/agi-inc/agi-backend-rust"
    eval-core         = "https://github.com/agi-inc/eval-core"
    Android-App-Graph = "https://github.com/agi-inc/Android-App-Graph"
    dev-infra         = "https://github.com/john-agi/dev-infra"
    wearables         = "https://github.com/agi-inc/wearables.git"
    agents            = "https://github.com/agi-inc/agents"
    platform          = "https://github.com/agi-inc/platform"
    agi-mobile        = "https://github.com/agi-inc/agi-mobile"
    agi-mainframe     = "https://github.com/agi-inc/agi-mainframe"
  }
  source   = "registry.coder.com/coder/git-clone/coder"
  version  = "2.0.2"
  agent_id = coder_agent.main.id
  url      = each.value
  base_dir = "/home/${local.linux_user}/dev"
}

resource "google_compute_instance" "dev" {
  zone         = local.zone
  count        = data.coder_workspace.me.start_count
  name         = "coder-${lower(data.coder_workspace_owner.me.name)}-${lower(data.coder_workspace.me.name)}"
  machine_type = data.coder_parameter.machine_type.value

  labels = local.labels

  network_interface {
    network = "default"
    access_config {
      // Ephemeral public IP for outbound access. Firewall rules are managed
      // outside this template.
    }
  }

  boot_disk {
    auto_delete = false
    source      = google_compute_disk.root.name
  }

  # N2 was selected for nested virtualization for Android emulator workloads.
  advanced_machine_features {
    enable_nested_virtualization = true
  }

  # Current default Compute identity is used for Coder instance authentication;
  # its OAuth scopes request logging and monitoring writes only. A dedicated
  # identity for fetching development secrets is a proposal in the decision
  # memo, not an integration implemented by this block.
  service_account {
    email = data.google_compute_default_service_account.default.email
    scopes = [
      "https://www.googleapis.com/auth/logging.write",
      "https://www.googleapis.com/auth/monitoring.write",
    ]
  }

  # The startup script runs as root with no $HOME environment set up, so instead of directly
  # running the agent init script, create a user (with a homedir, default shell and sudo
  # permissions) and execute the init script as that user.
  metadata_startup_script = <<EOMETA
#!/usr/bin/env sh
set -eux

# If user does not exist, create it and set up passwordless sudo
if ! id -u "${local.linux_user}" >/dev/null 2>&1; then
  useradd -m -s /bin/bash "${local.linux_user}"
  echo "${local.linux_user} ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/coder-user
fi

exec sudo -u "${local.linux_user}" sh -c '${coder_agent.main.init_script}'
EOMETA
}

resource "coder_metadata" "workspace_info" {
  count       = data.coder_workspace.me.start_count
  resource_id = google_compute_instance.dev[0].id

  item {
    key   = "type"
    value = google_compute_instance.dev[0].machine_type
  }
}

resource "coder_metadata" "home_info" {
  resource_id = google_compute_disk.root.id

  item {
    key   = "size"
    value = "${google_compute_disk.root.size} GiB"
  }
}
