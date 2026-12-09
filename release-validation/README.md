# Version 1.2 Release Validation

This report distinguishes real inference, deterministic fixtures, static package
checks, and unrun platform checks. It is not a guarantee of every possible
hardware, prompt, or failure scenario.

## Source Verification

| Check | Result | Evidence |
| --- | --- | --- |
| Python regression suite, including seven real-model scenarios | 111 passed, none skipped; 22.525 seconds | Command and log below |
| Frontend state and recovery tests | 7 passed | `tests/test_frontend.cjs` |
| JavaScript and shell syntax | Passed | `node --check` for both web scripts; `bash -n build_macos.sh` |
| Real Chromium desktop and narrow layout, approvals, decline, cancellation, reload, dictation, subsequent chat | Passed on three consecutive full reruns, including final release source; no console errors | `browser-scenarios.json`, `desktop.png` |
| Optional ComfyUI, SDXL, Wan, and Whisper setup | Passed in isolated storage | `optional-setup.json` |
| Real default SDXL image | 512x512, 20 steps, 9.74 seconds | `optional-standard.json` |
| Real default Wan video | 512x320, 33 frames, 16 fps, 20 steps, H.264, 109.02 seconds | `optional-standard.json` |
| Recorded-audio Whisper | Recognized "The local speech test is ready" | `optional-standard.json`, `optional-recovery.json` |
| Cancel an actual running ComfyUI image job, then generate image/video and transcribe audio | Passed; queue cleared and generation lock released | `optional-recovery.json` |

Default-generation timings are observations on this Apple Silicon Mac, not
performance guarantees. The optional setup and default-size results preceded the
final cancellation fix; recovery tests reran actual inference with that fix.
Browser dictation uses a prerecorded microphone fixture, not ambient recording.

The full Python command was:

```bash
RUN_LIVE_MODEL_TESTS=1 PYTHONDONTWRITEBYTECODE=1 \
  python3 -m unittest discover -s tests -v
```

Full logs are retained outside the project:

- `~/Library/Caches/Offline AI Validation/python-regression.log`
- `~/Library/Caches/Offline AI Validation/frontend-regression.log`
- `~/Library/Caches/Offline AI Validation/macos-build.log`
- `~/Library/Caches/Offline AI Windows Build/package-build.log`

## Issues Found

- Windows portability: file locking, process cleanup, executable paths, and
  subprocess logging now have platform-specific implementations.
- Recovery: corrupt model partials are quarantined for retry; active old jobs stay
  visible; a deleted job cannot leave the composer locked.
- Dictation: completion reenables controls; late native events cannot overwrite an
  edited draft; pending capture is single-flight and cleans up after page close.
- Model switching preserves the bundled projector association; explicit text-only
  settings remain respected.
- Media cancellation initially failed because ComfyUI's empty HTTP 200 control
  response was parsed as JSON. The adapter now accepts that specific response and
  sends a targeted prompt interrupt. Both regression and real-engine checks pass.
- One earlier Chromium microphone sample-collection wait timed out. Diagnostics
  were added; three complete reruns passed without a capture-code change. The cause
  was not reproduced, so this is recorded as an intermittent test observation.
- The first final Mac run received an empty native-window list from UI automation,
  after all backend inference checks passed. The verifier now allows up to ten
  seconds for that observable window. The complete rerun passed and observed
  "Offline AI" immediately. No native app change was made for this observation.

## Package Verification

| Platform | Result | Evidence |
| --- | --- | --- |
| Mac | 25 checks passed; 63 Mach-O images audited; relocated native window, real chat/file/vision/agent inference, image/video/Whisper through the frozen backend, model reload, cleanup, and mounted DMG verified | `../dist/macos/package-verification.json` |
| Windows | Static pass, runtime unverified; x64 PE/dependency audit, ZIP integrity, all bundled file hashes, and no private database | `../dist/windows/package-verification.json` |
| Both | Final source hashes match each manifest; all 13 shared source files agree between builds | `../dist/macos/build-manifest.json`, `../dist/windows/build-manifest.json` |

Both `shasum -a 256 -c SHA256SUMS.txt` checks passed from the corresponding
platform directories:

```text
a1e472d48669573753cbc10a62806b36602f492b55b1620c77e5a87856498fa8  Offline-AI-1.2.0-arm64-macOS-26.0.dmg
a550d0a71830234e02e0bdaa4297599fe27a3f56cb73ecc149015dd46a5e5bc2  Offline-AI-1.2.0-windows-x64.zip
```

Final Mac verification used:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_package.py \
  "dist/macos/Offline AI.app" \
  --report dist/macos/package-verification.json \
  --dmg dist/macos/Offline-AI-1.2.0-arm64-macOS-26.0.dmg \
  --optional-data-dir "/Users/bytedance/Library/Caches/Offline AI Validation"
```

Final Windows static verification used:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_windows.py \
  "dist/windows/Offline AI" --static-only \
  --report dist/windows/package-verification.json
```

## Limits

- No Windows host or VM is available. Windows PE/dependency/hash checks and
  cross-compilation are not native Windows GUI, GPU, microphone, or shutdown tests.
  The distribution includes `Verify Windows.cmd` for that next verification step.
- Physical microphone permission dialogs and live native Mac speech are untested.
- Exhaustive long/high-resolution media output and all third-party GGUFs or
  custom ComfyUI workflows are not validated.
- Optional engine installation was tested from source, not from a distributed
  package. Optional weights remain separate from the bundled chat model.
- Mac is Apple Silicon/macOS 26+, ad-hoc signed, not notarized. Windows is x64 and
  unsigned. No public publication, deployment, or app-store submission was done.

All tests use isolated databases. The normal chat database remains absent.
Final process and mount checks found no remaining test app/model processes or
mounted Offline AI disk images. Abandoned staging folders from the interrupted
builds were removed after successful replacements were built.
The reusable optional-engine validation cache is retained under
`~/Library/Caches/Offline AI Validation/`; it contains large downloaded weights,
test media, and test conversations, not the user's normal app history.

All current and historical builds are under `dist/`. Previous releases and the
obsolete source launcher are preserved in `dist/archive/`.
