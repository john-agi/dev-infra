# Shared Coder workspace

Read `docs/redroid-safety.md` before changing Android containers, Docker,
the VM, or the Coder template. The user requires custom Android 17 Redroid
on the existing workspace; do not replace it with Android 16, a standard
emulator, or another permanent VM.

Use the documented managed runtime. Never start `quarantined-*` containers,
bulk-start Docker containers, or create plain privileged Android containers.
Do not use Android reboot/shutdown or graceful Docker stop on old containers.
Targeted SIGKILL is the recovery stop; preserve named data volumes.

Do not restart Docker/containerd, reboot the workspace, update its running
Coder build, or change organization policy as an app-test repair. These affect
all sessions. Template publication does not authorize restarting active work.

Effective `compute.disableNestedVirtualization` was confirmed enforced on
2026-12-11; `/dev/kvm` and CPU virtualization flags are absent. Do not repeat
KVM/emulator investigations unless policy or VM configuration changes.

Use local ADB with an explicit server and device serial. App sessions should
check `~/notes/workspace-recovery-2026-12-11.md` for device readiness while
the incident recovery is in progress. An Android boot flag alone does not
establish app, Computer Control, or display readiness.
