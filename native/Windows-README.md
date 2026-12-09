# Offline AI For Windows

Extract the entire ZIP into a writable folder, then open `Offline AI.exe`.
Do not move the EXE away from the accompanying folders.

Requires Windows 10/11 x64 (Intel/AMD), at least 16 GB RAM, and preferably 24 GB
or more. A recent Vulkan GPU driver enables GPU acceleration; CPU fallback is
included but slower. Windows ARM64 execution is not validated.

If needed, run the official offline installers in `prerequisites/` first:

- `vc_redist.x64.exe`: Microsoft Visual C++ runtime.
- `MicrosoftEdgeWebView2RuntimeInstallerX64.exe`: Microsoft WebView2 runtime.

These installers may request Windows administrator approval. They are never run
silently by Offline AI. The app's Python, llama.cpp, chat model, and vision
projector are included. No Python install is needed for chat or agent workflows.

Open settings from the bottom-left gear: icon-only with the sidebar closed, or
icon plus Settings with it open. The model button still opens the same panel.
The closed sidebar keeps a light-gray rail with its toggle and Settings icons
centered in the same column.
Settings have Models, Chat, Agent, Media, Voice, Downloads, and System sections.
Downloads show per-file percentage, transferred size, speed, and ETA when known,
with separate verification/installation states and a Cancel control.

Message controls offer copy, quote, edit, retry, branch, and Markdown export.
Edits and retries open a new chat, preserving the original. Branching never
replays agent actions or rewinds workspace files. You can draft while a response
runs; Escape in the composer stops it.

The top-right file icon opens Project: per-chat folders, files, real check
commands, queued follow-ups, and checkpoints. Use @file.py or @file.py:10-40 to
capture a file reference; quotes support spaces. Detect suggests check commands
without running them. Save checks and keep Allow commands on to execute them.
Automatic repair is bounded to three check-suite attempts within the agent budget.
The Send arrow stays beside Stop while responding. Send or Enter schedules a
text-only Chat or Agent follow-up; Shift+Enter inserts a newline.
Agent defaults to 256 turns. Settings > Agent > Turn budget accepts larger
budgets or 0 for unlimited. Saved budgets remain unchanged on upgrade.
Cancellation, repeated-call/error guards and command timeouts still apply.
Stop, failure, or restart pauses remaining work. Checkpoints do not roll back
files or replay commands. Sidebar search finds titles and message text.

Chat and Agent share each conversation's files across follow-up requests.
The first query initializes src/ for code, documents/ for notes, and outputs/
for results in a private project. Custom folders are not rearranged. Open Project
from the top-right file icon. Its compact file browser keeps Changes, Add files and Settings
collapsed. Open in Explorer opens the browsed project folder without enabling
Agent commands; the full folder path remains available inside Settings.
Both modes can create and edit real UTF-8 text files, with read-back, backups,
and saved change records. Project context stays in the background, without
automatic project labels, file cards, or file-tool panels in Chat. Existing
files must be read before Chat replaces them.
Queued Chat has the same file tools. Chat never runs commands; use Agent with
Allow commands for execution. Stop retains completed writes.
Recognized explicit file instructions require an actual write before successful
completion. Text-only save claims get one correction, then an explicit error.
Ordinary explanations are not forced to change files.

The 23-tool catalogue includes local retrieval, Python symbols, diffs, JSON/CSV
inspection and workflow recipes. Extra tools load as needed. Older context is
compacted without rewriting saved history. Project > Settings > Memory holds
editable folder facts; Project > Checks > Expected outputs defines file
requirements. Changed Python, JSON and CSV files are format-checked with bounded
repair. Project > Changes offers per-file diffs and conflict-aware Undo for
recorded text-tool writes, not commands, directories, imports or media.

Agent's run_python tool and the Run Python button in .py previews use the bundled
Python by default. They capture real output and exit status. Select a different
interpreter in Settings > Agent > Tools when a script needs other installed packages.

PDFium is bundled for local PDF extraction/rendering. Text PDFs keep page markers;
scanned pages use the loaded local vision model. Select at most 20 pages and eight
scanned pages per upload; there is no application per-file byte cap. Split longer
PDFs into page ranges. Verify important scanned
values against the original; model transcription can be wrong.
JSON, CSV and other readable text files upload unchanged. XLS/XLSX, DOCX, PPTX,
ODT, ODS and EPUB are extracted locally as text. Macros are not executed;
encrypted files and generic ZIP archives are not supported.

Use the selector above the input for Chat,
Agent, Image, or Video. Agent automatically runs Plan, Work, Review, with no
workflow sub-menu or approval prompts. Work applies file changes automatically;
diffs and previous contents are saved. Choose a workspace where the agent may
edit files. Stop cancels further work, not completed changes.

Agent responses show stage progress, expandable tasks, command output, and
activity. Browse current files in Project. Targeted edits require a prior read
and reject stale or ambiguous text.
Verified means the file matched its completed write on read-back, not that tests
passed. Continue task starts a fresh run using prior results and current files.

Commands are on by default and run without confirmation. Disable Allow commands
in Settings > Agent to opt out. Saved settings are preserved.
Chat thinking is on by default; Settings > Chat > Reasoning controls it and
also applies to Agent model turns. Commands are
NOT sandboxed: they can access your account's files and network beyond the workspace.
They run in the background without a terminal window or interactive input.
Captured output is visible in the response; Details shows the working folder,
exit code, process ID, and duration. Older runs show only evidence that was saved.
The executable must exist: use a full path when a tool is not on PATH.
The bundled Python is at `python/python.exe`; it is not registered as `python3`.

Windows dictation uses the included whisper-cli. Click its setup button once to
download the verified English recognition model, then use the microphone. Audio
is processed locally. Windows microphone privacy permissions must allow access.

Optional media setup requires a normal Python 3.12, 3.13, or 3.14 installation
from python.org under your user account, or an existing ComfyUI installation.
Its environment and separate image/video weights are not included in the ZIP.
Media inference is local after setup. The bundled embedded Python is deliberately
not modified by pip.

Private data lives in `%LOCALAPPDATA%\Offline AI`, outside this folder. Closing
the window shuts down its owned backend; a Windows Job Object also cleans up
owned backend children if the launcher terminates unexpectedly.

This Windows release is cross-built and unsigned, not Authenticode-signed.
Windows SmartScreen may require an explicit trust decision. Its PE architecture,
file integrity, model hashes, and dependency inventory were inspected on macOS.
Native Windows GUI, GPU, microphone, and process-lifecycle tests remain pending.
Do not treat those static checks as Windows runtime certification.

Run `Verify Windows.cmd` on a Windows machine to exercise the packaged runtime
and native lifecycle and produce a local verification report.

See `licenses/` for third-party notices, `build-manifest.json` for pinned inputs,
and `windows-SHA256SUMS.txt` alongside the ZIP for its checksum.
