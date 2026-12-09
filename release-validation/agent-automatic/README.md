# Automatic Agent Validation

Release: **1.3.0**. This report covers the change from approval-based agent
workflows to one automatic Plan, Work, Review flow.

## Behavior

- Agent has no secondary workflow selector, saved/custom-agent workflow settings,
  or action approval panel.
- Plan and Review use read-only workspace tools. Work applies requested file
  changes automatically; enabled commands also run without confirmation.
- Commands remain disabled by default. When enabled, they are not sandboxed.
- Diffs, backups, cancellation, workspace boundaries, file-conflict checks, the
  global model-turn budget, and per-stage repeated-call protection remain.
- Work must make a real tool call before completing. Review automatically reads
  back changed files and compares them with the completed writes. Stage responses
  and confirmed action records are saved.
- Obsolete workflow fields in saved settings and requests cannot override the
  fixed stages. Missing files can be reported to the model during planning so
  it can proceed to create them in Work.

## Checks

| Check | Status |
| --- | --- |
| Baseline Python suite | 110 tests; 103 passed, 7 opt-in live tests skipped |
| Updated full Python suite | 122 passed, none skipped; 30.623 seconds |
| Frontend state regressions | 7 passed |
| JavaScript and shell syntax | Passed |
| Real Chromium UI and automatic agent scenarios | 9 passed, no console errors; `browser-scenarios.json` |
| Mac native package and installer | 20 checks passed, including automatic write/review, native window/shutdown, signature, and mounted DMG; 63 Mach-O images audited |
| Windows cross-build/static checks | Passed PE/dependency audit, ZIP integrity, all file hashes, and three final static checks; native execution unavailable |

Python command:

```bash
RUN_LIVE_MODEL_TESTS=1 PYTHONDONTWRITEBYTECODE=1 \
  python3 -m unittest discover -s tests -v
```

Logs are outside the project under `~/Library/Caches/Offline AI Validation/`:
`agent-baseline.log`, `agent-regression.log`, and `agent-live-regression.log`.
Browser results and screenshots are saved beside this report. Package reports
and checksums belong under `dist/1.3.0/macos/` and `dist/1.3.0/windows/`.
Both archive checksum checks passed, and both manifests match the final source.

```text
4ab974ac6f04f2048327f134297d57b8939a83dfc0542efae7646173acd918e9  Offline-AI-1.3.0-arm64-macOS-26.0.dmg
21f1a49a08725eda9adf2ee551d8d822f08d205ef9629459306faedd66cb8469  Offline-AI-1.3.0-windows-x64.zip
```

## Findings Resolved

- The repeated-call guard must be scoped to a stage: reading the same file in
  Plan, Work, and Review is valid verification, not a loop.
- The browser test initially queried the job list before asynchronous submission
  finished. It now waits for an actual saved job before checking its state.
- A real browser run showed Plan reading a file that did not exist yet, which
  previously ended the whole job. That case now returns a missing-file tool result;
  invalid paths and workspace violations still fail. Regression coverage was added.
- Browser checks also caught the model describing a create/update without any
  write tool call. Stages now receive explicit current-stage instructions and
  confirmed execution records; Work requires a tool call and Review performs
  deterministic read-back checks. Assertions still check actual file contents.
- Follow-up edits could drift toward the earlier chat task. Each stage now
  includes the latest user request explicitly, without repeating attachments.

## Release Safety

An existing packaged Mac app was in use at `dist/macos/Offline AI.app` when this
work began. That build was not moved or overwritten. Updated releases are written
separately under `dist/1.3.0/`. Quit an older app before opening the new one.

Tests use isolated temporary storage. No existing conversations are cleared,
no running user app is terminated, and no dependencies need to be installed.
Windows runtime execution and physical-microphone testing remain unverified.
Mac is Apple Silicon/macOS 26+, ad-hoc signed, not notarized; Windows is unsigned.
Optional ComfyUI/Whisper inference from the packaged Mac app was not rerun for
this agent-only release; those 1.2 checks remain historical evidence. Source
browser dictation with prerecorded audio passed again. Test installer mounts and
abandoned staging directories were cleaned up.
