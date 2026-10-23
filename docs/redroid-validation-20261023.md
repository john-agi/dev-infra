# Redroid validation — October 23, 2026

Implemented on the existing `john-agi/dev` Coder workspace / GCP
`coder-john-agi-dev`, `us-west1-a`, project `flight-agi-443602`. The host remained
running throughout; unrelated coding/build workloads and the four Mac Android
emulators were preserved. The Mac checkout was fast-forwarded to the existing
remote changes before editing, including the newer keepalive behavior and
`mobile-partner` template entry. The canonical Git remote is
`john-agi/dev-infra` (the requested `agi-inc/dev-infra` URL does not resolve).

**Highest tested concurrency: 20 devices under concurrent synthetic UI load.**
**Practical synthetic ceiling with coding headroom: 16 or fewer.** The 20-device
stress stage passed functionally but total host CPU peaked at 99%; it is not a
headroom-qualified recommendation for routine work.
These are short infrastructure tests, not a production benchmark-capacity
claim. GoMail and Iris were separately checked for installation, launch and
rendering on one device. Full target tasks, authentication, ARM-only APKs,
Google services and long-duration stability remain unvalidated.

After validation, all added apps and fleet test data were removed at the
user's request. The results below are historical; the final live fleet uses
only the stock system image and apps, as detailed under "Evidence and operation".

## Image and device properties

- Official `redroid/redroid:16.0.0_64only-latest`, registry updated June 29, 2025.
- Pinned linux/amd64 digest:
  `sha256:18eaf7058f1fbe17378106daa9c02936a7d293e71325db432462086854d9e9f0`.
- Multiarch index:
  `sha256:7b1e389bd15f37af3bcd06138f5b2ffa7cfba4332bd5ef54c53e99c2f160a15b`.
- Running properties: Android **16**, API **36**, patch **2025-06-05**,
  ABI list **x86_64,arm64-v8a**, native bridge **libnb.so**, pages **4096 bytes**.
- Display: 720×1280, 320 dpi, 15 FPS, guest/software rendering.
- No Play Store / Google Play Services. GoMail's `com.google.android.gm` package
  is a benchmark clone, not an installation of Google's Gmail/Play services.
- Official Android 17 tags were absent. The registry's substring search for
  `17` only matched the old `13.0.0_r220817` tag. Android 17's open source-build
  contribution and reported ARM issues are linked in the [runbook](redroid.md).

## Host and boot findings

Host: n2-standard-32, 32 vCPUs, approximately 125 GiB usable RAM, kernel
`7.0.0-1014-gcp`, Docker **29.7.1**, Compose **5.3.1**, ADB **37.0.1-15733141**.
Before installation, approximately 115 GiB RAM and 68 GiB disk were available;
no containers were running and the fleet ports were free. Existing agent,
Gradle/Java and other workspace processes remained active during testing.

