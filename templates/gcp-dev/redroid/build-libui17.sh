#!/usr/bin/env bash
# Rebuild only Android 17 libui from a retained, configured r1 or r2 AOSP tree.
# No repo sync, image replacement, container start, or workspace restart.
set -euo pipefail
script_dir=$(cd "$(dirname "$0")" && pwd)
aosp_root=${1:?Usage: build-libui17.sh /path/to/configured/redroid-17[-r2] [artifact-directory]}
native="$aosp_root/frameworks/native"
case $(git -C "$native" rev-parse HEAD) in
  571d7546f7c109cde9cdba9d5b01b013c75e9b14) default_dir=$HOME/.local/share/redroid17-libui ;;     # r1
  7152882b49ff7505f5a5c2c7b2240c5ac3ca7b59) default_dir=$HOME/.local/share/redroid17-libui-r2 ;;  # r2
  *) echo 'Unexpected frameworks/native revision; review compatibility before rebuilding' >&2; exit 1 ;;
esac
artifact_dir=${2:-$default_dir}
if git -C "$native" apply --check "$script_dir/libui-redroid-mapper.patch"; then
  git -C "$native" apply "$script_dir/libui-redroid-mapper.patch"
else
  git -C "$native" apply --reverse --check "$script_dir/libui-redroid-mapper.patch" || {
    echo 'The mapper source differs from the reviewed patch' >&2; exit 1;
  }
fi
cd "$aosp_root"
export OUT_DIR=out
prebuilts/build-tools/linux-x86/bin/ninja -f out/combined-redroid_x86_64.ninja \
  -j"${REDROID_BUILD_JOBS:-12}" \
  out/target/product/redroid_x86_64/system/lib/libui.so \
  out/target/product/redroid_x86_64/system/lib64/libui.so \
  out/target/product/redroid_x86_64/vendor/lib/libui.so \
  out/target/product/redroid_x86_64/vendor/lib64/libui.so
for location in system/lib system/lib64 vendor/lib vendor/lib64; do
  install -D -m 755 "out/target/product/redroid_x86_64/$location/libui.so" "$artifact_dir/$location/libui.so"
done
cd "$artifact_dir"
sha256sum system/lib/libui.so system/lib64/libui.so vendor/lib/libui.so vendor/lib64/libui.so > SHA256SUMS
cat SHA256SUMS
