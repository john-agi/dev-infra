# Redroid host protection and the 2026-12-11 incident

The required setup is **custom Android 17 Redroid on the existing Coder VM**.
Keep its custom framework/system apps and persistent data. Android 16 and a
stock Android Emulator do not satisfy this workload. No additional permanent
VM is required.

## Using the protected custom Android 17 device

Inside the Coder VM:

```sh
~/.local/bin/redroid17 status cc
~/.local/bin/redroid17 ready cc
~/.local/bin/redroid17 adb cc shell getprop ro.build.version.sdk
# Only if the provisioned device is stopped and you own its lifecycle:
~/.local/bin/redroid17 start cc
# At a planned boundary, retaining all data:
~/.local/bin/redroid17 stop cc
```

Device `cc` is `redroid17-cc`, ADB `127.0.0.1:5617`, custom Android 17 / API
37, image r1 listed below, volume `redroid17-cc-data`. Commands use the
dedicated ADB server `127.0.0.1:5038`. The manager checks the immutable image,
local port, guard configuration, private cgroup namespace and 4 CPU / 8 GiB /
2048-task limits. `ready` also checks both guard probes inside Android, PID 1's
enforcing profiles, boot completion, package/window services and a valid PNG.
The original privileged AGIAgent APK and permission allowlist were copied
from the retained original container into its protected replacement.

Live validation on 2026-12-11 passed boot, package/window services, repeated
PNG capture, Settings launch and return to Home, both ABI guard probes, private
sysctl mounts and all four libui hashes. The runtime is available for app
testing. Computer Control permissions/roles/session behavior and ARM native
translation still require the app session's own validation; infrastructure
readiness does not certify them.

Computer Control creates uinput devices. The image's `ueventd.rc` has no input
subsystem rule, so Android's ueventd creates their nodes as `/dev/eventN`, and
EventHub, which watches `/dev/input`, never sees them. The host udev rule
`99-redroid-input.rules` runs `redroid-input-node` to add or remove
`/dev/input/eventN` (root:input 0660) in each running container named in
`/etc/redroid/input-containers` (one name per line; `setup-host.sh` creates it
with `redroid17-r2` and keeps an existing list). The kernel doesn't record which
container created a uinput device, so mirroring into every container would let
one device's Computer Control input reach another's screen. To test on another
container, put its name in the list. Both are installed by `setup-host.sh`.

## Protected r2 test device (ready; r2 deviations from stock below)

`r2` is `redroid17-r2`, ADB `127.0.0.1:5619`, image r2 (AOSP
`android-17.0.0_r2`, build `CP4A.261205.010`), new empty volume
`redroid17-r2-data`, own `redroid-fleet-r2.slice` (4 CPU / 8 GiB / 4096
tasks) beneath the fleet slice. It has the same seccomp/AppArmor options, guarded
entrypoint, private cgroup namespace, limits and init patches as `cc`, libui
rebuilt from the r2 tree (frameworks/native `7152882`) and the r1 AGIAgent
APK/allowlist. It was provisioned with:

```sh
python3 ~/.local/share/redroid-fleet/provision17.py --device r2 \
  --source-container quarantined-redroid17r2-cc-20261211 \
  --agiagent-container quarantined-redroid17-cc-20261211
```

Its single guarded boot on 2026-12-11 failed and was contained: `netd1shot`
aborted in `getsockoptTest()` (tethering APEX `libnetd_updatable`), and
`reboot_on_failure` started a shutdown. Android's `EXT4_IOC_SHUTDOWN` on
`/data` returned `EPERM` and its reboot syscall killed PID 1 (exit 159,
SIGSYS); the host and `cc` were unaffected. r2's netd BPF `getsockopt`
program returns early outside the root network namespace
(`isnt_root_netns`), so the self-test reads its sentinel back unchanged. r1's
program has no such check. This is the r2 boot failure from the original
outage, which the private cgroup roots alone do not fix. Host networking is not an
acceptable workaround.

