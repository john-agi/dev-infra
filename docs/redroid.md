# Local Android fleet on Coder

Run these commands on `john-agi/dev` (`coder-john-agi-dev`, `southamerica-east1-a`,
project `flight-agi-443602`). From the Mac, connect with `coder ssh dev`.
The implementation lives in [`templates/gcp-dev/redroid`](../templates/gcp-dev/redroid),
and the template installs it as `~/.local/bin/redroid-fleet` on workspace starts.
The actual Git remote for this infrastructure repository is
`https://github.com/john-agi/dev-infra.git`.

The default is the unmodified Redroid system image with **system apps only**.
Setup and device startup do not install additional apps. The optional
app-validation commands below are separate from normal fleet operation.

The twelve-app synthetic baseline is preserved separately as a sealed cold data
archive, APK inventory, seed recipes and validation history in a private GitHub
release. See [baseline backup and recovery](redroid-baseline.md). The template
installs `redroid-baseline`, a host-only download and integrity checker; it never
starts, resets, installs apps on, or restores an Android device at startup.

## From a session inside the Coder VM

Run commands directly in the VM terminal; no SSH tunnel is needed for local
automation. The fleet manager is already installed at
`~/.local/bin/redroid-fleet`. If an older shell cannot find it, use that full
path or add `~/.local/bin` to that shell's `PATH`.

```sh
redroid-fleet status             # inspect existing devices first
redroid-fleet start 1            # ensure device 01 is running; wait for boot
redroid-fleet ready 1            # verify boot, package manager, SurfaceFlinger setting, window service and PNG capture
redroid-fleet adb 1 shell        # interactive Android shell; exit to return
```

Device 01 is `redroid-01`, with ADB serial `127.0.0.1:15555`. It uses the
pinned stock Android 16 image (API 36). Fleet commands select the dedicated
local ADB server at `127.0.0.1:5038`; the device port and ADB server port serve
different purposes. For a runner that invokes `adb` directly, use
`redroid-fleet run` or the subshell environment shown below, and select the
device serial explicitly. Existing shell ADB settings may point elsewhere.

`redroid-fleet start 4` ensures devices 01–04 are running. Device N uses port
`15554 + N`; up to 20 devices are configured. Start with one and measure your
actual workload before increasing concurrency. Twenty devices passed short
synthetic tests; 16 or fewer retained more room for coding and builds.
Each device has its own persistent `/data` volume and a 2-CPU / 4-GiB limit.
Stopping, restarting or recreating a container preserves its data; `reset`
explicitly deletes that device's data.

For a long task, run this inside tmux, replacing the runner path:

```sh
redroid-fleet run --minutes 120 -- python3 /path/to/runner.py
```

This supplies the local ADB environment and maintains a bounded workspace
keepalive while the task runs. At the time limit it terminates the task.
Idle containers alone do not keep Coder awake, and devices must be started
explicitly after a workspace restart.

The repository on this VM is `~/dev/dev-infra`; this runbook is
`~/dev/dev-infra/docs/redroid.md`. The installed runtime files live in
`~/.local/share/redroid-fleet`. No setup, image pull, or template update is
needed for ordinary use of this existing installation.

## Lifecycle commands

```sh
redroid-fleet setup              # idempotent host prerequisites; sudo required
redroid-fleet pull               # explicit pull of the reviewed digest
redroid-fleet start 1            # start 01; wait for Android services and PNG capture
redroid-fleet status
redroid-fleet adb 1 shell getprop ro.build.version.release
redroid-fleet logs 1             # last 200 container log lines
redroid-fleet adb 1 logcat -d -t 200   # Android logs are usually more useful
redroid-fleet restart 1          # retain /data
redroid-fleet recreate 1         # replace container, retain /data
redroid-fleet stop 2 3 4         # retain /data
redroid-fleet stop               # stop this fleet only, retain every /data
redroid-fleet ready 1
# DESTRUCTIVE, intentionally separate: removes ONLY device 20 and its volume
redroid-fleet reset 20 --confirm redroid-20
```

