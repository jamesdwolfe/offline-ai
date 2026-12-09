# Sidebar Rail Validation

Release: **1.5.1**. Layout and Mac package checks passed.
Windows passed static checks; native execution remains unverified.

The collapsed sidebar keeps a full-height, 56px light-gray rail (`#f7f7f7`).
The toggle and Settings buttons are both 40px square, with their buttons and
SVG icons centered at x=28px. The model picker stays outside the rail.
The expanded desktop sidebar is unchanged. On narrow windows, the drawer toggle
stays clickable without overlapping New chat.

## Checks

| Check | Result | Evidence |
| --- | --- | --- |
| Existing interface baseline | 10 passed | `python3 -m unittest discover -s tests -p test_ui.py -v` |
| Python regressions | 144 passed; 8 opt-in live tests skipped; exit 0 | `sidebar-rail-tests.log` |
| Frontend regressions | 22 passed; exit 0 | `sidebar-rail-frontend.log` |
| Sidebar/settings browser scenarios | 24 passed, no console errors | [Browser report](browser-settings.json) |
| Chat browser regressions | 21 passed, no console errors | [Chat report](chat/browser-chat.json) |
| Mac package and installer | 22 checks passed; exit 0 | [Mac report](../../dist/1.5.1/macos/package-verification.json) |
| Windows package | Three static checks passed; native execution unverified | [Windows report](../../dist/1.5.1/windows/package-verification.json) |
| Source manifests | All 24 Mac and 19 Windows source hashes match | Platform build manifests |
| Archive checksums | Both passed; exit 0 | Platform `SHA256SUMS.txt` files |

Browser checks measure both button and icon centerlines within 0.5px, the rail's
full viewport height and exact background color, click targets, composer/model
spacing, expanded/collapsed states, and resizing. Viewports cover 320px, 430px,
1180px, and 2048px widths. Existing settings, keyboard navigation, download
progress, and cancellation checks remain included.

The screenshots beside this report show the rendered layout. Browser runs use
temporary databases and explicit transfer fixtures, not normal app data or real
model downloads. Python chat/agent inference logic was not changed in this fix.

Mac verification checked the bundled rail markup, relocated signatures and 63
native images, real text/file/image inference, chat branching, agent tools and
automatic writes, native window startup/shutdown, and the mounted installer.
Both platform manifests match the final source. Test-owned processes and
temporary installer mounts were cleaned up. The existing app and its data were
not modified; quit the older app before opening the new build.

Final build-manifest SHA-256 values:

```text
macOS   b38673ca09b85087d690768541f486d946bb52f26fa0a04a14f39b5aa95e6615
Windows e3738a2d30a44b28ada8c680916de5a2be8cf582c7b692c4ccbc425c46ee5c57
```

## Reproduce

Run from the project root:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
OFFLINE_AI_PLAYWRIGHT="/Users/bytedance/Library/Caches/Offline AI Browser Tests/node_modules/playwright" \
  OFFLINE_AI_SETTINGS_EVIDENCE="$PWD/release-validation/sidebar-rail" \
  node tests/settings_scenarios.cjs
OFFLINE_AI_CHAT_EVIDENCE="$PWD/release-validation/sidebar-rail/chat" \
  node tests/chat_scenarios.cjs
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_package.py \
  "dist/1.5.1/macos/Offline AI.app" --report dist/1.5.1/macos/package-verification.json \
  --dmg dist/1.5.1/macos/Offline-AI-1.5.1-arm64-macOS-26.0.dmg
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_windows.py \
  "dist/1.5.1/windows/Offline AI" --static-only \
  --report dist/1.5.1/windows/package-verification.json
```

Run `shasum -a 256 -c SHA256SUMS.txt` inside each platform release directory.
Test and Mac build/verification logs are in
`~/Library/Caches/Offline AI Validation/`. The Windows build log is
`~/Library/Caches/Offline AI Windows Build/sidebar-rail-build.log`.

Earlier releases and normal app storage are preserved. Native Windows execution,
physical microphone permission flows, and optional media inference are not part
of this layout-only change's verification. Mac signing is ad-hoc, without
notarization; Windows is unsigned.
