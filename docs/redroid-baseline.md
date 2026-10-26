# Redroid app baseline: backup and recovery

The **redroid-app-baseline-v1** package is preserved in the private
[GitHub release](https://github.com/john-agi/dev-infra/releases/tag/redroid-app-baseline-v1-20261026).
The tracked [artifact catalog](../templates/gcp-dev/redroid/baseline-artifact.json)
pins every download by name, byte count and SHA-256. It contains no credentials.
The release holds the exact original manifests, APKs, generated content,
generators, native recipes, golden archive, reports, screenshots/XML, historical
cold backups and integrity seals captured by its inventory. Later live-run files
are outside that checkpoint. Large artifacts stay out of Git history.

The template embeds the catalog and [recovery command](../templates/gcp-dev/redroid/baseline.py)
as `~/.local/bin/redroid-baseline`. Startup installs only these small files.
Fetching the package is explicit, requires access to this private repository,
and does not access ADB or Docker. Workspace deletion or disk loss can destroy
the local copy, but the GitHub release remains available.

## Recover the operator package

Authenticate `gh` to an account with access to `john-agi/dev-infra`, then run:

```sh
redroid-baseline fetch
redroid-baseline verify
```

Without an updated template, use the checked-out command directly:

```sh
python3 templates/gcp-dev/redroid/baseline.py fetch
```

The default destination is `~/.local/state/redroid-fleet/app-baseline/`.
Downloads are cached under `~/.cache/redroid-baseline/v1-20261026/` and verified
individually before archive assembly. The assembled archive, inventory and every
extracted file are checked before both original seals are verified. Internal
relative symlinks and read-only golden-file modes are preserved; absolute paths,
escaping links, hardlinks, duplicates and unlisted members are rejected.

An existing destination is **verified, never overwritten**. If it differs, keep
it and choose a fresh `--output` directory. A failed extraction leaves its new
partial directory for diagnosis; move that directory aside before retrying.
The downloader reserves space for the archive parts, assembled archive, extracted
files and at least 3 GiB free. It never deletes the current operator package,
device data, backups or other tasks' files. Different revisions use new tags,
catalogs and cache directories; there are no automatic upgrades.

```sh
redroid-baseline fetch --output "$HOME/baseline-recovery-check"
redroid-baseline verify --output "$HOME/baseline-recovery-check"
```

The archive inventory explicitly records five omitted **unsealed negative-test
nodes**: three absolute symlinks and two FIFOs under historical host-control
fixtures. Their types/targets are retained as metadata. All regular files and
all original input/evidence-seal members are included. These nodes are not
Android data or provisioning inputs. Android filesystem metadata is preserved
inside the unchanged cold `data.tar`; the host recovery command never extracts
that inner archive into a device volume.

## Restore a device deliberately

The actual Android restore unit is the pinned stock image plus the stopped-source
`golden/images/v1/data.tar`, SHA-256
`50c5558b9a0e45dc688ab87e72176c88312711fe033751b76f1f5fed1fadc700`.
A Docker image alone does not contain app data. Every device must keep a separate
writable `/data` volume. Never copy a live volume or share a writable one.

After recovery, read the package's `README.md` and `HANDOFF.md`. They contain the
qualified bounded `golden.py restore`, `verify_clone.py`, repeated `baseline.py
apply`, and `lifecycle.py reset-reseed` commands. Obtain an exclusive lease,
inspect actual workers, preserve their work, and choose fresh evidence paths
before any device mutation. Restoring the operator package is not authorization
to overwrite a device.

The frozen v1 recipes retain their original operator and coordinator paths:
`/home/john-agi/.local/state/redroid-fleet/app-baseline/` and
`/home/john-agi/dev/Android-App-Graph/.claude/worktrees/coord-57/.coord/`.
On this owner's recreated workspace, recover to the original operator path and
have the coordinator establish current leases at the documented location.
Archived lease receipts are historical: **do not import them as active leases**.
On another account/path, keep this archive unchanged and qualify a separate
portable revision before executing recipes. The host download and seal check
itself supports any destination.

## What the release establishes

At the October 26, 2026 setup handoff, all 20 Android 16/API 36 devices passed all 12
required apps: **240 pass, 0 fail, 0 blocked**. The package records exact APK
versions/hashes and equivalent synthetic content, native list/detail/search and
saved-state checks, repeat provisioning, repeated cold restore, restart,
container recreation and clean-reset recovery. Final Home/release proofs and
the original failures and explicit recoveries are retained. The fixed content
date anchor is `2026-10-25T12:00:00Z`; it must not advance automatically.

The twelve apps are Fossify Messages, Android Contacts, Fossify Calendar,
Fossify Gallery, Material Files, Tasks.org, jtx Board, Markor, My Expenses,
VLC, Librera and Aisleron. Complete targets and source provenance remain in the
sealed package's `manifest.json`; final readiness is in `baseline-release.json`.
Measured setup caps are four cold-copy workers and ten native validators.

Gallery's native video rendering is limited on the pinned image; required photo,
favorite and media-indexing checks pass, and VLC video/subtitles pass. MMS and
host-speaker audibility are not qualified. Android IDs are copied; host serials,
containers and private volumes are distinct. Per-app SSAID enumeration was
unavailable. These limits are documented in the sealed reports.

This is a **historical release**, not a claim that live devices remain unchanged.
Device 14 subsequently completed a separate Files replay. Public fixtures were
reported unchanged and the device released on Home, but private app-state equality
was not established. That handback does not renew whole-baseline acceptance.
No device actions, graph experiments or model calls are part of package backup
and recovery. Provisioning code remains the qualified sealed operator release;
refactoring it into the application repository requires a new reviewed revision.

## Maintain a new revision

Run the host-only tests before changing the recovery command:

```sh
python3 tests/redroid/test_baseline.py
python3 tests/redroid/test_fleet.py
terraform -chdir=templates/gcp-dev fmt -check
terraform -chdir=templates/gcp-dev validate
```

To archive a new qualified package, use `redroid-baseline pack --source PATH
--output NEW_DIRECTORY --release NEW_TAG`. It checks both original seals,
requires a fresh destination, verifies every archived byte against the captured
inventory, and splits the compressed
archive into assets smaller than GitHub's per-file limit. Full historical export
requires read permission for every regular file; the v1 negative controls contain
root-owned unreadable fixtures, so its archival export used bounded privileged
read access. Fetch and verification run as the normal workspace user.
New unrelated run files do not invalidate the captured checkpoint. A changed
included file fails verification. `finish` accepts the same arguments as `pack`
and can finalize an interrupted export only when its complete archive matches
the original inventory and original seals; it cannot replace an existing catalog.

Publish all parts and the inventory to a new private release, download them again
into an empty cache, restore to a fresh directory and verify both seals. Only then
commit the matching catalog and publish the reviewed template. Keep existing
release assets, tags, original manifests and seals unchanged. See
[GitHub's release limits](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases).
