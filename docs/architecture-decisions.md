# Remote development: decisions and open questions

Last updated: October 26, 2026. This is the central record of why this
environment exists, what is working, and what to revisit.

## At a glance

- **Decision:** run Codex and Claude Code in a persistent Coder workspace
  on GCP; connect from the laptop through cmux and SSH.
- **Motivation:** close and secure the laptop while agents continue,
  reduce heat and battery use, and give builds more CPU and memory.
- **Practical choices:** GCP was already connected to the company account.
  I usually keep the largest available VM; frequent resizing is inconvenient.
- **Working well:** both agent CLIs, heavy parallel builds, local Android
  device access, and Slack notifications when long tasks finish.
- **Still open:** secrets/configuration, coordinating 10–20 agents, and
  keeping long tasks alive beyond the one-hour auto-stop deadline.
- **Optional:** phone control. Notifications are useful today; resuming
  Coder-hosted agents from a phone is not working and is lower priority.

## Current decisions

| Area | Choice and reason |
| --- | --- |
| Workspace | Coder provides a repeatable, persistent environment with control over tools and credentials. |
| Cloud | GCP uses the existing company account and setup. This started as an experiment; cheaper alternatives can be revisited. |
| Compute | Usually use the largest option. The savings from frequent resizing have not justified the restarts and interruption. |
| Agents | Keep Codex and Claude Code, existing subscriptions, and the ability to switch between them. |
| Access | Terminal and file browser are useful. VS Code desktop and code-server remain under evaluation; the Cursor desktop module is removed from the template. |
| Android fleet | Run pinned Redroid Android 16 containers on the existing Coder VM using localhost ADB and persistent `/data`; validate representative concurrency separately from idle capacity. See [setup and measurements](redroid.md). |
| App baseline | Preserve the sealed twelve-app baseline in a private, versioned GitHub release. The template installs a hash-pinned recovery command; downloading or restoring device content remains explicit. See [backup and recovery](redroid-baseline.md). |
| Notifications | Keep `slackme` for task-completion alerts. It currently meets the need for phone notifications. |
| Secrets | 1Password is implemented. Infisical is the recommended candidate to pilot; the final choice remains open. |

## Next decisions

1. **Secrets and configuration:** establish one company-wide way to fetch
   application secrets across development, CI, and production.
2. **Agent coordination:** track tasks and requests for attention without
   reconstructing context in every cmux tab.
3. **Workspace lifetime:** find a reliable way to keep the VM running for
   tasks longer than an hour, while retaining useful auto-stop behavior.
   The keep-alive covers agent work, typing, and bounded Redroid run leases.
   Other unattended jobs still need a manual extension.
4. **Automation:** connect task handoffs, approvals, notifications, and
   workspace lifetime into a repeatable flow. Phone control can follow later.

The sections below preserve the supporting detail. Operational instructions
live in [Coder operations](coder-server.md) and [ADB setup](adb.md).

## Why this architecture

<details>
<summary>Motivation, workflow, and alternatives</summary>

### Problems to solve

- **Continuity:** local agents and builds depend on the laptop staying
  awake. I want to close it and walk away while work continues remotely.
- **Security:** agent progress should not depend on leaving an unattended
  laptop open or weakening its normal lock/sleep settings. Keeping a
  locked machine awake is possible, but I prefer to close and secure it.
- **Comfort and capacity:** heavy work drains the battery and makes the
  keyboard area uncomfortably hot. Parallel Gradle builds also need CPU
  and memory headroom.
- **Mobility:** checking work from a phone is convenient. I enjoyed it in
  Claude's cloud sessions, but usually have my laptop nearby, so it is
  optional for this setup.

### Workflow worth preserving

- Use both Codex and Claude Code; switch when hitting limits, seeking a
  second opinion, starting another task, or preferring another model.
- Copy prompts and export sessions between agents. That flexibility is
  useful; automatic handoff is still a future improvement.
- Use existing high-tier subscriptions through the official CLIs. An
  additional agent-service bill needs a clear benefit.
