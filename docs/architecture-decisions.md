# Why I moved my coding environment to Coder

Recorded September 11, 2026, from my original notes and retrospective.
Product comparisons describe my experience when evaluating them, rather
than a current feature audit. Implementation details below come from this
repo; the operational history lives in [coder-server.md](coder-server.md).

## The problem I wanted to solve

I wanted to close my laptop when I was done looking at it without
interrupting an agent or a long build. Locking the screen was not enough:
the MacBook could still sleep, and I could no longer rely on work running
locally to keep progressing while I was away.

Heavy development work also drained the battery and made the laptop hot
enough that typing became uncomfortable. Android development, including
multiple Gradle builds, made CPU and memory capacity a practical concern.
I wanted more computing power without carrying that heat and workload on
my laptop.

The other part was continuity. After starting an agent, I wanted to walk
away, check its progress from my phone, and resume or steer the same
session there. Eventually, I want to automate the entire flow.
Phone continuity was part of the original motivation; I now see it as a
nice-to-have because I am usually with my laptop.

## The workflow I wanted to keep

I already used Codex and Claude Code locally, moving between them by
copying prompts and exporting sessions. Sometimes I hit a usage limit;
sometimes I wanted a second opinion, another task, or a different model.
Switching agents was a useful part of my workflow. I wanted a remote
environment that preserved it and made the handoff easier.

I also already paid for high-tier subscriptions to both products. I wanted
to keep using the official CLIs with my existing subscription allowances.
Adding another coding-agent bill needed a clear benefit.

## What I tried and what I learned

### Codex Cloud

I initially saw a promising flow that provisioned a cloud container and
ran Codex there. Later, I could no longer find the same entry point.
Across the phone, desktop app, and browser experiences I tried, the cloud
workflow felt less complete than the CLI. My original notes called out
limited control over the model and thinking effort, as well as skill
access that did not match my terminal workflow.

### Claude Code cloud sessions

Claude's cloud workflow worked better for me, especially for following
work from my phone. I used it heavily before my more recent shift back
toward Codex. I also liked having an isolated environment for each session.

My early notes treated missing skills, particularly code review, as a
reason to move to my own VM. Later I found that I could discover skills in
the desktop app and invoke code review from my phone with a slash command.
That particular blocker was resolved in my experience; it should not stay
on the list as an unresolved reason for this architecture.

Other friction remained. I wanted account-level connectors to be ready
wherever I signed in, but the integrations I could configure through the
website did not cover everything I needed. MCP tools were useful, but
often lacked operations available through a CLI. I also encountered
permission prompts even after selecting automatic operation. I did not
establish whether those prompts could be configured away.

I knew cloud setup scripts might let me install more tools, and additional
marketplaces or integrations might help. I did not fully try those paths.
The decision was therefore not proof that a managed environment could
never work. As I started using Codex more again, a Claude-specific
environment also became a less natural home for my whole workflow.

### Cursor and Devin

Cursor offered a useful remote experience, similar in some respects to
Claude's cloud sessions. The main hesitation was paying for another agent
service when I wanted to use the Codex and Claude Code CLIs under my
existing plans.

I was also unsure how much control I had over the models assigned to
Cursor subagents. I did not fully test whether asking for a specific model
would work, so this remains an uncertainty from that evaluation rather
than a confirmed product limitation.

I looked briefly at Devin but did not try it enough for a detailed
comparison. The same question about additional spending applied.

## The decision: a persistent workspace I control

I chose Coder on GCP as the home for my development environment, with
Codex and Claude Code running inside it. The tools share the same machine,
repositories, and installed CLIs, and I can choose which agent to use for
each task.

The deciding factor was control over the whole environment: tools,
credentials, compute size, and the way work runs. MCP remains useful where
it provides the operations I need; a CLI is available when it does not.
The environment can serve both agents as my model preferences change.

Coder gives me a workspace lifecycle and a repeatable template around
that VM. I can choose a larger machine for heavy work and reduce its size
when I need less. In practice, the larger remote machine has let me run
multiple Gradle builds without the memory pressure I worried about on my
MacBook.

This moves agent execution and builds off the laptop. It does not, by
itself, implement automatic session transfer between products or the
complete phone workflow.

## What the repo implements today

