# Shared Chat And Agent Files

Candidate release: **1.7.0**. Packaged testing reproduced a text-only claim of
editing a file, with zero tool calls. A completion guard is implemented and its
targeted regressions pass. Final full tests and rebuilt package checks are running.

## Behavior

One persistent project belongs to each conversation. Follow-up queries and mode
switches reuse it; new chats and branches have their own default folder. A
configured custom folder is retained and is not rearranged. App-owned projects
initialize `src/`, `documents/`, and `outputs/` on their first query.

Both Chat and Agent receive a fresh bounded directory outline and recent changed
paths. Chat now has actual list/read/search/write/edit tools, including streamed
function-call assembly and queued follow-ups. Ordinary replies still stream.
Chat cannot execute commands. Agent retains automatic Plan, Work, Review and
optional command execution.

Each reply records its originating request, workspace, changes, and content
digests. Clickable Created/Updated buttons open current files and identify later
edits. Historical results cannot silently open a different selected workspace.
The project label beside the mode selector exposes the folder and structure.

The bundled local model actually created `documents/plan.txt`, edited it on a
follow-up, and let Agent edit that same file. The live test checks file bytes and
persisted evidence, not only model prose.

## Checks

Working directory: `/Users/bytedance/PythonProjects/offline-ai`.
Tests use isolated temporary data, never normal chat history or user projects.
Logs/intermediate captures are under
`/Users/bytedance/Library/Caches/Offline AI Validation/`.
Recovery snapshot: `/tmp/offline-ai-chat-files.QHJeil/source.tgz`.

| Check | Result | Evidence |
| --- | --- | --- |
| Baseline | 196 tests, 11 live tests skipped; exit 0 | `chat-files-baseline.log` |
| First full implementation suite | 209 tests passed, including live inference; exit 0 | `chat-files-full.log` |
| Focused real Chat create/edit and Agent handoff | Passed; exit 0 | `chat-files-live-first.log` |
| Full suite before write-completion guard | 211 passed, including 12 live-model tests; none skipped; exit 0 | `chat-files-release-full.log` |
| Write-completion guard and queue regressions | Passed; exit 0 | `chat-files-write-guard.log` |
| Final full suite | Running | `chat-files-guard-full.log` |
| Frontend regressions | 35 passed; exit 0 | `chat-files-frontend-release.log` |
| Project/browser workflows | 18 passed; exit 0; no page errors | [Browser report](browser-projects.json) |
| Existing chat workflows | 24 passed; exit 0; no page errors | [Chat report](browser-chat.json) |
| Existing settings workflows | 24 passed; exit 0; no console errors | [Settings report](browser-settings.json) |
| Mac runtime and installer | Rebuild pending verification | Prior failures archived with exact evidence |
| Windows static checks | Rebuild pending verification; native execution unavailable | Platform report |
| Package source manifests | Pending rebuilt manifests | [Provenance](package-sources.json) |
| Windows archive checksum | Pending rebuilt archive | Platform sidecar |
| Mac installer checksum | Pending | Platform sidecar |

Coverage includes fragmented streamed tool calls, actual writes, follow-up edits,
backup creation, request links, path escapes, command rejection, incomplete and
token-truncated calls, cancellation before execution, retained writes on later
failure, external edits/deletion, custom folders, bounded structure listings,
queued file tools, and preservation of the media prompt in shared dispatch.

Screenshots: [Project folders and results](chat-project-files.png),
[320px project dialog](project-320.png).
Tested file hashes: [source-sha256.txt](source-sha256.txt).

## Corrections

- The browser environment's installed Playwright resolves
  `waitForFunction(async () => false)` with false rather than waiting. A minimal
  reproduction confirmed this. Async queue predicates in the project runner
  now use explicit awaited API polling, with the same completion assertions and
  timeout. Earlier premature-wait failures remain in
  `chat-files-browser.log` and `chat-files-browser-diagnostic.log`.
- A queued-answer local variable could shadow the original media prompt in
  shared dispatch. It was renamed and covered by a media dispatch regression.
- Final read-back invalidates file verification after external edits or deletion.
  Files changed by the user are never restored or overwritten to satisfy a check.
- Packaged Chat claimed an edit but made zero tool calls and left the file
  unchanged. An evidence-expanded second run reproduced it. Conservative syntax
  recognition for explicit English file instructions now requires native tool
  calls until at least one write succeeds. A text-only answer gets one corrective
  attempt, then fails explicitly; its unsupported completion text is cleared.
  Explanations and prose about files are not forced to write. Streamed and queued
  paths share this guard. The evaluator's expected file contents and successful
  write/read-back requirements were not weakened. Pre-guard packages and the
  exact failed response/file evidence remain in
  `dist/archive/1.7.0-before-write-guard/macos/package-verification.json`.

## Limits

File tools handle UTF-8 text, not binary editing: 400 KB on read and 100,000
characters per file. Relative workspace paths, hidden-file exclusions, exact-text
edit validation, backups, and concurrent-change checks remain. Chat requires a
tool-capable model and is bounded to eight model turns, 24 calls, and three
recoverable tool errors. Partial tool calls are never executed.

Structure snapshots show up to 80 entries, descend three directory levels, and
mark truncation. Tools can inspect deeper paths as needed. A model may still fail
to follow a request; file cards reflect actual tool changes, not text claims.
The completion guard recognizes conservative explicit English file instructions,
not every language or possible intent. A successful write/read-back does not
prove that all semantic requirements in a request were met.
Stop retains completed writes. Branching does not copy workspace files.

Commands remain Agent-only, disabled by default, automatic and unsandboxed when
enabled. Native Windows execution, physical microphone behavior, and optional
media inference are not verified in this run. Mac signing is ad-hoc, not notarized.
No new dependencies were installed.

## Reproduce

```bash
PYTHONDONTWRITEBYTECODE=1 RUN_LIVE_MODEL_TESTS=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
OFFLINE_AI_TEST_PYTHON="/python/with/requirements-installed" \
  OFFLINE_AI_PROJECT_EVIDENCE="/tmp/chat-file-browser" node tests/project_scenarios.cjs
OFFLINE_AI_CHAT_EVIDENCE="/tmp/chat-browser" node tests/chat_scenarios.cjs
OFFLINE_AI_PLAYWRIGHT="/path/to/node_modules/playwright" \
  OFFLINE_AI_SETTINGS_EVIDENCE="/tmp/settings-browser" node tests/settings_scenarios.cjs
```