r2 test-device deviation from stock: `netd-getsockopt-netns-r2.patch`
(packages/modules/Connectivity `BpfHandler.cpp`) returns from
`getsockoptTest()` only when the first `SO_ANDROID_DROP_REASON` read fails
with `ENOPROTOOPT` on a 5.15+ kernel, i.e. when the netns bypass handed the
call to a kernel without that option. The rest of netd is unchanged. The
rebuilt `com.android.tethering.apex` (same key/manifest; SHA-256 pinned in
`redroid17.py`) is installed by `provision17.py --apex-dir`. Building it on
the host needed `python` on PATH (a scratch `python -> python3` shim).

Boot 2 (2026-12-12 00:32Z) passed netd, then system_server crash-looped:
`ProtoLogConfigurationServiceImpl` (new in r2) only trusts viewer configs whose
canonical path is under `/system/etc/` or `/system_ext/etc/`. The imported
image has a real `/etc` directory instead of the build's `/etc -> /system/etc`
symlink, so `/etc/core.protolog.pb` is rejected and the `SecurityException`
kills system_server. WM Shell's `/system_ext/etc/wmshell.protolog.pb`
canonicalizes to `/system/system_ext/etc/` and may fail the same check.
Readiness timed out and the tooling killed r2.

Boots 3-4 (2026-12-12 00:39Z/00:45Z) found the cause. Redroid's first-stage
init (`system/core/init/first_stage_init.cpp`, "cgroup fix") bind-mounts
`/system/etc` onto `/etc`. The kernel reports such files at the mount
path, so `realpath("/etc/core.protolog.pb")` stays under `/etc/` even
with `/etc` entries pointing elsewhere. A container-layer symlink tried in
boot 3 was hidden by the mount and has no effect (it remains, inert, in
`redroid17-r2`). r1 has the same mount but no trust check. No
provisioning-only fix exists. Options: skip the bind mount when `/etc`
already resolves to `/system/etc` (init rebuild), extend ProtoLog's trusted
paths (framework rebuild), or ship an image whose `/etc` is the build's
symlink. Every r2 boot was contained; the host and `cc` were unaffected.

The image already has `/etc -> /system/etc`; Docker's init layer (hostname,
hosts, resolv.conf, mtab) replaces it with a directory, so a re-import cannot
help. r2 test-device deviation from stock: `init-etc-r2.patch` changes only
Redroid's own first-stage `/etc` "cgroup fix". It mounts a tmpfs on `/etc`,
bind-mounts each `/system/etc` entry into it (libbase's `ReadFileToString`
refuses a final symlink), and symlinks only `*.protolog.pb`, whose realpath is
then under `/system/etc/`. The stripped `ramdisk/init` replaces `/init` via
`provision17.py --replaced-dir ~/.local/share/redroid17-r2-files`; readiness
checks its hash. Both rebuilt files (this `init` and the tethering APEX), their
hashes and rebuild steps are kept in `templates/gcp-dev/redroid/r2-files/`. A first attempt that symlinked every entry made logd abort
(boot 5). Boot 6 (2026-12-12 01:03Z) reached ready in 15 s.

r2 test-device deviation from stock: `provision17.py` adds `REAL_GET_TASKS` to the AGIAgent privapp allowlist (applied live 2026-12-12), so agi-mobile #193 (B2B-227) can detect the user's own task, which a session reuses and destroys on close.

r2 test-device deviation from stock: r2's system `AGIAgent.apk` is a local aUserDebug build that requests `REAL_GET_TASKS` (applied live 2026-12-12, original kept off-repo), because Android grants a privileged permission to a /data update only when the system app requests it; rebuild it from agi-mobile main plus the `REAL_GET_TASKS` uses-permission in `androidagentnative/app/src/debug/AndroidManifest.xml`, signed with the same debug key (versionCode 1).

r2 app status (origin/main a7c81a5f): the /data update stays privileged with
ACCESS_COMPUTER_CONTROL granted, and the ASSISTANT role is held. Computer Control
sessions do not open. r2's extension (API v5) lacks
`ComputerControlExtensions.isSessionCreationAvailable(Context, int)`, which
the SDK reflects on, so it falls back. ComputerControlAppDeviceTest also
fails earlier: r2's Screen automation settings page closes immediately.
`/dev/input` mirroring into r2 was not exercised.