The [workspace template](../templates/gcp-dev/main.tf) provisions one GCP
N2 VM per Coder workspace in Oregon. Its default is 16 vCPUs and 64 GB of
RAM, with options for 8 vCPUs / 32 GB and 32 vCPUs / 128 GB. These are
template settings, not a live inventory of the currently selected size.
Nested virtualization is enabled to support Android emulator workloads.

The 256 GiB root disk persists separately from the VM. Repositories,
installed tools, and build caches can survive workspace stops and compute
replacement. A snapshot restore parameter supports disk recovery and
region moves. Disk persistence preserves files; a stopped VM does not
preserve running processes.

The Coder control plane provides workspace management and browser tools.
The template also includes Cursor integration, so choosing this setup
does not rule out using Cursor as an editor. The operational notes record
direct SSH through GCP IAP as a workaround for Coder connection problems.
In my current workflow, I use cmux to connect to the VM over SSH, with ADB
access to local Android devices set up through Tailscale.

### Tools and access

The [bootstrap script](../templates/gcp-dev/startup.sh) and template record
this baseline. Installation does not mean every tool has been authenticated
or that every existing workspace exactly matches a fresh bootstrap.

| Purpose | Provisioned tools or integration |
| --- | --- |
| Coding agents | Codex CLI and Claude Code |
| Repository access | Git, GitHub CLI, Coder GitHub external auth, and repository cloning |
| Cloud and service operations | Google Cloud CLI, Neon CLI, Vercel CLI, and Sentry CLI |
| Build environment | JDK 21, Android SDK, Node.js, uv, Rust, Docker, and base build tools |
| Sessions and workspace access | tmux, code-server, Cursor integration, and file browser |
| Android device access | ADB and Tailscale; local-device setup is in [adb.md](adb.md) |
| Initial secrets integration | 1Password CLI module and service account token |
| Command notifications | `slackme`, which reads its Slack credentials from 1Password |

My desired experience is to have the right tools and access ready wherever
I work. This repo does not yet define a complete inventory or shared
configuration for skills, MCP servers, plugins, and account-level
connectors across both agents. The CLI baseline is the part that is
currently captured here.

## Tradeoffs I accepted

| What I gain | What I take responsibility for |
| --- | --- |
| Remote compute that can keep working while the laptop is asleep | Keeping the workspace running and using sessions that survive a client disconnect |
| More CPU and RAM, with a choice of machine sizes | VM and persistent-storage costs, plus planning stops or restarts when resizing |
| Capacity to run 10–20 agents at once | Tracking their tasks, responding to them, and repeatedly switching context |
| Control over both agent CLIs and their surrounding tools | Installing, updating, authenticating, and configuring the environment |
| A persistent workspace shared by both agents | Less isolation than a fresh VM per agent session; managing concurrent work in shared repositories |
| Reusing my existing agent subscriptions | Separate infrastructure costs and continued dependence on each product's limits and behavior |
| Control over the remote setup | Maintaining Coder, networking, backups, and recovery |

