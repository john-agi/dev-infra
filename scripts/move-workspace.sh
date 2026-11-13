#!/bin/bash
# Move a Coder workspace's VM and root disk to another GCE zone.
# Run from the Mac, at the repo root. Procedure: docs/coder-server.md#moving-to-another-zone.
#
# Stops the workspace, snapshots its root disk, pushes the template with the
# new zone, and rebuilds the workspace from the snapshot in one `coder update`.
# Terraform builds the new disk before deleting the old one; the snapshot is
# kept as the fallback. Never change the zone without restore_snapshot: the
# workspace would get a blank disk and the old one would be deleted.
set -euo pipefail

usage() {
  echo "Usage: $0 <target-zone> [workspace]    e.g. $0 asia-northeast3-a dev" >&2
  exit 1
}
[[ $# -ge 1 && $# -le 2 ]] || usage

TARGET_ZONE=$1
WORKSPACE=${2:-dev}
TARGET_REGION=${TARGET_ZONE%-*}
PROJECT=${PROJECT:-flight-agi-443602}
TEMPLATE=${TEMPLATE:-gcp-dev}
MIN_N2_CPUS=${MIN_N2_CPUS:-32}
REPO_ROOT=$(cd "$(dirname "$0")/.." && pwd)
STAMP=$(date +%Y%m%d)

g() { gcloud --project="$PROJECT" --quiet "$@"; }
log() { printf '\n==> %s\n' "$*"; }
die() { echo "error: $*" >&2; exit 1; }

# --- Preflight -------------------------------------------------------------------
log "Preflight"
WS_JSON=$(coder list --output json 2>/dev/null | jq --arg n "$WORKSPACE" '[.[] | select(.name==$n)] | first')
[[ $WS_JSON != null ]] || die "no workspace named $WORKSPACE"
WS_ID=$(jq -r .id <<<"$WS_JSON")
WS_STATUS=$(jq -r .latest_build.status <<<"$WS_JSON")
DISK="coder-${WS_ID}-root"
SOURCE_ZONE=$(g compute disks list --filter="name=$DISK" --format='value(zone.basename())')
[[ -n $SOURCE_ZONE ]] || die "root disk $DISK not found"
[[ $SOURCE_ZONE != "$TARGET_ZONE" ]] || die "$DISK is already in $TARGET_ZONE"
SNAPSHOT="${WORKSPACE}-root-premove-${STAMP}"

MACHINE_TYPE=$(jq -r '[.latest_build.resources[]? | select(.type=="google_compute_instance") | .metadata[]? | select(.key=="type") | .value] | first // "n2-standard-32"' <<<"$WS_JSON")
g compute machine-types describe "$MACHINE_TYPE" --zone="$TARGET_ZONE" >/dev/null \
  || die "$MACHINE_TYPE is not offered in $TARGET_ZONE"
N2_LIMIT=$(g compute regions describe "$TARGET_REGION" --format=json \
  | jq -r '[.quotas[] | select(.metric=="N2_CPUS") | .limit] | first // 0')
awk -v l="$N2_LIMIT" -v m="$MIN_N2_CPUS" 'BEGIN{exit !(l>=m)}' \
  || die "N2_CPUS quota in $TARGET_REGION is $N2_LIMIT (< $MIN_N2_CPUS); request an increase first"

GIT_REV=$(git -C "$REPO_ROOT" rev-parse --short HEAD)
[[ -z $(git -C "$REPO_ROOT" status --porcelain -- templates) ]] \
  || die "templates/ has uncommitted changes; commit them so the pushed version matches a revision"
VERSION_NAME="move-${TARGET_REGION}-${GIT_REV}"

cat <<EOF
  workspace: $WORKSPACE ($WS_ID, $WS_STATUS, $MACHINE_TYPE)
  disk:      $DISK in $SOURCE_ZONE -> $TARGET_ZONE (N2_CPUS quota $N2_LIMIT)
  snapshot:  $SNAPSHOT
  template:  $TEMPLATE version $VERSION_NAME, zone=$TARGET_ZONE
Running processes on the workspace stop now.
EOF
if [[ ${ASSUME_YES:-} != 1 ]]; then
  read -r -p "Proceed? [y/N] " ok
  [[ $ok == y || $ok == Y ]] || die "aborted"
fi

# --- Stop and snapshot ------------------------------------------------------------
if [[ $WS_STATUS != stopped ]]; then
  log "Stopping $WORKSPACE"
  coder stop "$WORKSPACE" --yes
fi
log "Snapshotting $DISK as $SNAPSHOT (512 GiB; this takes a while)"
g compute snapshots describe "$SNAPSHOT" >/dev/null 2>&1 \
  || g compute snapshots create "$SNAPSHOT" --source-disk="$DISK" \
       --source-disk-zone="$SOURCE_ZONE" --labels=purpose=coder-sandbox
[[ $(g compute snapshots describe "$SNAPSHOT" --format='value(status)') == READY ]] \
  || die "snapshot $SNAPSHOT is not READY"

# --- Push and rebuild -------------------------------------------------------------
log "Pushing $TEMPLATE with zone=$TARGET_ZONE"
coder templates push "$TEMPLATE" --directory "$REPO_ROOT/templates/$TEMPLATE" \
  --variable project_id="$PROJECT" --variable zone="$TARGET_ZONE" \
  --name "$VERSION_NAME" --yes

log "Rebuilding $WORKSPACE in $TARGET_ZONE from $SNAPSHOT"
coder update "$WORKSPACE" --ephemeral-parameter restore_snapshot="$SNAPSHOT"

# --- Checks -----------------------------------------------------------------------
log "Checking $WORKSPACE"
NEW_ZONE=$(g compute disks list --filter="name=$DISK" --format='value(zone.basename())')
[[ $NEW_ZONE == "$TARGET_ZONE" ]] || die "disk is in '$NEW_ZONE', expected $TARGET_ZONE"
coder ssh "$WORKSPACE" -- bash -l <<'CHECKS'
echo "hostname: $(hostname)"
echo "timezone: $(timedatectl show -p Timezone --value)"
echo "tailscale: $(tailscale ip -4 2>/dev/null || echo not-connected)"
if ss -ltn | grep -q ":6768 "; then echo "orca: listening on 6768"; else echo "orca: NOT listening"; fi
if [ -n "${OP_SERVICE_ACCOUNT_TOKEN:-}" ]; then echo "1password: token set"; else echo "1password: token MISSING"; fi
ls ~/handoff 2>/dev/null | sed "s/^/handoff: /"
~/.local/bin/redroid-fleet status 2>&1 | tail -n 5
CHECKS

cat <<EOF

==> Done
$WORKSPACE now runs in $TARGET_ZONE. Its old disk in $SOURCE_ZONE was deleted by
Terraform after the new one was built. Keep the snapshot for about a week, then:
  gcloud compute snapshots delete $SNAPSHOT --project=$PROJECT
EOF
