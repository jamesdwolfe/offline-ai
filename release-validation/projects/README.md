# Project Workflow Validation

Release: **1.6.0**. All 196 source tests, 30 frontend tests, 62 browser scenarios,
and 28 Mac package/installer checks passed after correcting response/lock timing
failures found in packaged testing. Windows passed three static checks;
native Windows execution remains unverified.

Final deliverables:

- [Mac installer](../../dist/1.6.0/macos/Offline-AI-1.6.0-arm64-macOS-26.0.dmg),
  for Apple Silicon and macOS 26+.
- [Mac application](../../dist/1.6.0/macos/Offline%20AI.app).
- [Windows portable ZIP](../../dist/1.6.0/windows/Offline-AI-1.6.0-windows-x64.zip),
  targeting Windows 10/11 x64.

## Scope

Original implementations add:

- Per-chat project folders, file browsing/import/creation, and saved instructions.
- Bounded `@file` references with line ranges and immutable message snapshots.
- Actual configured check commands, input hashes, explicit failed/stale/unresolved
  states, and up to three check-suite attempts within the agent turn budget.
- Persistent, serial Chat/Agent follow-ups with pause/edit/remove, request-ID
  deduplication, and restart recovery without automatic replay.
- Checkpoints before side effects and after tools/stages, file-change comparison,
  and explicit continuation. Uncertain command/check checkpoints disable commands
  for that continuation; current files must be inspected before editing.
- Chat title/message search with snippets and navigation.
- Local PDFium text extraction and page rendering, with scanned pages interpreted
  by the existing local vision model.

No proprietary archive implementation, prompts, or assets were copied. Only
high-level documentation was consulted. The supplied archive's authenticity is
not independently verified, and its license says it is not for redistribution.
PDFium/pypdfium2 licenses are included in both package recipes.

## Evidence

Commands run from `/Users/bytedance/PythonProjects/offline-ai`.
All tests use temporary storage. Logs and intermediate captures are in
`/Users/bytedance/Library/Caches/Offline AI Validation/`.
The pre-edit snapshot is `/tmp/offline-ai-projects-backup.FyzfSa/source.tgz`.

| Check | State | Evidence |
| --- | --- | --- |
| Existing regression baseline | Passed, opt-in live cases skipped | `projects-baseline.log` |
| Full suite before reference-edit correction | 191 passed, none skipped; exit 0 | `projects-release-tests.log` |
| Full suite before response-order correction, including 11 live-model tests | 193 passed, none skipped; exit 0 | `projects-finalization-full.log` |
| Deterministic response-order regressions before correction | Failed as expected; exit 1 | `projects-response-race-before.log` |
| HTTP and queue regressions after correction | 15 passed; exit 0 | `projects-response-race-after.log` |
| Final full source suite, including 11 live-model tests | 196 passed, none skipped; exit 0 | `projects-response-full.log` |
| Frontend regression suite | 30 passed; exit 0 | `projects-response-frontend.log` |
| Existing chat browser scenarios | 24 passed, no page errors | [Chat browser report](browser-chat.json) |
| Settings/sidebar browser scenarios | 24 passed, no console errors | [Settings browser report](browser-settings.json) |
| Project/queue/PDF browser scenarios | 14 passed, no page errors | [Project browser report](browser-projects.json) |
| Mac app, installer, and real inference | 28 checks passed; runtime and installer commands exit 0; 65 native images audited | [Mac report](../../dist/1.6.0/macos/package-verification.json) |
| Windows package static validation | Three checks passed; exit 0; native execution unavailable | `dist/1.6.0/windows/package-verification.json` |
| Package source manifests | Both match final source: 28 Mac and 22 Windows files; exit 0 | [Package source verification](package-sources.json) |
| Windows archive checksum | Passed; exit 0 | `dist/1.6.0/windows/SHA256SUMS.txt` |
| Mac installer checksum | Passed; exit 0 | `dist/1.6.0/macos/SHA256SUMS.txt` |

The real model already read `PDF-384` from a text PDF and `SCAN742` from an
image-only scanned PDF. The scan fixture contains raster pixels, not embedded
text. Real Python execution and the configured marker check also passed.
Browser model replies are fixtures; check commands and PDF rendering in the
project browser suite are real local operations.

## Corrections Found

- Older workspace fixtures needed explicit project selection after per-chat
  folder persistence was introduced; their original behavioral assertions remain.
- PDF page/text/bitmap objects require explicit closing; the document context
  manager alone does not supply context-manager support to these child objects.
- Jobs used to leave the thread registry before completion callbacks finished.
  Shutdown now waits for callbacks, and new submissions are rejected while closing.
- Fast queued replies can finish between polls. The UI now hydrates missing
  completed replies even when no active job was observed.
- Reference punctuation such as `@reference.txt?` must not become part of the path.
- Project Save clears stale feedback. Browser assertions now wait for asynchronous
  dialogs to open before reading their loaded fields.