r2's container PID limit is 4096 (cc keeps 2048), equal to its slice's
TasksMax. A full ComputerControlDeviceTest suite exceeded 2048: each session
leaks a thread, plus MediaFocus threads (1847 tasks idle after the suite, 1131
after a fresh boot). `redroid17 limits r2` applies the configured limit in
place with `docker update --pids-limit`, after the guard checks, and re-checks
the device. Restart r2 (`redroid17 stop r2 && redroid17 start r2`) before a
full device suite.

For a runner that invokes ADB directly:

```sh
(
  eval "$(~/.local/bin/redroid17 env cc)"
  export PATH="$HOME/android-sdk/platform-tools:$PATH"
  adb -H 127.0.0.1 -P 5038 -s 127.0.0.1:5617 shell getprop sys.boot_completed
  # Run TheAddress's device tests here, selecting this serial explicitly.
)
```

`start` operates only an already provisioned protected container; it never
creates a bare privileged replacement or follows a mutable image tag.
`stop` sends SIGKILL to that exact container only. Neither command deletes
data. If a newly started container fails readiness, `start` kills it and
returns an error; it does not leave a failed boot retrying indefinitely.
Original r2 and edge devices remain quarantined; their old ports are not
ready endpoints. The protected `r2` replacement is described below.
Do not repair an app failure by starting those originals. New images and
devices need an explicit infrastructure change and validation.

For an infrastructure operator rebuilding the protected runtime from a retained
stopped r1 container (target name must be absent):

```sh
sudo -n bash ~/.local/share/redroid-fleet/setup-host.sh
bash ~/.local/share/redroid-fleet/build-libui17.sh ~/aosp/redroid-17
python3 ~/.local/share/redroid-fleet/provision17.py \
  --source-container quarantined-redroid17-cc-20261211
redroid17 start cc
```

Provisioning verifies the source image ID, preserves the named data volume,
copies the privileged AGIAgent APK/allowlist, and applies the reviewed init
patches and rebuilt Android 17 graphics libraries. The build script requires
the retained configured r1 source tree at frameworks/native revision
`571d7546f7c109cde9cdba9d5b01b013c75e9b14`; it builds only libui and its
dependencies, with 12 jobs by default. It never replaces an existing target, starts a quarantined source,
or deletes images/volumes. Normal application work does not need provisioning.

The template installs the manager and host guards on future workspace starts;
it does not auto-start Android, download custom images or erase device data.
Publishing the template does not require updating/restarting a running
workspace; install reviewed runtime files live instead.

## Deployment and nested virtualization: verified facts

Checked 2026-12-11 in project `flight-agi-443602`:

| Component | Instance | Zone |
| --- | --- | --- |
| Coder control plane | `coder-server` (e2-medium) | `southamerica-east1-a`, São Paulo |
| Coder workspace john-agi/dev | `coder-john-agi-dev` (n2-standard-32) | `southamerica-east1-a`, São Paulo |

The VM requests `advancedMachineFeatures.enableNestedVirtualization=true`.
The **effective organization policy overrides that request**:

```sh
gcloud resource-manager org-policies describe \
  constraints/compute.disableNestedVirtualization \
  --project=flight-agi-443602 --effective --format=json
```

Observed result: `booleanPolicy.enforced: true`. Guest Linux
`7.0.0-1021-gcp` exposes neither `vmx`/`svm` flags nor `/dev/kvm`. This blocks
hardware-accelerated nested Android Emulator operation. Redroid shares the
host kernel and does not require KVM. Do not keep reinstalling emulator/KVM
packages or repeating policy checks. Revisit only after an explicit policy
or VM configuration change, and verify both effective policy and guest KVM.

## What caused the outage

Starting `local/redroid:17.0.0-r2-cc` as an unconfined privileged container
failed to create process groups under `/sys/fs/cgroup/system/uid_0` with
`ENOENT`. Critical Android services, including `apexd-bootstrap`, failed.
Android init's `reboot_on_failure` then entered its shutdown path:

1. SysRq terminated host tasks, including workspace services.
2. Android attempted to unmount `/data` and issued `EXT4_IOC_SHUTDOWN`.
3. `/data` was a Docker volume on the workspace root ext4 filesystem. The
   ioctl shut down that filesystem, causing host `Input/output error` and
   loss of Coder/SSH access.

