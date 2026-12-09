# Expanded Local Toolkit Validation

This is a source upgrade after packaged release 1.7.1. Existing Mac and Windows
installers were not rebuilt. No normal chat database, workspace, installed app,
or model file was used as test data or modified.

## Implemented

- 23 tools in total, up from 8. Extra project, data and workflow schemas load
  on demand instead of occupying every model request.
- Dedicated Python script execution, interpreter discovery/configuration,
  literal arguments, captured output/exit status, cancellation and deadlines.
  Project `.py` previews can run scripts directly without model inference.
- File globs, metadata, multi-file excerpts, lexical retrieval, saved-history
  search, Python symbols, diffs, directories and text-only copies.
- JSON/CSV inspection, format validation, fixed expected-output rules, bounded
  repair, stale-result detection and stronger completion evidence.
- Extractive context compaction with output/schema reserves, preserved current
  requests, intact tool-call/result pairs and unchanged saved history.
- User-editable folder memory shared by chats using that folder, with
  optimistic updates bound to both folder and contents.
- Per-file diff/undo for recorded text-tool changes, exact original bytes,
  conflict checks, recovery copies and durable interruption receipts.
- Four local workflow recipes: Python, data, test repair and static websites.
- No new chat panels. Changes and advanced controls stay collapsed within
  Project and Settings.

## Verification

Final source integration passed. All verdicts below come from completed commands.
The source fingerprint covers the implementation, browser assets, packaging inputs,
test sources and root README used for this verification.

| Check | Result | Evidence |
| --- | --- | --- |
| Baseline Python | Pass: 212 executed; 12 opt-in live tests skipped | `tools-baseline.log` |
| Baseline frontend | Pass: 35 tests | Baseline command output |
| Final Python, including local inference | Pass: 273 tests, including 15 live-model tests; zero skipped; exit 0; 208.658 seconds | `toolkit-release-tests.log` |
| Final frontend | Pass: 35 tests, zero skipped; exit 0 | `toolkit-release-frontend.log` |
| Final Project browser | Pass: 23 scenarios; exit 0 | `browser-projects.json` |
| Final chat browser | Pass: 24 scenarios; exit 0 | `browser-chat.json` |
| Final Settings browser | Pass: 24 scenarios; exit 0 | `browser-settings.json` |
| Source hashes | Pass; exit 0 | `source-sha256.txt`, `toolkit-source-verification.log` |

Command logs are under:

```text
/Users/bytedance/Library/Caches/Offline AI Validation/
```

The browser suites use explicit model fixtures and isolated storage. Their
Python subprocesses, file operations, PDF rendering, HTTP requests and Chrome
interactions are real. The separate opt-in suite uses the actual local GGUF and
vision projector; it is not a mocked inference test.

All 71 browser scenarios passed with zero recorded console errors.
The [desktop panel](project-desktop.png) and [320px layout](project-320.png)
were also inspected visually. Browser reports alongside this document contain
the individual scenario verdicts.

New live-model checks observed:

- `run_python` executed `src/task.py`, printed `RUNPY-593`, exited with code 0,
  and produced the JSON file required by the configured artifact check.
- Chat discovered the data tools, invoked `inspect_data`, and correctly reported
  three CSV data rows.
- After long-history compaction, the model returned the exact saved project key
  `MEMORY-864`. Saved history was not rewritten.

No required source acceptance check remains unresolved. Native packaging and the
additional capabilities explicitly excluded below are not claimed as verified.

## Commands

Run from `/Users/bytedance/PythonProjects/offline-ai`:

```bash
PYTHONDONTWRITEBYTECODE=1 RUN_LIVE_MODEL_TESTS=1 \
  "/Users/bytedance/Library/Caches/Offline AI Validation/projects-venv/bin/python3" \
  -m unittest discover -s tests -v

node --test tests/test_frontend.cjs

OFFLINE_AI_TEST_PYTHON="/Users/bytedance/Library/Caches/Offline AI Validation/projects-venv/bin/python3" \
  OFFLINE_AI_PROJECT_EVIDENCE=/tmp/offline-ai-toolkit-final-project \
  node tests/project_scenarios.cjs

OFFLINE_AI_CHAT_EVIDENCE=/tmp/offline-ai-toolkit-final-chat \
  node tests/chat_scenarios.cjs

OFFLINE_AI_SETTINGS_EVIDENCE=/tmp/offline-ai-toolkit-final-settings \
  OFFLINE_AI_PLAYWRIGHT="/Users/bytedance/Library/Caches/Offline AI Browser Tests/node_modules/playwright" \
  node tests/settings_scenarios.cjs

shasum -a 256 -c release-validation/toolkit/source-sha256.txt
```

## Corrections And Scope

The browser harness needed a direct-child Settings selector after Memory was
nested inside Settings, and an explicit wait for the asynchronously fetched diff
before asserting its content. The assertions were retained.

Additional regressions cover successful filename echoes not counting as script
execution, ordinary questions not triggering output repairs, genuine negative
inspection results remaining usable, concurrent destination creation, line-ending
conflicts, corrupt backups, stale output requirements, and project-folder changes
invalidating open memory editors.

Commands remain disabled by default, automatic when enabled, and **not sandboxed**.
The frozen Mac backend is not a general-purpose Python interpreter: an installed
Python is needed for scripts. No interpreter, dependency or model was downloaded.
The source and Windows embedded-Python paths use their actual Python executable.

Undo is per file, not whole-response transactional rollback. It does not reverse
commands, directories, external side effects, imported files or media. Old change
records without backup pointers remain non-undoable. Original filesystems must
support same-directory hard links for atomic, no-clobber file creation.

Context counts are estimates, retrieval is lexical, and symbol parsing is
Python-only. Syntax checks use the backend Python grammar and do not prove program
correctness. Completion guards recognize conservative explicit English forms;
they are not general intent or semantic correctness classifiers.

Native Windows execution, new packaged Mac behavior and optional speech/media
inference were not verified for this source update. Packaging input lists include
the new modules, but the signed app bundles and installers still contain 1.7.1.
No LSP server, embedding index, persistent background-service manager, model
profile system or multi-agent team was added.

Recovery snapshot from before implementation:
`/tmp/offline-ai-tool-upgrade.LgfVqI/source.tgz`.
