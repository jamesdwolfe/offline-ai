# Settings Footer Validation

Release: **1.3.1**.

The bottom-left Settings button shows a gear icon with the sidebar closed and
the icon plus "Settings" with it open. It opens the existing settings dialog.
The chat history reserves space above it, and a narrow collapsed rail prevents
the button from overlapping the composer.

## Checks

| Check | Result |
| --- | --- |
| Python regression suite | 116 passed; 7 opt-in live-model tests skipped; 123 total |
| Frontend state regressions | 7 passed |
| Real Chromium settings scenarios | 11 passed, no console errors |
| JavaScript syntax | Passed |
| Mac package and installer | 20 checks passed, including bundled Settings markup, real inference, native launch/shutdown, and mounted DMG |
| Windows portable package | Build and three final static checks passed; native Windows execution unavailable |

Browser checks cover expanded/collapsed desktop, scrolling a 30-chat history,
keyboard Enter/Escape and focus return, 430px and 320px layouts, mobile drawer
states, settings-dialog opening, media-options fit, and resizing back to desktop.
Every layout checks the button's bottom-left position and visibility; collapsed
states also check that it cannot overlap the composer.

See `browser-settings.json` for the saved results and the PNG files beside it
for screenshots. The browser test starts the server without loading a model.
It uses only temporary test conversations, not the user's normal database.

Commands:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
node --check web/app.js
OFFLINE_AI_PLAYWRIGHT="/Users/bytedance/Library/Caches/Offline AI Browser Tests/node_modules/playwright" \
  node tests/settings_scenarios.cjs
```

Builds and package reports are under `dist/1.3.1/macos/` and
`dist/1.3.1/windows/`. Earlier versions remain unchanged. Windows is cross-built
and statically checked, not runtime-certified. Native microphone interaction and
optional media inference are not part of this UI-only change's checks.
Both source manifests match the final code, and both archive SHA-256 checks pass.
Temporary test processes and installer mounts were cleaned up.
