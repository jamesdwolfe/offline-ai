# Chat and Agent Validation

Release: **1.5.0**. Source, browser, and Mac runtime checks passed.
Windows passed static checks; native Windows execution remains unverified.

## Changes

- Small message controls: copy, quote selected/full text, edit, regenerate,
  branch, save Markdown, and continue. Edits and retries preserve the original
  conversation in a separate branch, including attachment ownership.
- Follow-up drafts remain editable while generation runs. Stop also works during
  submission. Reading history keeps its scroll position; Jump to latest restores
  the latest response when requested.
- Agent mode remains automatic Plan, Work, Review, without approval prompts.
  It adds short task lists, ranged reads, exact-text edits, verified change
  summaries, and expandable activity that survives polling and reload.
- Targeted edits reject missing reads, stale files, and ambiguous matches.
  Original file contents and diffs remain available.
- Ordinary tool errors have bounded correction opportunities. A recorded plan
  advances to Work; checklist-only loops cannot stand in for workspace actions.
  All corrective turns count toward the existing turn limit.

Continue task starts a fresh run with the prior execution record and current
workspace. It does not replay saved tool calls or resume an exact checkpoint.
Chat branches do not copy, restore, or undo workspace files. Verified file
changes mean read-back matched the completed write, not semantic correctness
or passing tests. Commands remain off by default and are not sandboxed when enabled.

## Results

| Check | Result | Evidence |
| --- | --- | --- |
| Baseline Python suite | 121 passed; 7 live tests skipped | `chat-agent-baseline.log` |
| Baseline frontend suite | 15 passed | `chat-agent-frontend-baseline.log` |
| Full Python suite with local inference | All 151 passed, no skips; exit 0 | `chat-agent-release.log` |
| Frontend and syntax | All 22 passed; JS/build-script syntax passed; exit 0 | `chat-agent-frontend-verified.log` |
| Chromium chat/agent scenarios | 21 passed; no console errors | [Browser report](browser-chat.json) |
| Chromium settings/download scenarios | 21 passed; no console errors | [Settings report](settings/browser-settings.json) |
| Mac package and installer | All 22 checks passed; exit 0 | [Mac report](../../dist/1.5.0/macos/package-verification.json) |
| Windows portable package | Three static checks passed; native execution unverified | [Windows report](../../dist/1.5.0/windows/package-verification.json) |
| Final source provenance | All 24 Mac and 19 Windows source hashes match | Platform build manifests |
| Release archive SHA-256 | Both passed; exit 0 | Platform `SHA256SUMS.txt` files |

The Python suite includes real local-model chat, memory, file/image understanding,
cancellation, context-overflow handling, actual agent reads/writes, and a targeted
`edit_file` change with `update_plan` task progress and deterministic read-back.
No normal app database is used.

Mac verification relocated the app, audited 63 native images, checked signatures
and model hashes, and ran real text/file/image inference. It also exercised
message editing into a new branch with preserved attachment context, actual
agent tool calls and automatic writes, saved agent progress, the native window,
and owned-process shutdown. The mounted installer matched the verified app and
included its Applications link and instructions. Dynamic loading used the
bundled Metal plugin without Homebrew or developer runtime libraries.

Both platform manifests match final source hashes. Test-owned processes and
installer mounts were cleaned up. The user's existing 1.4.0 app was observed
still running and was not stopped. Quit that older app before opening 1.5.0;
otherwise a new window may connect to the already-running older backend.

The chat browser suite uses an explicit local fixture server. Its chat text,
agent stages, and file-change metadata are fixtures, not real inference or file
edits. It tests real application rendering, APIs, branching, uploads, clipboard,
Markdown downloads, drafts, scroll behavior, cancellation, details persistence,
reload, and 430px/320px layouts. Real tool execution is verified separately in
the Python/model tests. Settings download progress uses explicit transfer fixtures;
no large model download was repeated.

## Corrections Found

- The small model could cycle through checklist updates instead of leaving Plan.
  Recording a plan now advances the stage; Work initially offers workspace
  tools rather than the checklist tool. Further checklist updates need an
  intervening workspace action. Repeat guards and turn limits remain enforced.
- A required Work tool could be omitted. One corrective turn is allowed; repeated
  text-only completion still fails rather than claiming work was executed.
- A delayed stream-start event could pull the reader back to the latest message.
  Start now follows the current scroll position, like later stream updates.
- Stop could arrive before the stream/job was accepted. A pending stop is applied
  again as soon as the accepted operation is known.
- Chat and job completion could unlock the composer before saved history
  refreshed. Unlock now follows hydration of the saved final result. The browser
  test deliberately holds that request to verify a fast follow-up stays a draft
  and message actions remain disabled.
- Early browser attempts also corrected a native `summary` locator and waited
  for asynchronous chat navigation before asserting draft restoration.

## Reproduce

Run from the project root:

```bash
RUN_LIVE_MODEL_TESTS=1 PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
node --check web/app.js
node --check web/features.js
bash -n build_macos.sh
node tests/chat_scenarios.cjs
OFFLINE_AI_PLAYWRIGHT="/Users/bytedance/Library/Caches/Offline AI Browser Tests/node_modules/playwright" \
  OFFLINE_AI_SETTINGS_EVIDENCE="$PWD/release-validation/chat-agent/settings" \
  node tests/settings_scenarios.cjs
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_package.py \
  "dist/1.5.0/macos/Offline AI.app" \
  --report dist/1.5.0/macos/package-verification.json \
  --dmg dist/1.5.0/macos/Offline-AI-1.5.0-arm64-macOS-26.0.dmg
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_windows.py \
  "dist/1.5.0/windows/Offline AI" --static-only \
  --report dist/1.5.0/windows/package-verification.json
```

Run `shasum -a 256 -c SHA256SUMS.txt` inside each platform's release directory.
The browser scripts use installed Chrome and Playwright. The chat script's
default Playwright location is the same cache path shown above. Test logs stay
under `~/Library/Caches/Offline AI Validation/`; intermediate failure screenshots
also stay there. Final screenshots and browser reports are beside this document.
The pre-change recovery snapshot is
`/tmp/offline-ai-chat-agent.7g00PU/source.tgz`.
Pre-final packages were preserved under `dist/archive/1.5.0-pre-final/`; use the
rebuilt final artifacts under `dist/1.5.0/`.

Build-manifest SHA-256 values for the final artifacts:

```text
macOS   9231cfb9b4600cca09d3618a717b71971e9c2ae6bd33a481fc236749223129ab
Windows 1b37f56fe902357d962f54eb08f94eb8e14a852caf92e407798ee8cec8cfa51d
```

## Provenance and Limits

The user-supplied Claude archive labels itself proprietary and not licensed for
redistribution. Only its high-level architecture/tool documentation informed
general interaction ideas. No archive implementation source, prompts, branding,
or assets are reused or bundled; authenticity was not independently verified.
The changes are original Python/plain-JavaScript implementations using local
llama.cpp models, with no new dependency, cloud inference, account, or telemetry.

Native Windows execution, physical microphone permission flows, and live native
dictation remain unverified. Optional media/Whisper inference passed historical
checks but was not repeated for this chat/agent update. Mac builds are ad-hoc
signed, not notarized; Windows builds are unsigned. Earlier releases and normal
app storage are preserved.
