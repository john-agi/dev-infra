# Workspace storage

The workspace uses a **2 TiB (2048 GiB) zonal pd-balanced root disk** in
`southamerica-east1-a`. The template's `google_compute_disk.root.size` is the
source of truth for capacity. Repositories, build outputs, caches, Android
images/data and test evidence all persist across workspace restarts.

## Why the 1 TiB disk filled up

On 2026-12-11, before expansion, the root filesystem had approximately
991 GiB usable capacity, 943 GiB used and 48 GiB available: 96% usage.
The two Android source/build trees under `~/aosp` together occupied about
538 GiB after accounting for shared hard links. Their build outputs alone
used about 262 GiB. Other large consumers were retained agent worktrees and
test evidence. The measured contributors included:

| Data | Approximate allocated space |
| --- | ---: |
| `~/aosp/redroid-17/out` | 124 GiB |
| `~/aosp/redroid-17-r2/out` | 138 GiB |
| Rust build outputs in `~/dev/agi-mainframe-wt` | 96 GiB |
| `~/dev/agi-mobile/.claude/handoff/evidence` | 28 GiB |
| Test runs under `~/notes/app-graph-*` and other notes | 43 GiB |
| Docker/containerd images, container layers, volumes and cache | 60 GiB |
| `~/.local` tools and artifacts | 34 GiB |
| `~/.gradle` | 22 GiB |
| `~/.cache` | 17 GiB |

This is not a complete inventory. Android source checkouts and Git object
storage also consume substantial space. The Android trees share hard links:
separate `du` totals for each full tree must not be added, because that can
count the same allocated blocks twice. Measure their common parent in one
`du` invocation when calculating the combined total.

The broader `~/dev` directory used about 180 GiB; that includes the Rust
builds and mobile handoff evidence above, so it is not an additional 180 GiB.
No large deleted files still held open by processes were found.

The user authorized cleanup if there was a clear easy win, otherwise capacity
growth to about 50% usage. Reaching that target on the old disk would require
removing roughly 450 GiB. No clearly disposable set of that size was identified.
The selected change preserves existing data and expands the same disk online.
Provisioned disk capacity, and therefore its capacity-based storage charge,
doubles; compute capacity is unchanged.

The live expansion completed with the VM still running: GCP reports 2048 GiB,
the mounted ext4 filesystem reports 43% usage and approximately 1.12 TiB free.
The boot ID and Redroid container's start time remained unchanged; Docker,
containerd, AppArmor and Orca stayed active, and a filesystem write/fsync check
passed. No files or snapshots were deleted as part of this operation.

Potential future cleanup should review obsolete Rust targets, test evidence
retention and Android incremental-build outputs with the agents using them.
Do not treat all caches as disposable during active builds. Preserve custom
Android images, named data volumes, source changes and recovery evidence; do
not run broad Docker prune commands to address this usage.

## Online expansion

Google supports expanding an attached Persistent Disk without restarting its
VM. Back up first, then enlarge the disk, partition and filesystem as needed.
See [Google's disk expansion procedure](https://docs.cloud.google.com/compute/docs/disks/resize-persistent-disk).

The 2026-12-11 pre-expansion snapshot is
`dev-root-preexpand-20261211` in project `flight-agi-443602`, stored in
`southamerica-east1`. The existing root disk is
`coder-91239cbf-02d2-4971-90f0-9de5bf0c9c6b-root`.
See the [backup inventory and cleanup candidates](workspace-backups.md) for
the other snapshots and local recovery copies.

For an operator performing an authorized increase:

1. Confirm the disk attached to the intended VM, current size, available quota,
   root filesystem/device and GPT partition layout. Capture the boot ID and
   running service/container state for comparison afterward.
2. Create a current snapshot and verify its status before partition changes.
3. Resize that same disk with `gcloud compute disks resize`, specifying the
   project, zone and new size in GiB.
4. Inspect `lsblk` and `df`. If the guest has not already expanded automatically,
   grow the verified root partition with `growpart`, then its ext4 filesystem
   with `resize2fs`. On this VM these are `/dev/sda` partition `1` and
   `/dev/sda1`; verify rather than assuming those names on another VM.
5. Verify the resulting free space, filesystem health, unchanged boot ID and
   continued service/container operation.
6. Match the Terraform disk size to the live capacity, validate it, commit and
   push the repository, then publish the Coder template. Do not run
   `coder update` on the active workspace just to publish this change.

Disk size cannot be reduced in place. Never lower the template's size below
the existing disk. A template publication alone does not expand an already
running filesystem; the live expansion and its verification are separate.