There are two practical limits to the original laptop goal. First,
unattended work still needs a durable session and enough time before
workspace shutdown. tmux is installed, but the template does not
automatically put every agent into it. I also removed an automatic
keepalive helper and chose to extend workspace deadlines manually
(recorded in commit `dc4e1d1`). See the operational guidance for
[workspace lifetime and sessions](coder-server.md#workspace-lifetime-and-sessions).

Second, Android devices connected by USB to my Mac still depend on that
Mac being awake, connected, and running ADB. Remote builds and agents can
continue independently; that particular device connection cannot.

## Open decision: secrets and environment variables

### Why I am reconsidering 1Password

1Password was my initial choice, and a read-only service account has been
workable on the VM. The template accepts an `op_token`, and the documented
pattern uses `op run --env-file` with `op://` references. But 1Password
feels primarily designed around people managing passwords. Having a CLI
does not automatically give me the development and automation workflow I
want.

With my current approach, I need to remember to invoke the secret-loading
CLI around a build so values are fetched when the build needs them. I am
also questioning how cleanly that pattern carries into CI. I want a simple,
repeatable way to run work across environments without everyone learning
different secret-loading steps for each repository and platform.

The broader problem is fragmentation. Across the repos and workflows in
the attached discussion, configuration lives in Android `local.properties`,
Workers environment files, GitHub settings, GCP Secret Manager, and hosting
platforms such as Vercel, Cloudflare, and Railway. Developers also end up
copying values into local files or passing them through Slack. I want one
company-wide pattern that makes it obvious where a value belongs and how
to consume it.

### What “one place” means

The discussion clarified these requirements:

1. **Application secrets have one central home.** That could be 1Password,
   Infisical, Doppler, or another approach. Human account passwords can
   remain together in 1Password while application secrets use a different
   system. Choosing 1Password for both categories is optional.
2. **Workloads fetch application secrets when needed.** I explicitly
   rejected the proposal to synchronize copies into GitHub, GCP Secret
   Manager, Vercel, Cloudflare, and Railway. I do not want another list of
   10–20 application secrets maintained in each destination, even if the
   copying is automated. A destination may hold the identity or bootstrap
   credential needed to access the central store.
3. **The pattern covers the whole workflow.** A developer laptop, my Coder
   VM, a fresh hosted Claude or Codex environment, GitHub Actions, and a
   deployed service should have a clear way to obtain the values they
   need. Starting a new agent session should not require pasting the same
   configuration again.
4. **Access should stay manageable across repositories.** My shared Coder
   workspace needs access for the repos I work on through one workspace
   identity. I do not want a separate token to juggle for every checkout.
   CI, release, and production access still need an explicit design; one
   storage location does not imply one credential shared by every system.
5. **Avoid durable plaintext copies.** The desired flow fetches values
   for the consuming process instead of maintaining secret-bearing `.env`
   or `local.properties` files and distributing values through Slack.
   Public configuration also needs a clear home: values that can safely
   live in code should not require secret retrieval just to run a build.
6. **Optimize for a simple company policy.** The result needs concrete
   examples that other developers can follow. I am willing to refactor
   applications, build scripts, and deployment workflows substantially to
   achieve this. Preserving all existing mechanisms is not a requirement.

My interest in agent access goes a step further: I also explored the idea
of tools using credentials without showing the raw values to the agent,
as discussed around IronClaw. That remains a separate design question.
Fetching a secret into a process environment still makes it available to
that process; avoiding plaintext files alone does not provide that stronger
separation.

### Alternatives under consideration

The earlier discussion explored 1Password, Doppler, and Infisical; I am
also considering SOPS. The earlier agent recommended Infisical, but I have
not selected a replacement or approved that proposed migration.

| Option | What remains to evaluate against this workflow |
| --- | --- |
| 1Password | Whether the existing service-account approach, build integration, and available automation features can provide the simple experience I want. CI support exists; it is not ruled out as technically infeasible. |
| Infisical | A central application-secret service with documented [GitHub OIDC authentication](https://infisical.com/docs/documentation/platform/identities/oidc-auth/github). Evaluate direct fetching across the required environments and the work of operating and adopting it. |
| Doppler | Another central-service candidate with documented [OIDC service-account identities](https://docs.doppler.com/docs/service-account-identities). Evaluate the same direct-fetch workflow and plan requirements; OIDC is documented for Team and Enterprise plans. |
| SOPS | An [encrypted-file approach](https://getsops.io/docs/), with a concrete alternative of one private company-secrets repository protected by GCP KMS. Evaluate who owns file retrieval, decryption access, version selection, and refresh across the required runtimes. |

SOPS would also require an explicit decision about where encrypted files
may be stored. Considering it does not change this repo's current rule:
secret values do not belong here.

### Latest advice and proposed validation

The follow-up SOPS comparison recommends 1Password for human credentials,
Infisical for application secrets, and Git for public configuration, with
direct fetching and no synchronization into hosting platforms. This is the
recommended direction I received; the vendor choice remains open.

The argument for Infisical is the work of delivering secrets to running
applications. Its [SDK interface](https://infisical.com/docs/sdks/overview)
supports fetching values for a project and environment on demand. A SOPS
design can also use one authoritative home, but the team would need to
provide retrieval of encrypted files, decryption, version selection, and
refresh in each runtime. The comparison favors the service interface for
my company-wide workflow while treating SOPS as a viable alternative for
Coder and Android release CI.

The concrete SOPS alternative uses one private encrypted-secrets repo and
separate GCP KMS access for development, release, and production. KMS
protects encryption keys; that does not mean keeping application-secret
values in Google Secret Manager. The proposed access paths are an attached
Google identity for Coder and GitHub OIDC through Google Workload Identity
Federation for release jobs. Google's [authentication action](https://github.com/google-github-actions/auth)
supports federation without an exported long-lived service-account key.
Both paths also need access to the encrypted files. SOPS can pass decrypted
values through [`exec-env`](https://getsops.io/docs/usage/advanced/#passing-secrets-to-other-processes)
without creating a plaintext configuration file, so file-based storage
does not require plaintext `.env` files in the consuming environment.

The proposed Infisical pilot now covers three paths:

| Path | What the pilot should demonstrate |
| --- | --- |
| `mobile-vw` release | GitHub OIDC authenticates the release job and grants access to the required signing material. |
| Coder development | An attached GCP identity obtains development secrets across the permitted projects, with production and signing access kept separate. |
| One production runtime | A real Cloudflare Worker or Vercel function authenticates and fetches directly without keeping application-secret copies in platform settings. |

The third path tests the hardest part of the broader design. The pilot
should establish runtime compatibility, authentication, refresh after a
secret changes, and behavior when the central service is unavailable.
The proposed runtime contract includes memory-only caching, an explicit
refresh policy, a limit on stale values, and defined startup failure
behavior. None of these paths has been validated by this documentation work.

The comparison also calls for checking plan costs and audit requirements,
and keeping any existing SOPS workflow working until replacement paths
are proven. The goal remains one long-term home for application secrets.
Encryption-key changes, actual provider-credential rotation, and refresh
of running processes need distinct steps in whichever design is chosen.

### CI feasibility and facts to carry forward

Checked September 11, 2026: 1Password supports GitHub Actions through its
official [Load Secrets action](https://www.1password.dev/ci-cd/github-actions).
The documented service-account path stores `OP_SERVICE_ACCOUNT_TOKEN` in
GitHub and resolves references during the workflow. This can replace a
platform's collection of application-secret values with a bootstrap token,
but the token and workflow integration still need to be managed.

The older discussion's blanket claim that 1Password lacks GitHub workload
identity support should not be carried forward. Its documented
[Credential Broker public preview](https://www.1password.dev/brokered-access/github-actions)
uses GitHub OIDC with 1Password Environments and requires a connected
1Password Business account. The example still supplies an
`OP_INTEGRATION_KEY` from GitHub Secrets. This is an additional option to
evaluate, not part of the current Coder implementation.

The earlier discussion also suggested refactoring `mobile-vw` so routine
builds need no secrets and release material is fetched only when required.
That remains a proposal to evaluate alongside the pilot, not a completed
change or adopted policy.

These requirements were distilled from my follow-up and the supplied
conversation export `codex-session-019f8cb1-205c-7bd3-b13c-1117f4e413a2.md`.
The later SOPS-versus-Infisical comparison supplied in this conversation
adds the recommendation and broader pilot above. Reported repository
findings and proposed refactors are background for this decision, rather
than a fresh audit of those other repositories.

## Open workflow: managing many agents at once

The VM is capable enough that I now start 10–20 agents and run many tasks
at the same time. That has created another problem: it is hard to keep
track of all their work. Each time I return to an agent, I need to switch
context and remember what it was doing and what it needs from me.

cmux helps by notifying me through its tabs, but acting on those
notifications still requires that context switching. More compute has
made it easy to start more work than I can comfortably follow.

I need to rethink how I manage concurrent agents: how I see what is in
progress, which tasks need attention, and enough context to respond
without reconstructing each session. This may require a different
workflow. I have not chosen that approach yet. Agent coordination now
sits alongside secrets and environment-variable management as a major
unresolved part of this setup.

## Optional follow-up: phone access

Checking and resuming agents from my phone does not work at all in my
current Coder workflow. I enjoyed that capability with Claude's managed
cloud sessions, but it is not a requirement for this setup. Most of the
time I have my laptop with me, so I consider phone access a nice-to-have
with lower priority than the workflow problems above.

## What still needs to be completed

- Decide how to track and manage many simultaneous agents without
  constant context switching between cmux tabs.
- Capture the required skills, MCP servers, plugins, CLIs, and their
  authentication needs for both agents in one maintained inventory.
- Resolve the secrets and environment-variable decision across local
  development, remote workspaces, CI, and the team. Evaluate the proposed
  pilot across release CI, Coder, and a real production runtime before a
  broader migration.
- Build toward the fully automated flow, including agent handoffs,
  progress notifications, approvals, and workspace lifetime. Today,
  copying prompts and exporting sessions remain the baseline handoff
  workflow described in this decision record.
- Optionally add phone access for checking and resuming agents. It is
  currently unimplemented and is not a prerequisite for the other work.
