#!/usr/bin/env bash
# Idempotent, no package upgrades or VM restart. Run as root.
set -euo pipefail
script_dir=$(cd "$(dirname "$0")" && pwd)
[[ $(id -u) == 0 ]] || { echo 'Run with sudo' >&2; exit 1; }
[[ $(uname -m) == x86_64 && $(getconf PAGESIZE) == 4096 ]] || {
  echo 'This fleet requires Linux amd64 with 4 KiB host pages' >&2; exit 1;
}
# Stock Android 16 gralloc still calls ashmem despite use_memfd=1. Install
# only ashmem from reviewed PR #23, retaining the in-tree Binder driver.
# Source and local Linux 7 API adaptations are pinned and checksum verified.
rev=f55e1e7515a6dd5f8e0f9569ea79148c08f60816
version=1.f55e1e7.linux7
src="/usr/src/redroid-ashmem-$version"
if ! modinfo ashmem_linux >/dev/null 2>&1; then
  command -v dkms >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get \
    -o DPkg::Lock::Timeout=120 install --no-upgrade --no-install-recommends -y dkms
  [[ -d /lib/modules/$(uname -r)/build ]] || {
    echo "Install headers for $(uname -r) before fleet setup" >&2; exit 1;
  }
  if [[ ! -d $src ]]; then
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    curl -fsSL "https://codeload.github.com/remote-android/redroid-modules/tar.gz/$rev" -o "$work/source.tgz"
    echo "3bcc9c4084ddb8422e0865f648541f398569411c95f6de99b251f02e73b1776b  $work/source.tgz" | sha256sum -c -
    tar -xzf "$work/source.tgz" -C "$work"
    cd "$work/redroid-modules-$rev/ashmem"
    patch -p1 < "$script_dir/ashmem-linux7.patch"
    cat > dkms.conf <<DKMS
PACKAGE_NAME="redroid-ashmem"
PACKAGE_VERSION="$version"
BUILT_MODULE_NAME[0]="ashmem_linux"
DEST_MODULE_LOCATION[0]="/updates/dkms"
MAKE[0]="make KDIR=/lib/modules/\$kernelver/build"
AUTOINSTALL="yes"
DKMS
    cp -r . "$src"
  fi
  dkms install -m redroid-ashmem -v "$version" -k "$(uname -r)"
fi
modprobe ashmem_linux
[[ -c /dev/ashmem ]]
modinfo binder_linux >/dev/null
install -d /etc/modules-load.d /etc/modprobe.d
printf 'binder_linux\nashmem_linux\niptable_filter\nip6table_filter\n' > /etc/modules-load.d/redroid.conf
printf 'options binder_linux devices=binder,hwbinder,vndbinder\n' > /etc/modprobe.d/redroid.conf
modprobe binder_linux devices=binder,hwbinder,vndbinder
grep -qw binder /proc/filesystems
modprobe iptable_filter
modprobe ip6table_filter
# Modern Redroid creates its own binderfs and Binder devices inside each
# container. Never share Binder devices between Android instances.
cat > /etc/systemd/system/redroid-fleet.slice <<'UNIT'
[Unit]
Description=Redroid fleet budget (leave headroom for workspace builds)
[Slice]
CPUAccounting=yes
CPUQuota=2000%
MemoryAccounting=yes
MemoryHigh=56G
MemoryMax=64G
TasksMax=32768
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now redroid-fleet.slice
printf 'Binder ready; fleet budget 20 CPUs / 64 GiB, no automatic device starts\n'
