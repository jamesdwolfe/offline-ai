# Offline AI Builds

Current release: **1.8.2**, with 23 local tools, Python execution, context
compaction, project memory, output validation and per-file undo. The main chat
layout stays simple; advanced controls remain inside Project and Settings.
Commands and thinking default to on, while existing saved preferences are kept.
Send stays beside Stop during responses. Agent defaults to 256 turns and supports
larger budgets or 0 for unlimited; existing saved budgets remain unchanged.
This release also includes code-block Run, automatic startup of an installed
ComfyUI for image/video requests, composer history, collapsed-rail New chat,
expanded local document extraction, and chat/Settings layout improvements.

The current Mac and Windows builds live directly in `dist/`, without platform
or version subfolders on the build machine. Git tracks the distribution records,
not the multi-gigabyte app bundles. A fresh clone does not include installers.

## GitHub Downloads

The download destination is the
[1.8.2 release](https://github.com/jamesdwolfe/offline-ai/releases/tag/v1.8.2).
The DMG and ZIP exceed GitHub's per-file limits and are split into
four ordered files, `.part000` through `.part003`, smaller than 2 GiB each.
Download all four parts for your platform and its `*-SHA256SUMS.txt` file into
one folder. `parts-SHA256SUMS.txt` also provides checksums for individual parts.
Do not try to open an individual part.

On macOS, join the parts and verify the original archive:

```bash
cat Offline-AI-1.8.2-arm64-macOS-26.0.dmg.part* > Offline-AI-1.8.2-arm64-macOS-26.0.dmg
shasum -a 256 -c macos-SHA256SUMS.txt
```

On Windows, use PowerShell to join the parts without loading them all into RAM:

```powershell
$name = "Offline-AI-1.8.2-windows-x64.zip"
$output = [IO.File]::Create((Join-Path $PWD $name))
try {
    Get-ChildItem "$name.part*" | Sort-Object Name | ForEach-Object {
        $inputFile = [IO.File]::OpenRead($_.FullName)
        try { $inputFile.CopyTo($output) } finally { $inputFile.Dispose() }
    }
} finally { $output.Dispose() }
$expected = ((Get-Content windows-SHA256SUMS.txt) -split '\s+')[0]
if ((Get-FileHash $name -Algorithm SHA256).Hash -ne $expected) {
    throw "Checksum mismatch: do not extract this archive."
}
```

Only install or extract after the complete archive's checksum matches.

## Local Builds

| Platform | Deliverable | How To Open |
| --- | --- | --- |
| Mac | `Offline-AI-1.8.2-arm64-macOS-26.0.dmg` | Open the DMG, drag the app to Applications |
| Mac app | `Offline AI.app` | Move the complete app to Applications |
| Windows | `Offline-AI-1.8.2-windows-x64.zip` | Extract everything, then open `Offline AI/Offline AI.exe` |
| Windows folder | `Offline AI/` | Copy the whole folder, not just the EXE |

Mac requires Apple Silicon and macOS 26+. It is ad-hoc signed, not notarized.
Windows targets Windows 10/11 x64 and is unsigned. Its official Microsoft
prerequisite installers are included in the extracted `prerequisites/` folder.
Windows was cross-built on Mac; native Windows execution is not yet verified.

The root of `dist/` contains `macos-build-manifest.json`,
`macos-SHA256SUMS.txt`, `macos-package-verification.json` and corresponding
`windows-*` records. The bundled apps retain their own manifests.
The Mac report records the original verification location before the app was
moved into the root of `dist/`; this does not change the signed app or archive.
New builds default to this directory and refuse to overwrite existing artifacts;
move the current platform's app, archive and metadata first, or specify a
different `--output-dir`. See `../README.md` for Web, Mac, and Windows setup,
optional engines, privacy, and build instructions.

Chat runtimes, the selected GGUF model, the vision projector, PDFium, and the
legacy XLS reader are included.
Optional image/video weights and speech models require separate explicit setup.

`archive/` preserves previous builds and unshipped candidates. Quit the older app
before opening the new copies linked above; this rebuild does not terminate an
existing session or install into Applications.

Agent writes apply automatically, without approval prompts. Diffs and backups
remain available; commands are enabled by default, run without confirmation,
and are not sandboxed. Turn off Allow commands in Settings > Agent to opt out.
They run in the background without a terminal window or interactive input.
The Mac frozen backend is not a general-purpose Python CLI: scripts require an
installed Python executable. Other external commands also need their own tools.
Queue retries are deduplicated; Stop, failure, and restart pause remaining work.
Checkpoint continuation inspects current files and never automatically replays
uncertain commands. PDFs are limited to 20 selected pages and eight scanned pages
per upload; scanned transcription is model-dependent.
Chat has file tools but no command execution. A code block alone is not a saved file.
The saved Mac verification report records 38 passing packaged-app checks.
The Windows report records three passing static checks, not native execution.
These records describe the existing 1.8.2 artifacts. Later packaging-path and
documentation edits have not been rebuilt into those binaries; their original
build manifests and checksums are preserved.
