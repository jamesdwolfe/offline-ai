# Offline AI For Mac

Drag Offline AI.app to Applications, then open it. Python, llama.cpp, Metal
plugins, the selected DeepSeek/Qwen3.5 9B GGUF model, and its vision projector are
included in the full offline build. No Homebrew or developer tools are needed
for its chat model and agent. Optional image/video and browser speech engines
have explicit setup buttons and separate downloads.

Use Settings at the bottom left to open the settings panel. It shows a gear icon
when the sidebar is closed and the icon plus Settings when the sidebar is open.
The closed sidebar keeps a light-gray rail with its toggle and Settings icons
centered in the same column.
The model name at the top still opens the same panel.

Message controls offer copy, quote, edit, retry, branch, and Markdown export.
Edits and retries open a new chat, preserving the original. Branching never
replays agent actions or rewinds workspace files. You can draft the next message
while a response runs; Escape in the composer stops it.

The top-right file icon opens Project: browse/import/create text files, configure
real check commands, manage queued follow-ups, and inspect saved checkpoints.
Each chat gets a private folder by default. Use @file.py or @file.py:10-40 in a
message to capture a file reference; quotes support paths with spaces.
Project checks require Allow commands and report actual exit codes. Optional
automatic repair is bounded to three check-suite attempts within the agent budget.
The Send arrow stays beside Stop while responding. Send or Enter schedules a
text follow-up after the active reply; Shift+Enter inserts a newline.
Agent defaults to 256 turns. Settings > Agent > Turn budget accepts larger
budgets or 0 for unlimited. Saved budgets remain unchanged on upgrade.
Cancellation, repeated-call/error guards and command timeouts still apply.
Stop, failure, or restart pauses remaining work. Checkpoints do not roll back
files or replay actions; uncertain commands stay disabled in that continuation.
Sidebar search finds titles and message text.

Chat and Agent share this conversation's project across follow-up requests.
New private projects initialize src/ for code, documents/ for notes, and outputs/
for results on the first query. Custom folders keep their layout. Open Project
only from the top-right file icon. Its compact browser has Changes, Add files and Settings
collapsed, with the full folder path inside Settings. Show in Finder reveals
the currently browsed project folder without enabling command execution.
Ask either mode to create or edit a real file. Chat has bounded file tools, not
commands; existing files must be read before replacement. Project context and
file records stay in the background, with no automatic file cards or file-tool
panels in Chat. Text claims or code blocks alone are not saved files.
Queued Chat can edit files too. Stop retains completed writes and their records.
Recognized explicit file instructions require a real write before successful
completion; a model that only claims a save gets one correction, then an error.
Ordinary explanations are not forced to change files.

The 23-tool catalogue includes local retrieval, Python symbols, diffs, JSON/CSV
inspection and workflow recipes. Extra tools load as needed. Older context is
compacted without rewriting saved history. Project > Settings > Memory holds
editable facts shared by chats using that folder; the model does not silently
change them. Project > Checks > Expected outputs configures file requirements.
Changed Python, JSON and CSV files are format-checked with bounded repair.

Project > Changes offers per-file diffs and Undo for recorded text-tool writes.
Undo checks for conflicting edits and retains recovery copies. It does not undo
commands, directories, imports or media. A .py file preview also has Run Python,
which uses the command setting and records real output without model inference.
Settings > Agent > Tools can select the installed Python executable.

PDF support is bundled and fully local. Text PDFs preserve page markers; scanned
pages are rendered and read by the local vision model. Select at most 20 pages
and eight scanned pages per upload; there is no application per-file byte cap.
Split longer PDFs into page ranges. Important scanned
values should be checked against the original; model transcription is fallible.
JSON, CSV and other readable text files upload unchanged. XLS/XLSX, DOCX, PPTX,
ODT, ODS and EPUB are extracted locally as text. Macros are not executed;
encrypted files and generic ZIP archives are not supported.

Settings are grouped into Models, Chat, Agent, Media, Voice, Downloads, and System.
Downloads open automatically and show per-file percentage, transferred size,
speed, and estimated time remaining when available. Verification and installation
have separate statuses. Progress remains visible when switching settings sections.

The package targets Apple Silicon. See the disk-image filename and
`Contents/Resources/build-manifest.json` for the required macOS version. This
build's runtime requires macOS 26 or newer. Intel Macs are not supported by this
artifact.

Open the model selector to manage local GGUF files, browse public Hugging Face
repositories, or download checksum-verified models. Managed files belong in
`~/Library/Application Support/Offline AI/models/`, not inside the signed app.

The composer selector offers Chat, Agent, Image, and Video. Agent always runs
Plan, Work, Review without a secondary selector or per-action approval prompts.
File changes apply automatically during Work; diffs and previous contents are
saved. Choose a workspace where the agent may edit files. Stop cancels further
work but does not undo changes already made.

Agent responses show stage progress, expandable tasks, command output, and
activity. Current files are available in Project. Targeted edits require a prior
read and reject stale or ambiguous text.
Verified means a file matched the completed write on read-back, not that tests
passed. Continue task explicitly starts a fresh run using prior results and
current files; it never resumes automatically after a restart.

Commands are enabled by default and run automatically without confirmation.
Disable Allow commands in Settings > Agent to opt out. Saved settings are preserved.
Chat thinking is on by default; Settings > Chat > Reasoning controls it and
also applies to Agent model turns.
Commands are NOT sandboxed and can access your account's
files and network outside the workspace. They run in the background without
opening a terminal or accepting interactive input. Command output is visible in
the response; Details contains the working folder, exit code, process ID, and
duration. Older runs expose saved output without inventing missing exit codes.
The frozen Mac backend is not a general-purpose Python CLI. Python scripts run
with an installed Python executable; other commands also need their own tools.

Images and video use a separate local ComfyUI engine. In settings, install or
configure it, download the desired generation models, start the engine, refresh
its model list, select the files, and save. SDXL base needs about 7 GB of weights.
Wan 2.1 video needs about 14.5 GB of FP16 weights. These are not inside this app.
Media generation unloads chat to free memory; reload chat when you return to it.

The microphone button uses on-device English recognition in the native Mac app.
Allow Microphone and Speech Recognition access when requested. No cloud fallback
is enabled. The local language assets must be available in macOS. Dictation fills
your draft and never sends it automatically. Browser dictation has a separate
whisper.cpp setup option.

Chat history, uploads, and settings live in
`~/Library/Application Support/Offline AI/`, outside the app bundle. They are
not included in the package. Storage is unencrypted. The model files included
in the app are read-only; moving the app does not move or delete chat history.

Locally built packages are ad-hoc signed unless a Developer ID identity was
provided. They are not automatically notarized. A downloaded, unnotarized app
may require explicit approval in macOS Privacy & Security. Public distribution
should use Developer ID signing and Apple notarization.

Chat uses the model and its template as provided, with an empty default user
system prompt and no added moderation layer. Both modes add operational tool
instructions, current project context, and workspace/tool limits. Chat exposes
file and data tools; Agent can also run commands when Allow commands is on.
Model behavior and accuracy are not guaranteed.

See `Contents/Resources/licenses/` for bundled component licenses and model
attribution. See the source project's README for source-run and build instructions.
The native libraries have modified load paths for relocation. The ggml registry's
compiled plugin-directory literal is also made relative, preserving its byte
length; inference runs from the bundled plugin directory instead of Homebrew.
