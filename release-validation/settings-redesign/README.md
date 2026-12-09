# Settings and Download Validation

Release: **1.4.0**.

Settings now have seven sections: Models, Chat, Agent, Media, Voice, Downloads,
and System. Advanced fields are collapsed. Static text inside the settings form
dropped from 489 words in 1.3.1 to 140 words, a 71% reduction. This measurement
strips HTML tags and counts whitespace-separated words; dynamic status text,
attributes, and confirmation dialogs are not included.

Downloads show the current file and its position, percentage, transferred and
total bytes, measured speed, and estimated time remaining. Verification and
installation are separate indeterminate states. Unknown totals never get an
invented percentage. Cancellation, failure, and interrupted jobs are explicit.
An active-download summary remains visible while using other settings sections.
Polling preserves keyboard focus and expanded details; setup completion preserves
unsaved settings edits.

## Results

| Check | Result | Evidence |
| --- | --- | --- |
| Full Python suite, including real-model tests | 128 passed, no skips; exit 0 | `settings-redesign-final.log` |
| Frontend regressions | 15 passed; exit 0 | `settings-redesign-frontend.log` |
| Real Chromium settings scenarios | 21 passed twice; no console errors | [Latest browser report](browser-settings.json) |
| JavaScript and build-script syntax | Passed; exit 0 | `node --check web/app.js`, `node --check web/features.js`, `bash -n build_macos.sh` |
| Mac and Windows builds | Both completed; exit 0 | Platform build manifests |
| Mac package and installer runtime verification | 20 checks passed; exit 0 | [Mac report](../../dist/1.4.0/macos/package-verification.json) |
| Windows portable package | Three static checks passed; native execution unverified | [Windows report](../../dist/1.4.0/windows/package-verification.json) |
| Final source provenance | All 24 Mac and 19 Windows source hashes match | Platform `build-manifest.json` files |
| Release archive SHA-256 | Both passed; exit 0 | Platform `SHA256SUMS.txt` files |

Browser scenarios cover seven tabs, saved and unsaved values, hidden-field
validation, keyboard navigation, automatic Downloads navigation, transfer
metrics, verification, multiple files, completion, cancellation, errors, stable
card focus/details, and 320px/430px layouts. They also retain the bottom-left
Settings button checks with expanded/collapsed sidebars and a 30-chat history.
See the PNG files beside this report for desktop and narrow screenshots.

Transfer states in the browser are **injected fixtures**, not real model
downloads. Backend tests separately use small deterministic streams, actual file
writes, and checksum verification to check resumed byte counts, speed excluding
previously transferred bytes, ETA, model/projector file positions, and summary
API fields. No multi-gigabyte network download was repeated for this UI change.

The full Python run also exercised real chat, multi-turn memory, text-file and
image understanding, cancellation/regeneration, context overflow, and agent
tools with the bundled model. All tests use isolated storage.

The Mac verifier relocated the app, audited 63 native images, verified signatures
and model hashes, ran real text/file/image inference and automatic agent writes
with read-back, and opened and closed the native window. Dynamic-library tracing
confirmed the bundled Metal plugin without Homebrew or developer runtime
libraries. The compressed installer passed integrity checks; its mounted app
matched the verified build and included installation instructions and the
Applications link. Temporary test processes and installer mounts were cleaned up.

Tested build-manifest SHA-256 values:

```text
macOS   a24ade3bfd218ab26fc2b8e7ba860665034326cea16bc4079c17f45ad3b85403
Windows 670f75f0e8c3644e174209a0a7118f546c3a1fa5389b0664fc510e19a4622f59
```

## Reproduce

Run from the project root:

```bash
RUN_LIVE_MODEL_TESTS=1 PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
node --check web/app.js
node --check web/features.js
bash -n build_macos.sh
OFFLINE_AI_PLAYWRIGHT="/Users/bytedance/Library/Caches/Offline AI Browser Tests/node_modules/playwright" \
  node tests/settings_scenarios.cjs
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_package.py \
  "dist/1.4.0/macos/Offline AI.app" \
  --report dist/1.4.0/macos/package-verification.json \
  --dmg dist/1.4.0/macos/Offline-AI-1.4.0-arm64-macOS-26.0.dmg
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_windows.py \
  "dist/1.4.0/windows/Offline AI" --static-only \
  --report dist/1.4.0/windows/package-verification.json
```

Run `shasum -a 256 -c SHA256SUMS.txt` inside each platform's release directory.
Test and Mac build/verification logs are in
`~/Library/Caches/Offline AI Validation/`. The Windows build log is
`~/Library/Caches/Offline AI Windows Build/settings-redesign-build.log`.

## Scope and Limits

Release artifacts and manifests are under `dist/1.4.0/macos/` and
`dist/1.4.0/windows/`. Earlier releases and normal app data remain untouched.
Windows was cross-built on Mac and statically checked, not runtime-certified.
Physical microphone permissions, live native dictation, and optional component
installation were not exercised. Real optional image/video/Whisper inference
passed in earlier validation, but was not rerun for this settings change.
Mac signing is ad-hoc, without notarization; Windows is unsigned.