A Docker privileged container shares the host kernel. A filesystem shutdown
affects the underlying filesystem, not just the container's mount namespace.
CPU/RAM limits, a private PID namespace, and a different Docker data volume
alone do not prevent this failure.

Serial logs captured the missing cgroup, failed critical service, SysRq and
filesystem-shutdown sequence. Saved Claude Code **tool invocation records**
identify the repeated starts: parent session
`65cfa233-7c40-48a0-9c66-ae9e30c0d46c` in `~/dev/agi-mobile`, with worker
`agent-ab9fe576ec23f0f06` explicitly starting `redroid17r2-cc` at
04:19:49 UTC and 04:43:32 UTC (01:19:49 and 01:43:32 São Paulo).
Another worker started its r2 run script at 04:07:26 UTC. The parent restored
Docker services and started r1 devices between attempts. This attributes the
commands to those sessions, not to a person manually requesting a crash.
No new Coder build explained these repeated failures; build 328 remained
current. The early guest reboot's individual initiator was not independently
established. Later GCE reset/stop/start actions were infrastructure recovery.

## What agents should and should not do

- Use a reviewed, pinned image with **explicit** enforcing AppArmor and
  seccomp profiles. Docker's defaults do not protect privileged containers.
- Preserve separate `/data` volumes, local-only ADB, private namespaces,
  resource limits, `restart=no`, and `SIGKILL` as the stop signal.
- Stop a failed Android container once, retain bounded logs, and diagnose it.
  Do not loop failed starts, reboot Android, bulk-restart containers, restart
  Docker/containerd, or restart the workspace to repair an app test.
- Never start `quarantined-*`, remove the protection options, or copy an old
  bare `docker run --privileged` command. Do not prune images/data volumes.
- A new custom image needs the harmless host-guard probe before its first
  Android boot, then Android boot/package/window/display validation. Existing
  app-specific Computer Control permissions, assistant role and behavior
  still require the app's own tests.

## Host guard

`redroid-host-guard.apparmor` denies writable SysRq and selected host-global
controls. `shutdown-seccomp.json` returns `EPERM` for the filesystem-shutdown
ioctl (`0x8004587d`, including low-32-bit aliases) and kexec syscalls. A reboot
syscall terminates its calling process with `SCMP_ACT_KILL_PROCESS`; Android
PID 1 therefore exits instead of entering a recursive abort loop.
The profile is explicitly supplied even when `--privileged` is needed for
Binder/mount compatibility. These are protections against the observed
accidental failure, **not isolation from a malicious privileged image**.

`host-guard-probe.c` never writes SysRq. It checks that opening SysRq for
writing is denied, tries the shutdown ioctl only on an anonymous memfd
(never a disk-backed file), and checks that an ordinary pipe ioctl works.
All three passed on the recovered host with Docker 29.7.1. This test must
also pass inside each running Android container; PID 1 must retain enforcing
AppArmor and seccomp filtering. Do not test protection by issuing real host
shutdowns or by touching the live filesystem with that ioctl.

The seccomp profile explicitly supports x86-64, i386 and x32. Omitting the
compatibility architectures kills Android's 32-bit BoringSSL startup test
with SIGSYS. That happened during initial guarded validation; the host
remained healthy, and the profile was corrected before release. A separate
static i386 probe verifies SysRq denial, filesystem-shutdown ioctl denial
and an ordinary ioctl without requiring multilib libc. The 64-bit probe
also checks a request with high bits set, preventing a truncation bypass.
It verifies reboot filtering in a child using invalid reboot magic values;
those values cannot reboot anything even if the filter is absent.

The static custom entrypoint checks host mmap entropy (32/16) and that
unprivileged BPF is disabled (1 or 2), then shadows those controls with private
tmpfs files. The init rc patch reapplies their mounts after first-stage init
mounts `/proc`, and fails the boot if they are missing. Android can write its
expected values without retuning these host controls. The host's observed
values remain 32/16/2. `netd` and `netd1shot` receive `CAP_BPF` inside the
container so map creation can work while the host keeps unprivileged BPF
disabled. Their original Android capability lists did not include it.