- Have skills, connectors, MCP tools, and CLIs ready wherever I work.
  Account-level connectors help, but their coverage has not replaced all
  the CLI operations I need.

### Alternatives evaluated

These are observations from my evaluation, rather than a current feature
comparison of every product interface.

| Option | What mattered |
| --- | --- |
| Codex Cloud | A promising container workflow became hard to find again. The phone, desktop, and browser experiences I tried felt less complete than the CLI, particularly model/thinking-effort control and skills. |
| Claude cloud sessions | Useful phone access and an isolated environment per session. Code-review skills worked through desktop discovery and phone slash commands. Connector coverage and permission prompts still caused friction. Setup scripts and additional integrations were not fully evaluated. |
| Cursor | Useful remote experience, but another agent bill was hard to justify. Subagent model selection was uncertain and not fully tested. |
| Devin | Briefly considered; not tested enough for a detailed judgment. The additional-cost question also applied. |

Claude's cloud workflow served me well, then my usage shifted toward Codex
as my model preferences changed. A workspace that runs both CLIs gives me
continuity across those changes and control over the surrounding tools.

### Why GCP, and how I actually use compute

- GCP already had the company account and integrations. It was convenient
  for this experiment; lowest price was not the deciding factor.
- I researched cheaper alternatives near where I live. They remain an
  option if costs become important, especially with multiple VMs.
- Resizing was attractive initially, but I rarely do it. I usually choose
  the largest machine because the price difference has not outweighed the
  inconvenience of restarting when more capacity is needed.
- The extra capacity has made multiple Gradle builds practical without
  worrying about laptop memory pressure.

</details>

## Tradeoffs I accepted

<details>
<summary>Costs, persistence, access, and remaining laptop dependencies</summary>

- **More control means more maintenance:** VM/storage costs, Coder,
  networking, installed tools, authentication, backups, and recovery.
- **A shared workspace simplifies switching agents:** it also shares
  state and requires care with simultaneous work in the same repositories.
  It provides less isolation than a fresh VM for each session.
- **Files persist; processes do not survive shutdown.** Terminal sessions
  must survive client disconnects, and the VM deadline must cover the task.
- **More compute creates more coordination work:** 10–20 agents are easy
  to start, but tracking them and answering each one requires attention.
  cmux tab notifications help locate activity; they do not eliminate the
  cost of switching context.
- **USB devices remain a laptop dependency:** the Mac must stay awake,
  connected to Tailscale, and running ADB while sharing an attached device.
  Remote agents and builds can otherwise continue independently.

