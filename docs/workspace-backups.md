# Coder backup inventory — 2026-12-11

Scope: disk snapshots and machine images in GCP project `flight-agi-443602`,
Coder disks, and the documented local Coder recovery directories. This is not
an inventory of every application database, GitHub release or other project.

## Cloud snapshots

There are **10 disk snapshots**: **5 Coder/workspace snapshots** and **5 App
Graph staging snapshots**. Dates below are creation dates, which can differ
from dates embedded in names. Stored sizes are the API's `storageBytes`, not
the source disk's provisioned capacity.

| Snapshot | Created | Reported stored size | Purpose / retention recommendation |
| --- | --- | ---: | --- |
| `coder-server-premove-20261209` | Dec 9 | 5.4 GiB | Keep: latest listed control-plane snapshot |
| `dev-root-premove-20261209` | Dec 9 | 378.3 GiB | Recent migration rollback; review after the one-week migration retention window |
| `dev-root-prerecovery-20261211` | Dec 11 | 457.3 GiB | Keep short term: incident recovery/forensic fallback |
| `dev-root-secondcrash-20261211` | Dec 11 | 2.2 GiB | Keep short term with the other incident snapshot |
| `dev-root-preexpand-20261211` | Dec 11 | 457.3 GiB | READY: current workspace backup before expanding the disk to 2 TiB; keep |

The five `app-graph-staging-w-us-west1-a-*` snapshots were created November
20–24 and report about 9.6 MiB combined. They protect a separate staging
worker disk, not Coder; they are not a worthwhile storage-saving target here.

Standard snapshots are stored separately from the source disk. Deleting them
does not free space on the VM root filesystem. Their storage is incremental:
blocks still needed by retained snapshots are reassigned rather than deleted.
Consequently, a deleted snapshot's reported size does not guarantee the same
reduction in billed storage. See
[Google's snapshot storage and deletion explanation](https://docs.cloud.google.com/compute/docs/disks/snapshots).

The current backup protects only the workspace root disk. It does not replace
the control-plane snapshot, which contains Coder's database/configuration.
All 10 listed snapshots are READY; their reported stored sizes total about
1.27 TiB. This is backup storage outside the VM, not extra root-disk usage.

## Completed cleanup

After the disk expansion, the user authorized deleting the November 13 Coder
snapshot pair. Both were deleted on 2026-12-11 and confirmed absent from the
project's snapshot list:

- `dev-root-premove-20261114` — previously reported 169.3 GiB stored.
- `coder-server-premove-20261114` — previously reported 6.0 GiB stored.

The latest workspace and control-plane backups were verified READY before
and after deletion. No live disks, containers or local backup archives were
removed by this cleanup.

## Other backup copies

- **0 GCP machine images** were listed in this project.
- **2 Coder persistent disks**, both attached: the workspace root and the
  30 GiB `coder-server` disk. No unattached Coder backup/rescue disks remain.
- Control-plane `/var/backups/coder`: **2 archives**, about **203 MiB** total:
  `premove-20261114.tgz` (November 13) and `premove-20261209.tgz` (December 9).
  The older archive remains a cleanup candidate; it was not included in the
  snapshot deletion. Keep the newer archive. These files are on the control-plane VM.
- Workspace `/var/backups/coder-recovery-20261211`: **61 container-configuration
  backup directories**, about **832 KiB** total. Keep these small recovery
  records; they are not full Android data-volume backups.

## Review before deleting

The November 13 local archive remains a potential cleanup candidate. Keep
a current verified workspace restore point and the latest
control-plane backup. Preserve the recent migration and incident snapshots
through their recovery window, then review them together.

The repository's migration procedure recommends retaining migration snapshots
for about one week. This inventory identifies candidates; it does not
authorize deletion or establish that a restore test has been performed.
