#!/usr/bin/env bash
# Build a tiny test APK with existing SDK tools, no Gradle/dependency downloads.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
sdk=${ANDROID_HOME:-$HOME/android-sdk}
bt="$sdk/build-tools/36.0.0"
jar="$sdk/platforms/android-36/android.jar"
out=${1:?usage: build.sh OUTPUT_DIRECTORY}
mkdir -p "$out/classes" "$out/dex"
out=$(cd "$out" && pwd)
"$bt/aapt2" link -o "$out/unsigned.apk" -I "$jar" --manifest "$src/AndroidManifest.xml"
javac -source 8 -target 8 -classpath "$jar" -d "$out/classes" "$src/MainActivity.java"
"$bt/d8" --lib "$jar" --min-api 28 --output "$out/dex" "$out/classes/company/theagi/fleetsmoke/"*.class
(cd "$out/dex" && zip -q "$out/unsigned.apk" classes.dex)
"$bt/zipalign" -f 4 "$out/unsigned.apk" "$out/aligned.apk"
if [[ ! -f $out/test-key.jks ]]; then
  keytool -genkeypair -keystore "$out/test-key.jks" -storepass android -keypass android \
    -alias test -dname 'CN=Fleet smoke test only' -keyalg RSA -validity 3650 -noprompt
fi
"$bt/apksigner" sign --ks "$out/test-key.jks" --ks-pass pass:android \
  --out "$out/fleet-smoke.apk" "$out/aligned.apk"
"$bt/apksigner" verify "$out/fleet-smoke.apk"
sha256sum "$out/fleet-smoke.apk"
