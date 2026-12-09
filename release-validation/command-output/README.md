# Command Output Validation

Release: **1.5.2**. Source, live-model, browser, Mac package, and Windows static
checks passed. Native Windows execution remains unverified.

## Finding

The reported historical run's saved Activity records contain
`["python3", "hello.py"]` and captured output `Hello, World!\n`.
It ran in the background; output was hidden under Activity. The original script
was not rerun or modified, and the normal application database was inspected
read-only. Older records did not save numeric exit codes or process IDs.

## Changes

- Commands show their actual argv and captured stdout/stderr directly in the reply.
- New runs persist working folder, process ID, exit code, duration, and outcome.
- Missing executables, failures, cancellation, and interrupted outcomes remain distinct.
- Legacy output comes only from saved tool results, never assistant claims.
- Continue task skips its own new job placeholder when selecting prior results.
- File read-back is not described as program execution or passing tests.

Commands remain off by default, automatic when enabled, and not sandboxed.
They do not open a terminal or accept interactive input. Executables must exist
on the host. The Mac app's frozen backend is not a general-purpose Python CLI.

## Evidence

All checks run from `/Users/bytedance/PythonProjects/offline-ai`.
Test storage, logs, and browser captures are isolated under system temporary
directories or `/Users/bytedance/Library/Caches/Offline AI Validation/`.
The pre-edit recovery snapshot is `/tmp/offline-ai-command-output.33MHD9/source.tgz`.

| Check | Result | Evidence |
| --- | --- | --- |
| Pre-edit Python baseline | 144 passed, eight opt-in tests skipped; exit 0 | `command-output-baseline.log` |
| Real subprocess regressions | Ten passed; exit 0 | `tests/test_commands.py` |
| Frontend regressions | 26 passed; exit 0 | `command-output-frontend.log` |
| Chat/command browser scenarios | 24 passed, no console errors; exit 0 | [Chat browser report](browser-chat.json) |
| Full Python suite including nine live model tests | 163 passed, none skipped; exit 0 | `command-output-tests-final.log` |
| Settings/sidebar browser checks | 24 passed, no console errors; exit 0 | [Settings browser report](browser-settings.json) |
| Mac package, real inference, and Python command | 24 passed; exit 0 | [Mac verification](../../dist/1.5.2/macos/package-verification.json) |
| Windows static package checks | Three passed; native execution unverified; exit 0 | [Windows verification](../../dist/1.5.2/windows/package-verification.json) |
| Final source manifests | All 24 Mac and 19 Windows source hashes match; exit 0 | [Source manifest checks](package-sources.json) |
| Windows archive checksum | Passed; exit 0 | `dist/1.5.2/windows/SHA256SUMS.txt` |
| Mac archive checksum | Passed; exit 0 | `dist/1.5.2/macos/SHA256SUMS.txt` |

The first settings browser invocation did not start: `OFFLINE_AI_PLAYWRIGHT`
was omitted and the module was not on the default Node search path. The repeat
uses the existing cached Playwright installation; no dependency was installed.
The initial failure remains in `command-output-settings.log`.

The first live suite ran 163 tests with one assertion failure: the new test
compared an unresolved `/var/...` temporary workspace to its correct recorded
`/private/var/...` path. The real command had already returned the expected
stdout and exit zero. The expectation now compares the resolved workspace;
no execution assertion was removed. Initial evidence remains in
`command-output-tests.log`.

Mac packaging retained its signed app after the installer staging volume initially
refused to unmount with exit 16, "Resource busy." A separate installer-only attempt
encountered the same initial detach error. Both staged copies passed strict deep
signature checks. The test-owned mounts then detached normally, without force.
The second uncompressed image was retained and compressed separately; the app was
not rebuilt, modified, or re-signed. Logs are `command-output-macos-build.log`,
`command-output-macos-installer-recovery.log`, and
`command-output-macos-installer-convert.log`.

Subprocess tests use real temporary Python scripts and verify observable file
side effects, stdout/stderr, success, nonzero exit despite misleading success
text, missing executable, timeout, cancellation, output limits, noninteractive
stdin, persistence, interrupted evidence, and continuation without replay.
Existing non-agent subprocess callers retain their string-return contract.
The final tested implementation and evaluator hashes are in
[source-sha256.txt](source-sha256.txt); verify it from the project root.
The [desktop capture](chat-agent-desktop.png) shows the visible command card.

Browser command data is explicitly a fixture, not evidence of Python execution.
The live model and packaged Mac checks independently require a real command tool
call, matching argv, stdout, exit zero, positive PID, saved evidence, and a file
side effect in an isolated workspace.

The final packaged command returned `Hello, World!\n`, exit code `0`, PID `64642`,
and elapsed time `0.202` seconds. The verifier also confirmed `executed.txt`
contained `PACKAGED-PYTHON` and the saved chat retained the same command record.
The full record, including the actual test interpreter and temporary working
directory, is in the Mac verification report. That temporary workspace was
cleaned up after verification; the user's script was not rerun.

The installer was mounted and its app signature, manifest, Applications link,
instructions, and compressed integrity were verified. All test-owned mounts
were detached. Both archive checksum checks passed. Final source manifests
match the implementation, and existing release folders remain intact.

## Reproduce

```bash
PYTHONDONTWRITEBYTECODE=1 RUN_LIVE_MODEL_TESTS=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
OFFLINE_AI_CHAT_EVIDENCE="/tmp/offline-ai-command-browser" node tests/chat_scenarios.cjs
OFFLINE_AI_PLAYWRIGHT="/Users/bytedance/Library/Caches/Offline AI Browser Tests/node_modules/playwright" \
  OFFLINE_AI_SETTINGS_EVIDENCE="/tmp/offline-ai-command-settings" node tests/settings_scenarios.cjs
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_package.py \
  "dist/1.5.2/macos/Offline AI.app" --report dist/1.5.2/macos/package-verification.json \
  --dmg dist/1.5.2/macos/Offline-AI-1.5.2-arm64-macOS-26.0.dmg
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_windows.py \
  "dist/1.5.2/windows/Offline AI" --static-only \
  --report dist/1.5.2/windows/package-verification.json
```

Run `shasum -a 256 -c SHA256SUMS.txt` inside each release platform directory.
The Mac packaged command test explicitly uses the host test runner's Python
interpreter; it does not establish Python CLI availability on another Mac.

Native Windows execution, physical microphone flows, and optional media inference
are not exercised in this change. Mac signing is ad-hoc, not notarized. Windows
is unsigned. Existing builds and normal user data remain untouched.