See [workspace lifetime and sessions](coder-server.md#workspace-lifetime-and-sessions)
and [ADB setup](adb.md) for the operational details.

</details>

## Tools and access

<details>
<summary>Workspace configuration and tool inventory</summary>

The [template](../templates/gcp-dev/main.tf) offers N2 machines in Oregon:
8 vCPUs / 32 GB, 16 vCPUs / 64 GB, and 32 vCPUs / 128 GB. The template
default remains 16 / 64; my usual preference is the largest option.

The template enables nested virtualization for Android emulator workloads,
but it does not take effect: the organization enforces
`compute.disableNestedVirtualization`, so the VM has no `vmx` CPU flag or
`/dev/kvm`, and the emulator cannot use hardware acceleration. My account
can read the project's policy but not change it. An organization policy
administrator must stop enforcing the constraint for `flight-agi-443602`;
then restart the workspace and confirm `grep -c vmx /proc/cpuinfo` is
nonzero. Checked October 20, 2026.

A separate root disk preserves repositories, tools, and caches
across workspace stops and compute replacement. Snapshot restoration
supports recovery and region moves.

The template now provisions 512 GiB (increased from 256 GiB on October 24,
2026) to accommodate build caches and agent worktrees. Existing disks need
an in-place expansion and filesystem verification; publishing the template
alone does not resize a running workspace's disk.
The live `john-agi/dev` disk and ext4 filesystem were expanded online to
512 GiB on October 24, without restarting the workspace. Template version
`disk-512gib-20261024` introduced that change. Its successor,
`redroid-baseline-20261026`, keeps the disk size and adds the host-only
`redroid-baseline` recovery command and pinned artifact catalog. It is active
for subsequent builds; publishing it does not restart existing workspaces
or change their devices.

| Purpose | Current tools |
| --- | --- |
| Coding agents | Codex CLI and Claude Code |
| Access | cmux over SSH through GCP IAP; Coder terminal, VS Code desktop, code-server, file browser, and tmux |
| Repository operations | Git, GitHub CLI, Coder GitHub external authentication, and repository cloning |
| Cloud/service operations | Google Cloud, Neon, Vercel, and Sentry CLIs; Terraform |
| Build environment | JDK 21, Android SDK, Node.js, uv, Rust, Docker, and base build tools |
| Android devices | ADB through Tailscale to the Mac |
| Secrets and notifications | 1Password integration and the `slackme` helper |

The [bootstrap](../templates/gcp-dev/startup.sh) records the installation
baseline. Authentication and agent-specific configuration still need a
maintained inventory covering skills, MCP servers, plugins, and connectors.

</details>

## Long tasks and notifications

<details>
<summary>One-hour auto-stop, manual extensions, and Slack alerts</summary>

- **Current setting:** one-hour auto-stop, configured in Coder outside the
  Terraform template.
- **Keep-alive:** a template-installed job extends the deadline while there
  is work: a Claude Code or Codex session recorded activity, or someone typed
  in a terminal, in the last 10 minutes
  ([details](orca-server.md#keep-alive)). Scheduled checks alone don't count.
  Bounded [Redroid runs](redroid.md) also count; other long jobs without
  agent work or typing still need a manual extension.
- **Sessions:** tmux is installed, but agents are not automatically started
  in it. Surviving an SSH disconnect and preventing VM shutdown are separate
  requirements.
- **Completion alerts:** `slackme` runs a command, then sends a Slack DM
  through the Command Notify app with the result, duration, and host.
  This gives me a phone notification when a long task finishes.
- **Why this helper:** messages sent as myself through an agent's Slack
  MCP did not notify me in my experience. I have not investigated whether
  Slack settings can change that. `slackme` is sufficient for now.

- **TODO:** define and document the agent notification workflow, including
  how instructions will be made available to agents running on the VM.

</details>

## Open decision: secrets and environment variables

Current implementation: read-only 1Password access through `op_token` and
`op run --env-file`. Replacement selection and migration remain open.

<details>
<summary>Requirements, alternatives, technical facts, and proposed pilot</summary>

### Problem and requirements

1Password works on the VM, but feels centered on human password management.
Remembering to wrap builds in a secret-loading command adds friction.
Configuration is also scattered across local files, CI, cloud stores,
hosting dashboards, and values shared through Slack.

- **One home for application secrets.** Human passwords can stay together
  in 1Password while application secrets use another system.
- **Fetch when needed.** Do not maintain or synchronize lists of
  application-secret values into every hosting platform. Destinations may
  hold an access identity or a scoped bootstrap credential.
- **One understandable workflow** across laptops, Coder, hosted agents,
  CI, releases, and production. Fresh sessions should not require pasting
  configuration again.
- **Manageable access:** one workspace identity can cover its permitted
  development repositories. Release and production access need separate
  boundaries, without mechanically creating a token per repository.
- **Avoid durable plaintext copies** in `.env`, `local.properties`, logs,
  or chat. Public configuration and machine-local settings need clear homes
  too; public values should not require secret retrieval to run a build.
- **Simple company policy:** concrete examples others can follow. Substantial
  application and workflow refactoring is acceptable to achieve it.

### Options

| Option | Reason to consider it / remaining question |
| --- | --- |
| 1Password | Already implemented and supports CI. Evaluate whether build integration and automation features remove the workflow friction. |
| Infisical | Recommended pilot candidate for a central service with direct SDK/API fetching. Validate access and delivery across actual runtimes. |
| Doppler | Another central-service option. [OIDC identities](https://docs.doppler.com/docs/service-account-identities) are documented for Team and Enterprise plans; evaluate workflow and cost. |
| SOPS + GCP KMS | A viable alternative using one private encrypted-secrets repository. The team owns file retrieval, decryption integration, version selection, and runtime refresh. |

Infisical's [SDKs](https://infisical.com/docs/sdks/overview) provide an
application-facing fetch interface. That is the main reason it is favored
for the broad workflow. SOPS is attractive for Git-reviewed changes,
command-line development, and controlled release jobs.

### Technical facts to retain

- **1Password CI:** its [GitHub action](https://www.1password.dev/ci-cd/github-actions)
  can resolve secret references using a service-account token stored in
  GitHub. The [Credential Broker public preview](https://www.1password.dev/brokered-access/github-actions)
  uses GitHub OIDC with 1Password Environments and a connected Business
  account; the documented example still uses an `OP_INTEGRATION_KEY` secret.
- **SOPS storage:** [SOPS](https://getsops.io/docs/) encrypts files. GCP KMS
  protects encryption keys; application-secret values stay in those files,
  rather than Google Secret Manager. File location and repository policy
  would need an explicit decision before adoption.
- **SOPS access:** a proposed design uses attached Google identity for
  the VM and [GitHub federation](https://github.com/google-github-actions/auth)
  for release jobs. Both need access to the encrypted files.
  [`exec-env`](https://getsops.io/docs/usage/advanced/#passing-secrets-to-other-processes)
  can supply values without creating a plaintext configuration file.
- **Rotation:** changing an encryption key, replacing a provider credential,
  and refreshing a running application are distinct operations.
- **Agent visibility:** environment injection and SDK fetching expose values
  to the consuming process. Preventing an agent from seeing credentials
  would need a separate broker design, an idea explored through IronClaw.
- **Repository rule:** secret values do not belong in this repository.

Vendor capabilities above were checked September 11, 2026.

### Proposed pilot before choosing

| Path | Evidence needed |
| --- | --- |
| Android release CI | [GitHub OIDC](https://infisical.com/docs/documentation/platform/identities/oidc-auth/github) grants only the required release/signing access. |
| Coder | Attached GCP identity fetches permitted development secrets while production and signing access remain separate. |
| One production runtime | A real Worker or function authenticates and fetches directly, without application-secret copies in its platform settings. |

The production test must cover runtime compatibility, memory-only caching,
refresh after rotation, stale-value limits, and startup/failure behavior
when the store is unavailable. Also evaluate plan costs, audit requirements,
and making routine builds secret-free. Keep existing workflows working
until replacement paths are proven; avoid multiple permanent homes for
the same application secrets.

</details>

## Updating this memo

Keep the summary and decision table current. Add rationale and evidence to
the relevant detail section, and record meaningful changes below.

| Date | Update |
| --- | --- |
| 2026-09-11 | Recorded the remote-workspace decision, company-account rationale for GCP, preference for a large VM, current tools, and open workflow questions. Removed the Cursor desktop module from the template. |
| 2026-10-17 | The template now installs the Orca remote server and a keep-alive that extends the auto-stop deadline while Orca is in use. Work outside Orca still needs manual extensions. |
| 2026-10-19 | The keep-alive now counts only work: agent session activity and typing. Connected Orca apps and terminal output no longer count; an idle agent's screen redraws and a sleeping Mac's reconnects kept the VM running unused from Friday evening to Sunday night. |
| 2026-10-20 | Corrected the claim that nested virtualization supports Android emulator workloads. An organization policy overrides the template setting, so the VM has no KVM; enabling it needs an organization policy administrator. |
| 2026-10-22 | The keep-alive no longer counts turns started by a Claude Code scheduled task, or input to Claude Code and Codex terminals, whose logs already record prompts. A coordinator's cron job checking for merged PRs every 20 minutes kept the VM running all night with nothing to do, and an Orca app's reconnects registered as typing. |
| 2026-10-23 | Added the [local Redroid fleet](redroid.md), persistent Android data, isolated ADB and bounded run leases. The [validation record](redroid-validation-20261023.md) separates synthetic UI throughput from app and benchmark compatibility. |