The custom r1 image includes two graphics paths. On this GPU-less VM its
minigbm allocator repeatedly exits and restarts SurfaceFlinger/zygote.
Provisioning disables that allocator and removes its AIDL allocator and
stable-C mapper declarations. The existing Redroid software HIDL allocator,
mapper and composer remain. Android 17's libui normally requires mapper 4
or newer at OS API 36+, even when the product's first API level is 34.
`libui-redroid-mapper.patch` permits its existing Gralloc2 fallback only when
`ro.hardware=redroid`; the framework remains Android 17 / API 37.
Build and install both system and vendor copies, in both 32-bit and 64-bit
forms: the hardware composer loads the vendor library. Readiness checks all
four hashes. The init patch also disables HWC composition prediction, matching
the existing workaround for Redroid's older software display driver.
Do not add a GPU VM or change the image to Android 16 to address this conflict.

The original custom framework image is retained; these versioned runtime
patches live in `android17-init.c`, `android17-guard.rc` and `patch-android17.py`.
The entrypoint also creates the `system` and `apps` roots in the private
cgroup subtree before critical Android services start. r2 must still pass its
own boot and app validation before being offered as a supported device.

The initial AppArmor profile also blocked init's mandatory mmap entropy
configuration. Its fatal handler recursively aborted when reboot returned
EPERM, eventually producing `OOMKilled=true`. Increasing RAM did not fix
that loop. Reboot filtering was changed to terminate the calling process,
and the custom entrypoint handles mmap compatibility separately. This
validation failure was contained; the host retained over 110 GiB available.
The custom device has an 8 GiB / 4 CPU parent slice outside its private
cgroup namespace, beneath the aggregate 64 GiB / 20 CPU fleet slice.

The AppArmor profile belongs in `/etc/apparmor.d/redroid-host-guard` for
loading after reboot; seccomp and the static probe live in `/etc/redroid`.
The template setup installs these without restarting Docker or the VM.
It also loads `af_key`, needed by Android 17 networking.

Docker's [seccomp implementation](https://github.com/moby/moby/blob/master/daemon/seccomp_linux.go)
loads an explicitly supplied profile for privileged containers. A separate
[Android 17 container project](https://github.com/Etesian-design/redroid/blob/master/README.md)
documents the same SysRq/filesystem-shutdown hazards and image-level init
patches. We retain our required custom images and enforce the guard outside
Android; its build should also remove host-global shutdown operations.

## Recovery evidence and preserved data

Both disk snapshots completed: `dev-root-prerecovery-20261211` and
`dev-root-secondcrash-20261211`. The second recovery stopped the workspace,
attached its root disk to a temporary rescue VM, disabled stale Docker
restart state offline, then reattached the same root disk to the workspace.
The temporary VM was for disk repair only, not Android hosting.

Original Docker configurations are backed up under
`/var/backups/coder-recovery-20261211/<container-id>/`. Six experimental
containers were retained as `quarantined-<original-name>-20261211`, with
restart disabled. Their images and named volumes remain intact. Private
serial logs and authentication-bearing startup metadata are not committed.

Custom image IDs retained locally:

- r1: `sha256:cfe5c272ad10367dcfcab2f2b40db32fe721e4959a423d1c48fd07ce139f3153`
- r2: `sha256:cf298b6f157582f10c807762b3eb36d2020270ebfc469b31130824d081235525`

The live readiness note is `~/notes/workspace-recovery-2026-12-11.md`.
The agreed handoff to Claude session `65cfa233-7c40-48a0-9c66-ae9e30c0d46c`
uses `~/notes/agent-handoffs/redroid17-status.json`. That session polls once
per minute while continuing host work. Only after device validation passes,
write `redroid17-ready.md` in the same directory atomically, then atomically
set `ready=true` in the JSON. The recipient validates readiness again and
writes `redroid17-ack.md`. Never publish a ready file for a partial boot.
Do not infer readiness merely from Docker being active. During recovery,
other sessions can continue builds and non-device tests, then connect only
to a device explicitly recorded as READY in that note.