- Edited messages resolve their new file references against the source project
  before creating a branch, rather than retaining a mismatched older snapshot.
  The original conversation is unchanged and a missing new reference cannot
  leave a partial branch. Pre-fix package candidates are preserved at
  `dist/archive/1.6.0-pre-reference-fix/`; final packages are rebuilt from source.
- A terminal job could be observed before its finalizer released the execution
  lock. Public job and queue responses now expose a running/Finishing state
  until that callback is finished. Its slow-finalizer regression passes.
- Synchronous project mutations sent HTTP success before their `finally` block
  released the execution lock and pumped the queue. A forced immediate
  save-to-check request reproduced HTTP 409. Responses now follow cleanup;
  file creation, branching, model selection, and deletion follow the same order.
  Chat SSE emits its final event after cleanup too. All three new regressions
  pass without retries or weakened assertions. Earlier failing packages remain in
  `dist/archive/1.6.0-pre-finalization-fix/` and
  `dist/archive/1.6.0-pre-response-fix/`.
- One settings browser invocation lacked the configured Playwright module path
  and failed before running a scenario. Rerunning with the existing installed
  module passed all 24 settings scenarios; no dependency install was needed.

The final relocated Mac app read `PROJECT-628` from a saved file reference,
completed a queued follow-up, ran a real marker check and saved its checkpoint,
and read both `PDF-384` and the raster-only `SCAN742` PDF through its bundled
worker and model. A real Python subprocess printed `Hello, World!`, exited 0,
and created the expected marker file. Its PID/output and saved command record
are included in the package report. The native window opened and shutdown
removed its backend. No Homebrew/developer runtime libraries were loaded.
Tested source/evaluator hashes are in [source-sha256.txt](source-sha256.txt).

Final builds use `bash build_macos.sh --no-dmg` and
`PYTHONDONTWRITEBYTECODE=1 python3 native/package_windows.py` (both exit 0).
Logs are `projects-response-macos-build.log` in the validation cache and
`projects-response-build.log` in
`/Users/bytedance/Library/Caches/Offline AI Windows Build/`.
The Mac app passed `native/verify_package.py` before installer creation
(`projects-response-macos-verification.log`). The temporary
`finish-project-installer.py` in the validation cache then staged that same
signed app, called `create_disk_image` and `verify_disk_image`, and updated the
package report (`projects-response-installer.log`, exit 0). The mounted signature,
build manifest, Applications link, Read Me, and compressed integrity all passed.
Both platform `SHA256SUMS.txt` files passed `shasum -a 256 -c`.
Installer test volumes were detached; unrelated user-mounted images were untouched.
The Windows package passes
`python3 native/verify_windows.py "dist/1.6.0/windows/Offline AI" --static-only --report dist/1.6.0/windows/package-verification.json`.
This verifies bundled file hashes, absence of private chat databases, and the
native x64 executable, not execution on Windows.

Screenshots: [Desktop project panel](project-desktop.png),
[320px project panel](project-320.png).

## Limits

Commands remain disabled by default and are not sandboxed when enabled.
External check executables must be installed; the Mac frozen backend is not a
general-purpose Python CLI. Node/Python detection supplies suggestions only.
Known zero-test runner reports do not establish a passing test suite.

References: eight per message, 400 lines and 24,000 characters each.
PDFs: 8 MiB input, 20 selected pages, eight scan images, 100,000 extracted
characters, 8 MiB rendered images, and a 45-second worker timeout. Large PDFs
must be split or submitted with explicit API page ranges. Scanned transcription
is model-dependent and should be checked against the original.

Check input inventory is bounded to 1,000 files/directories and 32 MiB, excluding
hidden paths and common dependency/build/cache directories. Incomplete or
changing input evidence remains unresolved. Checkpoints retain the newest 30
records per chat and do not restore files. Queued work pauses after Stop, failure,
or restart; uncertain dispatches are never automatically resumed.

Normal user data and older builds are not used by tests or cleared. Native
Windows execution, physical microphone flows, and optional media inference are
not part of this run. Mac signing remains ad-hoc, without notarization.

## Reproduce

Use a Python environment with `requirements.txt` installed:

```bash
PYTHONDONTWRITEBYTECODE=1 RUN_LIVE_MODEL_TESTS=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
OFFLINE_AI_TEST_PYTHON="/absolute/path/to/python" \
  OFFLINE_AI_PROJECT_EVIDENCE="/tmp/offline-ai-project-browser" node tests/project_scenarios.cjs
OFFLINE_AI_CHAT_EVIDENCE="/tmp/offline-ai-chat-browser" node tests/chat_scenarios.cjs
OFFLINE_AI_PLAYWRIGHT="/absolute/path/to/node_modules/playwright" \
  OFFLINE_AI_SETTINGS_EVIDENCE="/tmp/offline-ai-settings-browser" node tests/settings_scenarios.cjs
```

To repeat full runtime and installer verification:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_package.py \
  "dist/1.6.0/macos/Offline AI.app" \
  --report dist/1.6.0/macos/package-verification.json \
  --dmg dist/1.6.0/macos/Offline-AI-1.6.0-arm64-macOS-26.0.dmg
```
