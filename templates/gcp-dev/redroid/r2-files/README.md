# r2 rebuilt files

Two files the protected r2 test device (`redroid17-r2`, AOSP `android-17.0.0_r2`,
build `CP4A.261205.010`) runs instead of the imported image's own. They're
kept here because rebuilding them needs a full r2 source sync (hours). Both
are built from AOSP `refs/tags/android-17.0.0_r2` (manifest "Android 17.0.0
Release 2") plus one patch each; see `../../../../docs/redroid-safety.md`.

| File | Replaces | Patch | SHA-256 |
|---|---|---|---|
| `init` | `/init` (stripped first-stage init from `ramdisk/init`) | `../init-etc-r2.patch` | `8970d556…88f3` |
| `system/apex/com.android.tethering.apex` | the tethering APEX (same key and manifest) | `../netd-getsockopt-netns-r2.patch` | `46fdcec3…1ac0` |

Full hashes are in `SHA256SUMS`, and `redroid17.py` pins the same values:
readiness refuses an r2 whose files don't match.

## Use

    cp -a templates/gcp-dev/redroid/r2-files ~/.local/share/redroid17-r2-files
    (cd ~/.local/share/redroid17-r2-files && sha256sum -c SHA256SUMS)

Then provision r2 with `provision17.py --replaced-dir ~/.local/share/redroid17-r2-files`.

## Rebuild

In an `android-17.0.0_r2` checkout for the Redroid x86_64 target, apply the
patch, build, and update `SHA256SUMS` and the pins in `redroid17.py`:

- `init`: apply `init-etc-r2.patch` in `system/core`, build first-stage init,
  and take the stripped `ramdisk/init` from the product output.
- Tethering APEX: apply `netd-getsockopt-netns-r2.patch` in
  `packages/modules/Connectivity`, then build `com.android.tethering`. The
  host build needs `python` on PATH (a `python -> python3` shim works).
