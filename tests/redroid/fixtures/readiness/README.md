# Recorded Android response fixtures

These minimal, non-sensitive responses come from an Android 16/API 36 device
during the twelve-app graph campaign on 2026-10-26. The complete evidence remains
under the operator's local campaign directory; these files are portable inputs
for host regression tests, not a live reproduction of Android service loss.

| File | Bytes | SHA256 | Original response |
| --- | ---: | --- | --- |
| `display-error.stdout` | 35 | `8ab72ee94c1bf94625fa7988b9d1b7b894bbd1eb040bdcc798e9c8495f1939c5` | `adb exec-out screencap -p`, rc 0, empty stderr, 12:30:33 UTC |
| `window-missing.stderr` | 27 | `af09842ab60d0269813152efd2abfde9381b251c9bd59c02f32c0209c32f22a0` | `adb shell dumpsys window -a`, rc 0, empty stdout, 12:48:04 UTC |
| `empty-ui.stdout` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | `adb exec-out 'uiautomator dump /dev/stdout'`, rc 0, empty stderr, 12:30:33 UTC |

The readiness negative control supplies the recorded missing-service response
to the narrower `dumpsys window windows` probe. The empty UI response records a
separate capture limitation; fleet readiness does not run UIAutomator. Healthy
boot/package and PNG responses in tests are synthetic countercontrols. They do
not imply that all three failures occurred at the same instant or that the
Android failure's cause is known.
