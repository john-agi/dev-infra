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

variable "op_token" {
  description = "1Password service account token (read-only, dev vault). Empty disables op auth."
  type        = string
  default     = ""
  sensitive   = true
}

locals {
  zone = "southamerica-east1-a"
  # Ensure Coder username is a valid Linux username
  linux_user = lower(substr(data.coder_workspace_owner.me.name, 0, 32))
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
  description  = "n2-standard-16 is the daily driver; drop to 8 on light days, 32 for spikes."
  default      = "n2-standard-16"
  mutable      = true
  order        = 1
  option {
    name  = "8 vCPU / 32 GB (light — ~$0.62/hr)"
    value = "n2-standard-8"
  }
  option {
    name  = "16 vCPU / 64 GB (daily — ~$1.23/hr)"
    value = "n2-standard-16"
  }
  option {
    name  = "32 vCPU / 128 GB (spike — ~$2.47/hr)"
    value = "n2-standard-32"
  }
}

# Persistent root disk: the workspace's identity. Compute below is disposable.
resource "google_compute_disk" "root" {
  name  = "coder-${data.coder_workspace.me.id}-root"
  type  = "pd-balanced"
  size  = 256
  zone  = local.zone
  image = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
  labels = {
    purpose = "coder-sandbox"
  }
  lifecycle {
    ignore_changes = [name, image]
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

module "code-server" {
  count    = data.coder_workspace.me.start_count
  source   = "registry.coder.com/coder/code-server/coder"
  version  = "1.5.2"
  agent_id = coder_agent.main.id
  folder   = "/home/${local.linux_user}"
  order    = 1
}

module "vscode-desktop" {
  count    = data.coder_workspace.me.start_count
  source   = "registry.coder.com/coder/vscode-desktop/coder"
  version  = "1.2.1"
  agent_id = coder_agent.main.id
  order    = 2
}

module "cursor" {
  count    = data.coder_workspace.me.start_count
  source   = "registry.coder.com/coder/cursor/coder"
  version  = "1.4.1"
  agent_id = coder_agent.main.id
  order    = 3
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

# --- Enabled once GitHub external auth (GitHub App) is configured ---
# These clone private agi-inc repos and need Coder's GitHub credential
# injection; without external auth they fail on every boot.
#
# module "git-clone" {
#   for_each = toset([
#     "mobile", "mobile-vw", "mobile-research", "mobile-local",
#     "agi-backend-rust", "eval-core",
#   ])
#   source   = "registry.coder.com/coder/git-clone/coder"
#   version  = "2.0.2"
#   agent_id = coder_agent.main.id
#   url      = "https://github.com/agi-inc/${each.key}"
#   base_dir = "/home/${local.linux_user}/dev"
# }
#
# module "github-upload-public-key" {
#   count            = data.coder_workspace.me.start_count
#   source           = "registry.coder.com/coder/github-upload-public-key/coder"
#   version          = "1.0.32"
#   agent_id         = coder_agent.main.id
#   external_auth_id = "primary-github"
# }

resource "google_compute_instance" "dev" {
  zone         = local.zone
  count        = data.coder_workspace.me.start_count
  name         = "coder-${lower(data.coder_workspace_owner.me.name)}-${lower(data.coder_workspace.me.name)}"
  machine_type = data.coder_parameter.machine_type.value

  labels = {
    purpose = "coder-sandbox"
  }

  network_interface {
    network = "default"
    access_config {
      // Ephemeral public IP (outbound reachability; no inbound rules exist)
    }
  }

  boot_disk {
    auto_delete = false
    source      = google_compute_disk.root.name
  }

  # KVM for Android emulator; requires N2 (Intel) — E2/AMD are excluded by GCP.
  advanced_machine_features {
    enable_nested_virtualization = true
  }

  # Identity is needed for the agent's google-instance-identity auth, but
  # scopes are kept minimal so coding agents on the box can't drive GCP APIs
  # with the default service account's permissions.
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
