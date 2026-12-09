# Project Panel Validation

Release: **1.7.1**. Source and browser checks passed. The Mac application and
installer passed 31 checks; Windows passed three static checks, with native
Windows execution still unverified.

[Mac installer](../../dist/1.7.1/macos/Offline-AI-1.7.1-arm64-macOS-26.0.dmg) |
[Mac app](../../dist/1.7.1/macos/Offline%20AI.app) |
[Windows ZIP](../../dist/1.7.1/windows/Offline-AI-1.7.1-windows-x64.zip)

## Changes

- Project opens only from the top-right file icon.
- One compact file browser replaces the repeated title, absolute path, layout
  explanation, and duplicate directory outline.
- Add files and Settings start collapsed. The full folder path remains in Settings.
- Chat retains project context, file tools, and saved records in the background,
  without automatic project labels, file-result cards, or file-tool panels.
- Agent stages, tasks, command output, checks, and expandable activity remain.
- Show in Finder / Open in Explorer opens the browsed project directory.
  The authenticated API resolves relative paths inside the saved project,
  rejects files, traversal, escaping links, URLs, and extra action fields, and
  never invokes a command shell. This is a UI action, not a model tool.
- Missing custom folders leave project settings available for repair.

Normal chat data and existing project files were not used or changed by tests.
Earlier builds are retained. Recovery snapshot:
`/tmp/offline-ai-project-panel.WDpAcG/source.tgz`.

## Evidence

Commands ran from `/Users/bytedance/PythonProjects/offline-ai`.
Logs are in `/Users/bytedance/Library/Caches/Offline AI Validation/`.

| Check | Result | Evidence |
| --- | --- | --- |
| Full Python suite, including 12 live-model tests | 224 passed, none skipped; exit 0 | `project-panel-full.log` |
| Scoped folder adapters, HTTP boundaries, and UI contracts | 39 passed; exit 0 | `project-panel-targeted.log` |
| Frontend tests | 35 passed; exit 0 | `project-panel-frontend-final.log` |
| Project browser scenarios | 20 passed; no page errors | [Project report](browser-projects.json) |
| Existing chat browser scenarios | 24 passed; no page errors | [Chat report](browser-chat.json) |
| Settings/sidebar browser scenarios | 24 passed | [Settings report](browser-settings.json) |
| Actual macOS folder launcher | OS accepted Finder reveal; exit 0 | `project-panel-finder-launch.log` |
| Mac package and installer | 31 passed; exit 0 | [Mac package report](../../dist/1.7.1/macos/package-verification.json) |
| Windows static verification | Three passed; exit 0; native execution unavailable | [Windows package report](../../dist/1.7.1/windows/package-verification.json) |
| Package source manifests | Both match the tested source; exit 0 | [Package provenance](package-sources.json) |
| Windows archive checksum | Passed; exit 0 | `dist/1.7.1/windows/SHA256SUMS.txt` |
| Mac installer checksum | Passed; exit 0 | `dist/1.7.1/macos/SHA256SUMS.txt` |

Browser model responses are explicit fixtures, while file creation/editing,
PDF rendering, and configured Python checks exercise real local operations.
The OS-launching browser request is intercepted in the browser suite; a separate
real launcher test exercised `/usr/bin/open -R` on the development workspace.
Windows and Linux launcher construction is unit-tested, not executed on those OSes.

Screenshots: [Desktop panel](project-desktop.png), [320px panel](project-320.png).
Tested implementation and evaluator hashes: [source-sha256.txt](source-sha256.txt).

Builds used `bash build_macos.sh --no-dmg` and
`PYTHONDONTWRITEBYTECODE=1 python3 native/package_windows.py`, both exit 0.
The Mac runtime was checked with `native/verify_package.py` before the temporary
`finish-project-panel-installer.py` in the validation cache staged that verified
app and ran `create_disk_image` plus `verify_disk_image`.
Logs: `project-panel-macos-build.log`, `project-panel-macos-verification.log`,
`project-panel-installer.log`, and `project-panel-windows-verification.log`.
The Windows build log is in
`/Users/bytedance/Library/Caches/Offline AI Windows Build/project-panel-build.log`.
Both `SHA256SUMS.txt` files passed `shasum -a 256 -c`. Installer test mounts were
detached; unrelated user-mounted images were left untouched.

## Corrections And Limits

The first browser run caught a flex-sizing issue that stretched the panel to
818px high. Explicit content sizing and a non-growing body corrected it without
relaxing the compact-height assertion.

A read-only Finder AppleScript inspection did not respond within 10 seconds and
was cancelled. OS permissions were not changed. The real Finder command returned
success, but Finder window contents were not independently inspected.

Commands remain Agent-only, disabled by default, and unsandboxed when enabled.
File creation/editing and its existing limits are unchanged. The file-open API
does not accept arbitrary executables or URLs. Model output can still be
incorrect; saved execution evidence and checks remain separate from model prose.

Native Windows execution, physical microphone behavior, and optional media
inference remain outside this run. Mac signing is ad-hoc, not notarized.

## Reproduce

```bash
PYTHONDONTWRITEBYTECODE=1 RUN_LIVE_MODEL_TESTS=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
OFFLINE_AI_TEST_PYTHON="/python/with/requirements-installed" \
  OFFLINE_AI_PROJECT_EVIDENCE="/tmp/project-panel-browser" node tests/project_scenarios.cjs
OFFLINE_AI_CHAT_EVIDENCE="/tmp/chat-browser" node tests/chat_scenarios.cjs
OFFLINE_AI_PLAYWRIGHT="/path/to/node_modules/playwright" \
  OFFLINE_AI_SETTINGS_EVIDENCE="/tmp/settings-browser" node tests/settings_scenarios.cjs
```