`ready` requires boot completion, a package-manager response,
[composition prediction turned off](#surfaceflinger-composition-prediction), a
responsive window-service dump and a structurally complete PNG from `screencap`.
A device with prediction on fails at once, without waiting out the deadline. The PNG
check verifies chunk framing, checksums, nonzero dimensions, image data and the
end marker; it does not interpret pixels. Commands, ADB server startup and
polling share the 240-second readiness deadline. A failed attempt reports its
stage, exit code and bounded stdout/stderr excerpts, including errors returned
with exit code zero. Readiness does not launch apps, change settings or restart
Android. It is a point-in-time service/display check; applications still need
their own accessibility, screen-state and behavior validation.

Docker `healthy` is a lighter probe: boot completion, running ADB and a bounded
window-service response. It does not capture the display or prove that Home,
UIAutomator or an app is usable. Missing services and malformed capture output
require diagnosis; these checks do not repair Android or establish why it failed.

`start N` starts IDs 1 through N without stopping higher IDs. Maximum 20.
Each ID has a stable container name `redroid-01` … `redroid-20`, a Docker volume
`redroid-data-01` … `redroid-data-20` mounted over the **entire `/data`**, and ADB
serial `127.0.0.1:15555` … `127.0.0.1:15574`. The Docker bridge is dedicated to
this Compose project. ADB ports bind only to IPv4 loopback.

Volumes live on the persistent workspace root disk. Ordinary stops, Docker
recreates, and workspace stops retain them. Workspace deletion/disk loss does
not. Use quiesced volume backups or a disk snapshot for disaster recovery.
Do not run Compose `down -v`, prune these volumes, or share a data volume across
running devices. Reset stops/removes exactly one named device before deleting
its volume and leaves it stopped. Do not reset a device assigned to a run.

## Isolated ADB and workspace lifetime

Fleet commands always use a local ADB server on `127.0.0.1:5038`, independently
of the Mac/Tailscale `ADB_SERVER_SOCKET` configured in existing shells. No shell
startup files are changed, and the Mac's ADB server is never killed. For a
runner that calls `adb` itself, use a dedicated subshell:

```sh
(
  eval "$(redroid-fleet env)"
  export PATH="$HOME/android-sdk/platform-tools:$PATH"
  adb devices -l
  adb -s 127.0.0.1:15555 shell echo ready
)
```

For unattended work, use tmux and the bounded run wrapper:

```sh
tmux new -s android-run
redroid-fleet run --minutes 120 -- python3 /path/to/runner.py
```

The wrapper supplies the local ADB environment and SDK PATH. Choose serials
explicitly in your runner. It writes a lease while its child runs, with a
30-second heartbeat, process start identity, boot ID, and a maximum duration of
12 hours. The existing workspace keepalive checks these leases in addition to
its agent/typing checks; scheduled checks alone still do not count. Stale leases
expire after three minutes, and previous-boot/reused-PID leases do not count.
An immediate API check and a check each minute fail the run if keepalive fails.
A run timeout terminates its process group, removes the lease and returns 124;
normal completion returns the child status. Daemonizing outside that process
group is unsupported. Use tmux to survive SSH disconnects.

Running containers **alone do not extend the deadline**. Completion/timeout
leaves the normal one-hour auto-stop window and other activity checks intact;
it does not shorten somebody else's deadline. The wrapper leaves devices
running for inspection. `stop` them when finished. Devices do not auto-start
when Docker/the workspace restarts; start explicitly after each VM start.
No permanent idle-shutdown setting is changed.

## Image and kernel requirements

The newest Android version in the [official supported list](https://github.com/remote-android/redroid-doc)
and [registry](https://hub.docker.com/r/redroid/redroid/tags) is 16. Selected tag:
`redroid/redroid:16.0.0_64only-latest`, as published June 29, 2025. Compose pins
its **linux/amd64 manifest**:

```text
redroid/redroid@sha256:18eaf7058f1fbe17378106daa9c02936a7d293e71325db432462086854d9e9f0
```

The multiarch index is
`sha256:7b1e389bd15f37af3bcd06138f5b2ffa7cfba4332bd5ef54c53e99c2f160a15b`.
`pull_policy: never` prevents automatic upgrades during runs; only `pull`
explicitly downloads the pinned digest. To upgrade, change the digest in a
reviewed commit, validate on a separate device/data volume, then recreate at a
planned boundary. Do not reuse a production data volume to trial another
Android major version.

Observed on the running device: Android **16**, API **36**, security patch
**2025-06-05**, ABI list **x86_64,arm64-v8a**, native bridge **libnb.so**, page
size **4096 bytes**. The old security patch remains a limitation despite the
`latest` tag. No Play Store or Google Play Services are installed. Advertising
ARM64 does not establish ARM-only app compatibility. This is not the Mac's
Android 17 / ARM64 / 16 KiB-page environment. Software rendering runs at
720×1280, 320 dpi, 15 FPS; audio, sensors, video, DRM and Google sign-in require
separate app-specific validation.

Linux `binder_linux`, binderfs, 4 KiB host pages, and privileged containers are
required. The image creates its own binderfs/devices per container; it does not
share one host Binder context across Android instances. `use_memfd=1` is set,
but this image's graphics allocator **still needs `/dev/ashmem`**. Without it,
SurfaceFlinger crashes with `output buffer not gpu writeable`, matching
[upstream issue 934](https://github.com/remote-android/redroid-doc/issues/934).

`setup-host.sh` retains the in-tree Binder module and installs only ashmem from
[upstream PR 23](https://github.com/remote-android/redroid-modules/pull/23), pinned
to `f55e1e7515a6dd5f8e0f9569ea79148c08f60816` with a SHA-256-checked archive.
That PR remains unmerged. The small checked-in `ashmem-linux7.patch` adapts
`mm_get_unmapped_area` and `shmem_file_setup` to the Linux 7 headers. Tested on
`7.0.0-1014-gcp`; other kernels are not claimed compatible. DKMS package
`redroid-ashmem/1.f55e1e7.linux7` rebuilds for kernel changes, and module-load
configuration persists across VM starts. Secure Boot was disabled on this VM;
setup fails if the kernel rejects the module. Headers, compiler, make, patch,
curl and Python must exist; setup installs missing DKMS without host upgrades.
If headers are missing, install headers for the running kernel explicitly.
Revalidate after any kernel change. The Android image itself is unmodified.

The setup also loads `iptable_filter` and `ip6table_filter` for Android netd.
No KVM, nested-virtualization policy change, GPU, GKE, VM resize or reboot is
needed. Privileged Redroid containers share the host kernel and are for trusted
workspace workloads; localhost ADB is a host-control boundary.

The reference was
[`agi-mobile-benchmarking-infra/k8s/redroid.yaml`](https://github.com/agi-inc/agi-mobile-benchmarking-infra/blob/d9e7906d0371684f1e2e96e62b5fa8ddd3917da1/k8s/redroid.yaml).
This reuses privileged Redroid, software rendering, Binder requirements, and
boot readiness. It adds full `/data` persistence and conservative local limits.
No assignment workers, benchmark polling, API keys, or Kubernetes resources are
imported. The reference's legacy-route deletion was unnecessary in this
validated setup: HTTPS succeeds as a normal Android app UID.

Android 17 remains a separate source-build experiment via
[redroid-patches PR 8](https://github.com/remote-android/redroid-patches/pull/8)
and its three linked contributions. It is not a published official image, and
its author reports ARM-only apps installing then crashing. It is not installed
or presented as a supported fleet option here.

## SurfaceFlinger composition prediction

Every device boots with `debug.sf.predict_hwc_composition_strategy=0`, which
turns off Android 16's composition prediction. Without it, a device's display
freezes within a few interactions of a dimmed dialog or bottom sheet closing
while an activity starts or finishes, and only a container restart recovers it.

Redroid's guest-mode display driver, `hwcomposer.redroid`, changes layers that
SurfaceFlinger chose to draw itself from Client to Device, which the HWC2
contract forbids. Logcat shows `Invalid device requested composition type
change: Client (1) --> Device (2)`. With prediction on, SurfaceFlinger has
already taken a display buffer for that frame and loses it, logging `Clobbering
a non-null pointer to a buffer`. The display has two buffers, so the second
loss blocks SurfaceFlinger's main thread for good. `screencap` and
`dumpsys SurfaceFlinger` then hang, while `adb shell`, the window service and
Docker health still answer. With prediction off, the driver still makes the
change but no buffer is lost.

SurfaceFlinger reads the property once, when it starts. Redroid's init turns
only `androidboot.*` boot arguments into properties, so Compose's `local-prop`
config writes `/data/local.prop` instead, which init loads on this userdebug
image before SurfaceFlinger starts. Compose writes the file whenever `up`
starts a container: `start`, `recreate`, and the first `start` after `reset`.
`restart` keeps the container and the file already in `/data`. A container
created from a Compose file without the config, or a `/data` replaced from an
archive and then restarted, runs with prediction on until `recreate`. Compose
replaces the whole file each time it writes it, so other overrides belong in
the `local-prop` config, not in a device's `/data/local.prop`.

Check a device:

```sh
redroid-fleet adb 1 shell getprop debug.sf.predict_hwc_composition_strategy   # 0
redroid-fleet adb 1 shell cat /data/local.prop
```

`ready` makes the same property check. A runtime `setprop` also makes `getprop`
print `0` but does not reach a SurfaceFlinger that is already running; `0`
means prediction is off only when init set it from `/data/local.prop`.
`dumpsys SurfaceFlinger` prints `compositionStrategyPredictionState=DISABLED`
with prediction on as well, so that line does not show the setting.

A device whose display has frozen this way answers `adb shell`, while
`redroid-fleet adb 1 shell dumpsys -t 5 SurfaceFlinger` prints
`DUMP TIMEOUT` and still exits 0, and its logcat holds `Clobbering a non-null
pointer to a buffer`. `redroid-fleet recreate 1` recovers it and writes the
file again.

Real devices and the stock Android emulator use other display drivers, keep
prediction on and need no change. Revalidate the setting when the image digest
changes.

## Capacity and validation

Each device is limited to **2 CPUs, 4 GiB RAM, 2048 tasks**, no swap, and
three 10 MiB Docker log files. The shared systemd slice caps the whole fleet at
**20 CPUs / 64 GiB** (`MemoryHigh=56G`), reserving room on the 32-vCPU/125-GiB VM.
The current fixed aggregate limits are sized for this VM; review them before
using smaller workspace machine types. Android logcat uses its own ring buffers;
check `/data/tombstones` and app caches separately from Docker log rotation.

Start preflight requires 20 GiB free disk plus 2 GiB per additional stopped/new
device, and 16 GiB available RAM plus 2 GiB per additional device. These are
admission guards, not storage quotas: app data can grow after startup. Observe
`df -h /`, `docker stats`, cgroup `cpu.stat`/`memory.events`, and disk/CPU/memory
pressure during real runs. The slice caps the aggregate even though individual
limits sum higher. CPU throttling is expected at these caps and must be judged
alongside task latency.

Scale deliberately: **1 → 4 → 8 → 12 → 16 → 20**, inspect measurements after
each stage, and stop increasing on errors, OOM, loss of host headroom or
unacceptable task latency. Twenty devices pass the synthetic stress test, but
host CPU peaks at 99%; use 16 or fewer for routine work pending representative
runner measurements. Idle container counts are not workload capacity.
Optional: reproduce the synthetic checks on the VM from this repository.
These commands install a test APK; skip them to keep devices system-only:

```sh
tests/redroid/smoke-app/build.sh "$HOME/.local/state/redroid-fleet/smoke-build"
python3 -m unittest discover -s tests/redroid -p 'test_*.py'
redroid-fleet start 4
redroid-fleet run --minutes 15 -- python3 tests/redroid/validate.py \
  --count 4 --rounds 30 \
  --apk "$HOME/.local/state/redroid-fleet/smoke-build/fleet-smoke.apk" \
  --out "$HOME/.local/state/redroid-fleet/results-$(date +%s)/stage4"
python3 tests/redroid/summarize.py "$HOME/.local/state/redroid-fleet/results-TIMESTAMP"
```

The probe installs/launches a native APK, finds UI controls by UIAutomator,
taps/types/saves a unique marker in app-private preferences, verifies app-UID
HTTPS, captures screenshots, and repeatedly cold-launches, taps and screenshots
concurrently on every device. It records host and fleet resource counters,
per-task latency, crash buffers, OOM and container restart state. These short
synthetic runs do not certify representative agent/model task throughput.
Run target APKs and the actual automation runner before setting benchmark
concurrency. Target apps may depend on missing Google services, translation,
backend credentials or device capabilities.

## View from the Mac

Use the OpenSSH Coder host (`dev.coder`, installed by `coder config-ssh`).
Keep this tunnel in its own terminal:

```sh
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:25555:127.0.0.1:15555 dev.coder
```

In another Mac terminal, use a separate server so the active emulator server
on 5037 remains intact. Start it with no explicit TCP hostname (ADB otherwise
treats it as remote and refuses to spawn it):

```sh
env -u ADB_SERVER_SOCKET -u ANDROID_ADB_SERVER_PORT -u ADB_SERVER_PORT \
  -u ADB_SERVER_HOST adb -L tcp:5039 start-server
ADB_SERVER_SOCKET=tcp:127.0.0.1:5039 adb connect 127.0.0.1:25555
ADB_SERVER_SOCKET=tcp:127.0.0.1:5039 scrcpy \
  -s 127.0.0.1:25555 --force-adb-forward --no-audio
```

Repeat the tunnel with a different local port for another device (remote port
`15554 + device ID`). Always choose `-s`: a separate Mac ADB server may still
autodiscover local emulators. Close scrcpy and the tunnel when finished; never
use an unqualified `adb kill-server` in a shared shell.

## Publishing and live installation

The Coder template embeds the exact Compose, manager, setup, and patch files;
it installs them on starts without Git downloads or device auto-starts. The
workspace keepalive honors the fleet's run leases. For an already running workspace, copy these files to
`~/.local/share/redroid-fleet`, symlink `fleet.py` as
`~/.local/bin/redroid-fleet`, install the updated `workspace-keepalive.sh` as
`~/.local/bin/workspace-keepalive`, and run `redroid-fleet setup`. Its existing
credential config and timer stay intact.

A Compose change reaches a device only when Compose recreates its container:
`recreate N`, or `start N`, which recreates every device from 1 to N whose
configuration differs, running ones included. `restart` keeps the existing
container. Install a Compose change while no run depends on devices that
`start` would recreate, then recreate each device.

Publish through `coder templates push gcp-dev --directory templates/gcp-dev
--variable project_id=flight-agi-443602`. This does not apply a workspace build.
**Do not run `coder update` during active work**: it stops the workspace.
Pick up the new template version at a planned update/restart. Live installation
allows validation now without disrupting existing work.