The initial image boot failed because its stock graphics allocator requires
ashmem even with memfd enabled. SurfaceFlinger repeatedly reported
`output buffer not gpu writeable`. Installed **only ashmem** from the pinned
unmerged upstream module PR plus two small Linux 7 API adaptations. Built,
DKMS-installed and loaded successfully without rebooting. The in-tree Binder
module and stock Android image remain in use. This out-of-tree module is a
maintenance dependency; revalidate after kernel updates. See [source revisions,
checksums, patch and prerequisites](redroid.md#image-and-kernel-requirements).
No graphics binaries were modified. Android netd's legacy filter modules were
also loaded. No organization policy or nested-virtualization changes were made.

Two devices were explicitly checked for distinct Binder character device
minors (`238:1/2/3` vs `238:5/6/7`). Docker and host checks verified localhost
port bindings, unique `/data` volumes, per-device 2 CPU / 4 GiB / 2048-task
limits, 3×10 MiB log rotation and the aggregate 20 CPU / 64 GiB slice. CPU and
memory cgroup files confirmed that the limits are active.

## Functional checks

| Check | Result |
| --- | --- |
| Android boot + ADB + package-manager response | Passed at every stage, all 20 devices |
| APK install and cold launch | Passed with the built native smoke APK |
| Taps and typed text | Passed via UIAutomator-located controls and `input` |
| App data persistence | Marker `fleet01-1792783208` survived forced container recreation on the same volume |
| Networking | Native app UID resolved `example.com` and completed HTTPS/TLS with HTTP 200 |
| Screenshots | Valid 720×1280 PNGs on every device; initial smoke and both target-app images visually inspected |
| Mac access | OpenSSH tunnel + separate ADB server 5039 + scrcpy 3.3.3; H.264 recording verified with ffprobe (720×1280, 62 frames in 4.29 s) |
| Local ADB isolation | VM server 5038; explicit serials; original Tailscale ADB env and shell files unchanged |
| Stop / restart / logs / reset | Passed; 02–19 stopped with volumes retained, restart of 01 retained its marker and both target APKs, explicit reset removed only disposable device-20 data |
| Child exit and lease cleanup | Exit 7 propagated; no run leases remained after completion |
| Bounded keepalive | Active lease recognized; one-minute timeout killed its child and returned 124 |
| Lease validation | Tests reject expired heartbeats, expired leases, PID reuse, other boots and >12-hour leases |
| Template | Terraform fmt/validate passed; exact rendered startup script executed successfully and idempotently on the live VM |
| Fleet configuration | Compose validation checked 20 distinct services/volumes/localhost ports and digest-only pulls |
| Safety regressions | Seven tests passed on Linux: routing, ID bounds, reset scope/confirmation, persistent recreation, management locking and lease validation |

The first UI test encountered the Material button's uppercase label; the test
was corrected to locate the Button class. The unsuccessful attempt and initial
boot logs are not counted as passing capacity results. The explicit image-pull
command was also corrected to override Compose's default never-pull policy;
ordinary starts/recreates still never update images.

## Measured synthetic capacity

Each device installs the probe, types and saves a marker, checks HTTPS, then
performs 30 consecutive **cold launch → tap → PNG screenshot → ADB boot check**
cycles concurrently with other devices (10 cycles at the initial one-device
stage). Samples every two seconds record host CPU, available RAM, disk space,
pressure and I/O counters, parent/per-container CPU throttling and memory events.
The stage includes setup/UI checks as well as cycles; task latency measures
only the repeated cycle. Host CPU includes unrelated work. Fleet RAM is cgroup
`memory.current`, including charged cache, rather than Docker's cache-adjusted
working-set display. p95 uses the observed sorted task durations.

| Devices | UI cycles | Stage seconds | Median / p95 (s) | Fleet avg cores | Host avg / peak CPU | Fleet peak RAM | Min host available RAM |
| ---: | ---: | ---: | --- | ---: | --- | --- | --- |
| 1 | 10 | 21.9 | 1.238 / 1.319 | 1.56 | 6.1% / 9.8% | 1.22 GiB | 114.46 GiB |
| 4 | 120 | 53.0 | 1.415 / 1.528 | 7.36 | 25.3% / 34.4% | 5.15 GiB | 110.97 GiB |
| 8 | 240 | 57.7 | 1.496 / 1.658 | 14.61 | 48.0% / 57.0% | 10.06 GiB | 106.74 GiB |
| 12 | 360 | 71.6 | 1.975 / 2.103 | 19.11 | 62.5% / 70.4% | 15.29 GiB | 102.47 GiB |
| 16 | 480 | 91.3 | 2.578 / 2.847 | 19.93 | 65.0% / 70.5% | 20.49 GiB | 98.24 GiB |
| 20 | 600 | 110.1 | 3.107 / 3.799 | 20.15 | 81.4% / 99.0% | 25.41 GiB | 93.0 GiB |

Across all six passing stages, **1,810 cycles** completed. No container OOM,
restart or recorded Android crash occurred. Android event buffers were checked
for ANRs/crashes; the final 20-device run includes those assertions per device.
No memory-high, memory-max or OOM event occurred in the fleet slice.

CPU limits intentionally throttle the workload. Maximum per-device throttled
period fractions were 66%, 85%, 87%, 27%, and 9% at 1/4/8/12/16 devices. The
aggregate cap became active at 12 devices (600 throttled periods) and 16 devices
(821 periods), keeping host CPU headroom while increasing latency. These are
CPU quota counters, not thermal-throttling measurements.

At 20 devices the fleet averaged 20.15 cores over the sampled interval (quota
accounting can have short-period boundary effects), while **total host CPU
averaged 81.4% and peaked at 99%**. Fleet peak RAM was 25.41 GiB, minimum host
available RAM 93.0 GiB, and minimum free disk 63.4 GiB. The aggregate CPU quota
recorded 795 throttled periods; the maximum per-device fraction was 5.5% because
the parent cap dominates. Host average I/O wait was 0.14%. No memory-pressure
limit event was recorded. Host totals include work outside the fleet; this
result does not establish that the VM has coding/build headroom at 20.

Full aggregate figures, including the 20-device throttling, disk and I/O-wait
measurements, are checked in as [machine-readable results](redroid-validation-20261023.json).
No idle-device count is used as evidence of task capacity. Keep initial real
runner concurrency low and measure representative tasks before increasing it;
LLM calls, larger displays, translation, video, heavier APKs and long runs can
change the limit substantially.

## Target app smoke tests

| APK | Package / version | Cold launch | Observed screen |
| --- | --- | --- | --- |
| Benchmark GoMail | `com.google.android.gm`, 1.0.4 / code 7 | 1.031 s | Seeded inbox rendered; process alive, correct foreground activity, no crash |
| Local Iris prod debug | `com.agiinc.androidagent.testing`, 2.2.248 / code 1 | 1.830 s | Onboarding/sign-in rendered; process alive, correct foreground activity, no crash |

GoMail came from the benchmark repo's documented GCS APK location; SHA-256
`dff6c813d8c8ecac2034ad41ccc96029c841670e168e6ea7a1bf3c90ee06ce37`.
Iris came from `~/dev/mobile/app/build/outputs/apk/prod/debug/app-prod-debug.apk`;
SHA-256 `af0ca7014f9b9019c129f10efaf71ea46ca5fdf78288b58022fd0fe7a53123f7`.
Both APKs contain x86_64 libraries, so their success does not validate ARM
translation. No credentials were entered, no messages were sent and no
benchmark assignment worker was started. Iris Google authentication and actual
automation tasks are not established by seeing onboarding.

## Evidence and operation

Raw stage metrics, per-device timings, screenshots, UI XML, crash/event buffers,
APK checks and lifecycle results are retained on the VM under
`~/.local/state/redroid-fleet/validation-20261023/`. The tiny APK's source and
repeatable validation/summarization scripts are checked in under
[`tests/redroid`](../tests/redroid). The test APK, signing key, downloaded APKs,
private app binaries and bulky raw traces are not committed.

Working commands, all serials, reset semantics, upgrade procedure, SSH/scrcpy
instructions and template lifecycle are in the [fleet runbook](redroid.md).
The live installation does not require `coder update`; applying that workspace
build remains deferred to a planned restart because it would interrupt work.

Final live state after the requested cleanup: **redroid-01 healthy at
127.0.0.1:15555**, recreated with a fresh `/data` volume. `pm list packages -3`
returns no packages: GoMail, Iris and the smoke-test app are absent. All earlier
fleet test volumes were removed; devices 02–20 have no containers or data
volumes and will start clean when requested. Their stable port/volume
configuration remains available. The fleet's downloaded APK and smoke-build
caches were removed; the original mobile repository build output was preserved.
Historical validation evidence remains available. No active fleet lease remains,
so idle shutdown still applies. The published template already installs no apps
and needs no change for this system-only baseline.

Published and activated Coder template **`redroid-fleet-20261023`** on
`coder.theagi.company` at 19:38 UTC. The server's Terraform import/dry-run
passed. Live fleet files and the keepalive were installed and tested separately;
no workspace update, VM restart or control-plane restart was performed. The
running workspace remains on its earlier build until a planned template update.
