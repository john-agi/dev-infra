#!/bin/bash
# Move the coder-server control plane to another GCE zone.
# Run from the Mac. Procedure and follow-up: docs/coder-server.md#moving-to-another-zone.
#
# Copies the boot disk through a snapshot, recreates the VM with the same
# machine type, service account, scopes, tags, labels and metadata, reserves a
# static IP in the target region, repoints Caddy's bind address, and checks
# the new server before you change DNS. The old VM is left stopped (not
# deleted) as a fallback; cleanup commands are printed at the end.
set -euo pipefail

usage() {
  echo "Usage: $0 <target-zone>    e.g. $0 asia-northeast3-a" >&2
  exit 1
}
[[ $# -eq 1 ]] || usage

TARGET_ZONE=$1
TARGET_REGION=${TARGET_ZONE%-*}
PROJECT=${PROJECT:-flight-agi-443602}
VM=${VM:-coder-server}
ADDRESS_NAME=${ADDRESS_NAME:-coder-server-ip}
HOSTNAME_FQDN=${HOSTNAME_FQDN:-coder.theagi.company}
MIN_N2_CPUS=${MIN_N2_CPUS:-32}
STAMP=$(date +%Y%m%d)
SNAPSHOT="${VM}-premove-${STAMP}"

g() { gcloud --project="$PROJECT" --quiet "$@"; }
log() { printf '\n==> %s\n' "$*"; }
die() { echo "error: $*" >&2; exit 1; }

# --- Preflight -------------------------------------------------------------------
log "Preflight"
SOURCE_ZONE=$(g compute instances list --filter="name=$VM" --format='value(zone.basename())')
[[ -n $SOURCE_ZONE ]] || die "no instance named $VM"
[[ $(wc -l <<<"$SOURCE_ZONE") -eq 1 ]] || die "more than one $VM instance: $SOURCE_ZONE"
[[ $SOURCE_ZONE != "$TARGET_ZONE" ]] || die "$VM is already in $TARGET_ZONE"
SOURCE_REGION=${SOURCE_ZONE%-*}

DESC=$(g compute instances describe "$VM" --zone="$SOURCE_ZONE" --format=json)
MACHINE_TYPE=$(jq -r '.machineType | split("/") | last' <<<"$DESC")
SA_EMAIL=$(jq -r '.serviceAccounts[0].email' <<<"$DESC")
SCOPES=$(jq -r '.serviceAccounts[0].scopes | join(",")' <<<"$DESC")
TAGS=$(jq -r '(.tags.items // []) | join(",")' <<<"$DESC")
LABELS=$(jq -r '(.labels // {}) | to_entries | map("\(.key)=\(.value)") | join(",")' <<<"$DESC")
OLD_INTERNAL_IP=$(jq -r '.networkInterfaces[0].networkIP' <<<"$DESC")
OLD_EXTERNAL_IP=$(jq -r '.networkInterfaces[0].accessConfigs[0].natIP // empty' <<<"$DESC")
BOOT_DISK=$(jq -r '.disks[] | select(.boot) | .source | split("/") | last' <<<"$DESC")
DISK_DESC=$(g compute disks describe "$BOOT_DISK" --zone="$SOURCE_ZONE" --format=json)
DISK_TYPE=$(jq -r '.type | split("/") | last' <<<"$DISK_DESC")
DISK_SIZE=$(jq -r '.sizeGb' <<<"$DISK_DESC")
[[ $(jq '[.disks[] | select(.boot | not)] | length' <<<"$DESC") -eq 0 ]] \
  || die "$VM has non-boot disks; this script only copies the boot disk"

g compute machine-types describe "$MACHINE_TYPE" --zone="$TARGET_ZONE" >/dev/null \
  || die "$MACHINE_TYPE is not offered in $TARGET_ZONE"
g compute machine-types describe n2-standard-32 --zone="$TARGET_ZONE" >/dev/null \
  || die "n2-standard-32 (workspace) is not offered in $TARGET_ZONE"
N2_LIMIT=$(g compute regions describe "$TARGET_REGION" --format=json \
  | jq -r '[.quotas[] | select(.metric=="N2_CPUS") | .limit] | first // 0')
awk -v l="$N2_LIMIT" -v m="$MIN_N2_CPUS" 'BEGIN{exit !(l>=m)}' \
  || die "N2_CPUS quota in $TARGET_REGION is $N2_LIMIT (< $MIN_N2_CPUS); request an increase first"
if g compute instances describe "$VM" --zone="$TARGET_ZONE" >/dev/null 2>&1; then
  die "an instance named $VM already exists in $TARGET_ZONE"
fi

cat <<EOF
  source:   $VM in $SOURCE_ZONE ($MACHINE_TYPE, $DISK_TYPE ${DISK_SIZE} GiB, ${OLD_INTERNAL_IP} / ${OLD_EXTERNAL_IP})
  target:   $TARGET_ZONE (N2_CPUS quota $N2_LIMIT)
  identity: $SA_EMAIL [$SCOPES]
  tags:     $TAGS
  labels:   $LABELS
  snapshot: $SNAPSHOT
Coder is unavailable from the next step until DNS points at the new IP.
EOF
if [[ ${ASSUME_YES:-} != 1 ]]; then
  read -r -p "Proceed? [y/N] " ok
  [[ $ok == y || $ok == Y ]] || die "aborted"
fi

# --- Back up and stop --------------------------------------------------------------
log "Backing up Coder state on $VM and stopping it"
g compute ssh "$VM" --zone="$SOURCE_ZONE" --tunnel-through-iap --command "set -e
  sudo systemctl stop coder
  sudo mkdir -p /var/backups/coder
  sudo tar -czf /var/backups/coder/premove-$STAMP.tgz \
    /home/coder/.config/coderv2 /etc/coder.d /etc/caddy
  sudo chmod 600 /var/backups/coder/premove-$STAMP.tgz"
g compute instances stop "$VM" --zone="$SOURCE_ZONE"

# --- Copy the disk ----------------------------------------------------------------
log "Snapshotting $BOOT_DISK as $SNAPSHOT"
g compute snapshots describe "$SNAPSHOT" >/dev/null 2>&1 \
  || g compute snapshots create "$SNAPSHOT" --source-disk="$BOOT_DISK" \
       --source-disk-zone="$SOURCE_ZONE" --labels="$LABELS"

log "Creating $BOOT_DISK in $TARGET_ZONE"
g compute disks create "$BOOT_DISK" --zone="$TARGET_ZONE" --source-snapshot="$SNAPSHOT" \
  --type="$DISK_TYPE" --size="${DISK_SIZE}GB" --labels="$LABELS"

# --- Static IP and VM -------------------------------------------------------------
log "Reserving static IP $ADDRESS_NAME in $TARGET_REGION"
g compute addresses describe "$ADDRESS_NAME" --region="$TARGET_REGION" >/dev/null 2>&1 \
  || g compute addresses create "$ADDRESS_NAME" --region="$TARGET_REGION"
NEW_EXTERNAL_IP=$(g compute addresses describe "$ADDRESS_NAME" --region="$TARGET_REGION" --format='value(address)')

log "Creating $VM in $TARGET_ZONE"
METADATA_FILE=$(mktemp)
trap 'rm -f "$METADATA_FILE" "$METADATA_FILE".*' EXIT
create_args=(
  --zone="$TARGET_ZONE" --machine-type="$MACHINE_TYPE"
  --disk="name=$BOOT_DISK,boot=yes,auto-delete=no"
  --service-account="$SA_EMAIL" --scopes="$SCOPES"
  --address="$NEW_EXTERNAL_IP"
)
[[ -n $TAGS ]] && create_args+=(--tags="$TAGS")
[[ -n $LABELS ]] && create_args+=(--labels="$LABELS")
# Instance metadata (OS Login flags, SSH keys, ...) carries over key by key.
while IFS= read -r key; do
  jq -r --arg k "$key" '.metadata.items[] | select(.key==$k) | .value' <<<"$DESC" \
    >"$METADATA_FILE.$key"
  create_args+=(--metadata-from-file="$key=$METADATA_FILE.$key")
done < <(jq -r '(.metadata.items // [])[].key' <<<"$DESC")
g compute instances create "$VM" "${create_args[@]}"
NEW_INTERNAL_IP=$(g compute instances describe "$VM" --zone="$TARGET_ZONE" \
  --format='value(networkInterfaces[0].networkIP)')

# --- Caddy bind -------------------------------------------------------------------
log "Repointing Caddy's bind from $OLD_INTERNAL_IP to $NEW_INTERNAL_IP"
for _ in $(seq 1 30); do
  g compute ssh "$VM" --zone="$TARGET_ZONE" --tunnel-through-iap --command true >/dev/null 2>&1 && break
  sleep 10
done
g compute ssh "$VM" --zone="$TARGET_ZONE" --tunnel-through-iap --command "set -e
  sudo sed -i.premove-$STAMP 's/\bbind $OLD_INTERNAL_IP\b/bind $NEW_INTERNAL_IP/' /etc/caddy/Caddyfile
  grep -q 'bind $NEW_INTERNAL_IP' /etc/caddy/Caddyfile
  sudo systemctl restart caddy
  sudo systemctl restart coder
  for _ in \$(seq 1 30); do curl -fsS http://127.0.0.1:3000/healthz >/dev/null && break; sleep 5; done
  systemctl is-active caddy coder"

# --- Check before DNS -------------------------------------------------------------
log "Checking the new server at $NEW_EXTERNAL_IP before DNS changes"
for _ in $(seq 1 30); do
  curl -fsS --resolve "$HOSTNAME_FQDN:443:$NEW_EXTERNAL_IP" "https://$HOSTNAME_FQDN/healthz" >/dev/null && break
  sleep 5
done
curl -fsS --resolve "$HOSTNAME_FQDN:443:$NEW_EXTERNAL_IP" "https://$HOSTNAME_FQDN/api/v2/buildinfo" | jq -r .version

cat <<EOF

==> Change DNS now
In Cloudflare (zone ${HOSTNAME_FQDN#*.}), set:  A ${HOSTNAME_FQDN%%.*} -> $NEW_EXTERNAL_IP   (DNS only, grey cloud)
EOF
echo "Waiting for $HOSTNAME_FQDN to resolve to $NEW_EXTERNAL_IP (checked every 10 s)..."
until [[ $(dig +short "$HOSTNAME_FQDN" @1.1.1.1 | tail -1) == "$NEW_EXTERNAL_IP" ]]; do sleep 10; done
curl -fsS "https://$HOSTNAME_FQDN/healthz" >/dev/null
coder list >/dev/null
echo "DNS resolves to $NEW_EXTERNAL_IP and Coder answers."

cat <<EOF

==> Done
New: $VM in $TARGET_ZONE, internal $NEW_INTERNAL_IP, external $NEW_EXTERNAL_IP
Update docs/coder-server.md (zone, IPs, Caddy bind, admin command).

The old VM is stopped in $SOURCE_ZONE. Once the move is confirmed, delete it:
  gcloud compute instances delete $VM --zone=$SOURCE_ZONE --project=$PROJECT
  gcloud compute disks delete $BOOT_DISK --zone=$SOURCE_ZONE --project=$PROJECT
  gcloud compute addresses delete $ADDRESS_NAME --region=$SOURCE_REGION --project=$PROJECT
After about a week of normal running:
  gcloud compute snapshots delete $SNAPSHOT --project=$PROJECT
EOF
