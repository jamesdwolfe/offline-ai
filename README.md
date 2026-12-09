# Offline AI

A small, private ChatGPT-style desktop app using the exact
[Heretic GGUF repository](https://huggingface.co/mradermacher/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-GGUF)
you selected. Text and image inference run on your machine with llama.cpp.

This README covers the **1.8.2 application**, its local storage and execution
model, source development, and packaging. The main interface intentionally stays
small; the detail lives here rather than in permanent chat panels.

**New in 1.8.2:** Python/Bash code blocks offer **Run** beside **Copy code**;
image/video requests can start an installed ComfyUI automatically; the composer
supports Up/Down message history, and the collapsed rail has New chat. Uploads
have no application file-size cap and support local extraction from XLS/XLSX,
DOCX, PPTX, ODT, ODS and EPUB. Chat scrolling, page spacing, and image/video
mode notices have also been refined.

![Offline AI with its light interface and a local-model conversation](app-screenshot.png)

Earlier 1.8.1 shared desktop/web interface, captured from its packaged backend
with a genuine bundled-model response and isolated demonstration data. The image
has not been recaptured from the 1.8.2 package.

> **Before using Agent:** commands are enabled by default and run without a
> confirmation dialog. They are **not sandboxed**. File tools also apply requested
> writes automatically. Use a project you are comfortable letting the model
> change, and keep backups of important work.

## Contents

- [At A Glance](#at-a-glance)
- [Quick Start: Web, Mac, Windows](#quick-start-web-mac-windows)
- [First Session Walkthrough](#first-session-walkthrough)
- [Features](#features)
- [Settings Reference](#settings-reference)
- [Modes And Setup](#modes-and-setup)
- [Upload Limits](#upload-limits)
- [Practical Workflows](#practical-workflows)
- [Tool Reference](#tool-reference)
- [Limits Reference](#limits-reference)
- [Run From Source](#run-from-source)
- [Package For macOS](#package-for-macos)
- [Package For Windows](#package-for-windows)
- [Privacy And Storage](#privacy-and-storage)
- [Backup, Upgrade, And Recovery](#backup-upgrade-and-recovery)
- [Troubleshooting](#troubleshooting)
- [Architecture And Repository Map](#architecture-and-repository-map)
- [Local API Reference](#local-api-reference)
- [Tests](#tests)
- [FAQ And Current Limitations](#faq-and-current-limitations)

## At A Glance

### What The App Is

Offline AI combines a local chat model, a persistent conversation/project store,
and a bounded tool runner. It can answer questions, understand images and PDFs,
create and edit text files, run local programs in Agent mode, and work with
optional local media and speech engines.

The chat model is not the program executor, filesystem, or test runner. It
proposes structured tool calls; the application validates and executes permitted
calls, saves their results, and returns evidence to the model. A generated code
block is not an executed script, and a plausible answer is not proof that a file
exists.

### Capability Matrix

| Operation | Chat | Agent | Direct Project Action |
| --- | --- | --- | --- |
| Answer questions and use conversation history | Yes | Yes, through staged work | No model needed for file browsing |
| Understand uploaded images and scanned PDF pages | With the matching vision projector | With the matching vision projector | Preview project text; not a separate OCR editor |
| Read, search, create, and edit project text | Yes, through actual tools | Yes; mutation only during Work | Browse, create, import and reference files |
| Run a Python script | No execution tool | `run_python` during Work | Run Python in an existing `.py` preview |
| Run arbitrary command argv | No | `run_command` during Work | No general terminal control in Project |
| Run configured subprocess checks | Not automatically | During Work and before Review when configured | Run checks in Project > Checks |
| Validate expected output files | After relevant file work | After relevant work/execution | Direct Python runs check configured outputs |
| Undo recorded text edits | Via Project, not a model undo tool | Via Project, not a model undo tool | Changes > Undo |
| Generate an image or video | Use Image or Video mode instead | No dedicated media tool in the Agent catalogue | Configure a local ComfyUI engine in Settings |
| Dictate a message | Fills the composer | Fills the composer | Native Mac speech or local Whisper |

Project execution actions still require **Allow commands**. Turning that setting
off does not make the application read-only: file tools, manual file creation,
and explicit component setup remain separate capabilities.

### What Offline Means

| Activity | Internet Needed? | Important Boundary |
| --- | --- | --- |
| Bundled text chat and image understanding | No | Model and projector run locally |
| Project file tools, memory, checks, undo and search | No intrinsic requirement | A command or script can still access the network |
| PDF extraction and scanned-page interpretation | No | PDFium and the local vision model perform the work |
| Browsing/downloading model repositories | Yes | Explicit user action against public Hugging Face repositories |
| Installing optional engines or downloading their weights | Yes during setup | Uses external package/model sources |
| Image/video inference with installed local assets | No intrinsic requirement | Trusted ComfyUI nodes can have their own behavior |
| Native Mac dictation | On-device recognition | Required OS language assets must already be available |
| Whisper transcription with installed binary/model | No | Audio is processed on the local machine |
| Clicking an external link or running network-enabled code | Possibly | Outside the app's local-inference guarantee |

"Local inference" is not a firewall, an operating-system sandbox, or a guarantee
that third-party programs never communicate externally. For strict network
isolation, use operating-system controls and a suitable execution environment.

### Hardware And Distribution Expectations

The two bundled GGUF files total **6,404,322,880 bytes**, about **6.40 GB**
or **5.96 GiB**, before runtimes and other package files. The Mac DMG is roughly
5.9 GiB and the Windows ZIP roughly 6.2 GiB. Keep room for the extracted app,
downloads, workspaces, backups, optional engines, and temporary build files.

RAM use is higher than the model's on-disk size. Context length, vision inputs,
GPU buffers, and concurrent applications all matter. The source was exercised
on an Apple Silicon Mac with 48 GB of unified memory. Windows recommendations
of 24 GB or more are guidance, not a native Windows performance certification.
Larger context settings do not improve the model's underlying reasoning ability
and can substantially increase resource use.

The current Mac package targets Apple Silicon/macOS 26+, is ad-hoc signed, and
is not notarized. The Windows package targets x64 Windows 10/11, is unsigned,
and has static rather than native runtime verification on this host.

## Quick Start: Web, Mac, Windows

All builds are under `dist/`. Current releases are version **1.8.2**:

Download binaries from [GitHub Releases](https://github.com/jamesdwolfe/offline-ai/releases/tag/v1.8.2).
Each platform archive has four parts; follow the [reassembly instructions](dist/README.md#github-downloads)
and verify the checksum before installing. A source clone includes distribution
records but not the multi-gigabyte binaries.

These packages include the 23-tool catalogue, Python execution, context compaction,
project memory, output checks and file undo. Commands and thinking default to on;
existing saved preferences are preserved.

| Platform | Open or Install | Requirements |
| --- | --- | --- |
| Mac | `dist/Offline AI.app`, or the `.dmg` beside it | Apple Silicon, macOS 26+ |
| Windows | Extract `dist/Offline-AI-1.8.2-windows-x64.zip`, then open `Offline AI/Offline AI.exe` | Windows 10/11 x64; see prerequisites below |
| Web | Run `python3 -B app.py --open --load-model` from this project | Python 3.9+, llama.cpp, local model files |

Older builds remain in their historical version folders and `dist/archive/`.
They are not the current release. Quit an older running
app before opening the new version; updates do not terminate your current session.
The Windows build is cross-built and statically checked on Mac. Native Windows
execution has not been verified. Mac and browser verification reports are listed
in [Tests](#tests).

### Mac

1. Open `dist/Offline-AI-1.8.2-arm64-macOS-26.0.dmg`.
2. Drag **Offline AI.app** to **Applications**, then open it. Alternatively, move
   `dist/Offline AI.app` directly to Applications.
3. Wait until the model status says **Ready**, then type a message. Use **+** for
   files, drag files into the window, or paste an image.

The interface uses a white chat area and light-gray conversation sidebar.
Use **Settings** at the bottom left to open the settings panel. It shows just a
gear icon when the sidebar is closed, and the icon plus **Settings** when open.
When closed, a light-gray rail remains with the expand button at the top, a
**+** New chat button directly below it, and Settings at the bottom. All three
icons align in the same column. The model name at the top still opens settings.
Use the panel button to show or hide conversation history. Reasoning controls live in settings.
Thinking is on by default for chat; turn it off with **Settings > Chat > Reasoning**.
The same reasoning preference is used for Agent model turns. Saved preferences
override defaults, including explicit opt-outs.
Settings have Models, Chat, Agent, Media, Voice, Downloads, and System sections.
Runtime paths, storage details, and diagnostics are under System.

The packaged app includes Python, llama.cpp, its CPU/Metal plugins, and this model
with its vision projector. It can be moved away from this project folder.
No Python, Homebrew, developer tools, or model download is needed for bundled chat
and agent inference on the receiving Mac. Optional image/video engines and browser
dictation have separate, explicit setup actions. The bundled chat weights occupy
about 6.4 GB, plus the app and runtimes.

**Compatibility:** this artifact is for **Apple Silicon, macOS 26+**. The installed
llama.cpp libraries require macOS 26; the build checks the requirements of every
bundled binary rather than claiming compatibility with older releases.

The build is ad-hoc signed, not notarized. A downloaded copy may require explicit
approval in **System Settings > Privacy & Security**. Public, Gatekeeper-friendly
distribution requires an Apple Developer ID and notarization. The obsolete
source-dependent launcher is archived; use `dist/Offline AI.app`.

### Windows

1. Extract the **entire** `dist/Offline-AI-1.8.2-windows-x64.zip`
   into a local folder.
2. If Microsoft runtimes are missing, run the official offline installers in
   `Offline AI/prerequisites/`: `vc_redist.x64.exe` and
   `MicrosoftEdgeWebView2RuntimeInstallerX64.exe`. They may request administrator
   permission and are never run silently.
3. Open **Offline AI.exe** and wait for **Ready**. Keep the EXE beside its
   `python/`, `app/`, `runtime/`, and `models/` folders.

The portable folder already present at `dist/Offline AI/` can also be
copied in full. Python, llama.cpp, CPU/Vulkan plugins, the chat model, vision
projector, and whisper-cli are included. No separate Python installation is
needed for chat or agent workflows. Prefer 24 GB RAM or more; 16 GB and CPU-only
operation may require a smaller context and run slowly. These are recommendations,
not certified Windows hardware results.

The EXE is unsigned. Windows SmartScreen may request an explicit trust decision.
Use current GPU drivers for Vulkan acceleration. Intel/AMD x64 is the target;
Windows ARM64 is not validated. Run **Verify Windows.cmd** to test actual model
inference and window shutdown on a Windows machine. See the bundled **Read Me.md**
for optional speech/media setup. Closing the window stops its owned processes.

### Web

From a terminal in this project, use the same local interface in your browser:

```bash
python3 -B app.py --open --load-model
```

First-time source setup is described in [Run From Source](#run-from-source).
On Windows with Python installed, use `py -3 -B app.py --open --load-model`.
On Mac, **Start Offline AI.command** is also available.
Open `http://127.0.0.1:8765` if the browser does not open automatically.
Keep the terminal running; press **Ctrl+C** to stop the server.
Do not open `web/index.html` directly or expose this service to the internet.
Do not run a second instance against the same data folder.
The Mac native launcher can connect to an already-running instance on that port.
Quitting the native app stops its own backend and model process; if it connected
to an existing command-line instance, that instance keeps running.

## First Session Walkthrough

This sequence demonstrates the difference between talking about work, saving
work, and executing work. No optional image/video engine is needed.

1. Launch the app or source server and wait for the chat model to become ready.
2. Open **Settings > Chat**. Reasoning is on for fresh settings; leave it on for
   this walkthrough. Existing installations retain previously saved preferences.
3. Open **Settings > Agent** and review **Allow commands**. Leave it on only if
   you want the application to execute programs with your account's permissions.
4. Start a new conversation and send a simple question to confirm inference works.
5. Open **Project** using the top-right file icon. Check the folder under its
   collapsed Settings section. A configured global Agent workspace can be the
   starting folder for new chats; otherwise the app uses a private per-chat folder.
6. In Chat, send:

   ```text
   Create src/hello.py containing print("Hello, World!").
   Save the actual file using the project tools, not just a code block.
   ```

7. Open Project, enter `src`, and preview `hello.py`. Confirm that the actual
   file contains the expected code.
8. Click **Run Python** in the preview, or switch to Agent and send:

   ```text
   Run src/hello.py using run_python. Do not modify it.
   Report the actual output and exit code.
   ```

9. Confirm a command result with output `Hello, World!` and exit code `0`.
   On a packaged Mac, configure an installed interpreter in
   **Settings > Agent > Tools > Python executable** if discovery fails.
10. Return to Chat and request a focused edit:

    ```text
    Read src/hello.py, then replace Hello, World! with Hello, local AI!
    Change only that text in the real file.
    ```

11. Open **Project > Changes**, inspect the diff, and use Undo on the modification.
    Undoing the earlier creation instead would remove the newly created file
    only if it still matches that creation's saved version.

The first Chat/Agent query prepares `src/`, `documents/`, and `outputs/` in an
app-owned default project. Merely opening Project is not the same as running a
query, and a custom folder is not rearranged to match this layout.

If a step fails, inspect the actual error before retrying. Stop or failure does
not rewind completed file writes or command side effects.

## Features

- Streaming chat with saved conversations, Markdown/code rendering, copy, quote,
  message editing, non-destructive retry/branching, and Markdown export.
- Real image understanding through the model's matching vision projector.
- Text-file understanding regardless of extension: source code, Markdown, CSV,
  JSON, XML, HTML, logs, configuration files, extensionless files, and other text.
- Multiple attachments, upload previews, stop generation, and retry any chat reply.
- Editable follow-up drafts during generation and a jump-to-latest control.
- Optional reasoning mode, editable system prompt, temperature, response limit,
  model paths, and context size.
- No cloud API, account, telemetry, remote font, CDN, or app-level moderation filter.
- A local model library with import, one-click switching, and resumable,
  SHA-256-verified Hugging Face GGUF downloads.
- Agent mode with automatic Plan, Work, Review, task lists, targeted edits,
  saved file-change records and diffs/backups, bounded error recovery, optional
  automatic commands, cancellation, and saved activity.
- Local image and MP4 video generation through ComfyUI, with optional setup,
  model selection, custom API workflows, previews, and downloads in the chat.
- On-device Mac dictation, plus optional whisper.cpp dictation in a browser.
- Chat and Agent can create and edit project text files using real tools.
  Chat has no command-execution tool. Uploaded code and generated HTML are
  displayed as content, never automatically executed.

**About "uncensored":** the selected checkpoint is already an ablated/decensored
Heretic model. The app uses its supplied weights and chat template without further
modifying them. The user-configurable system prompt is empty by default; both
Chat and Agent add operational file-tool instructions and project context.
No app can guarantee that a
model never refuses, produces accurate answers, or follows every instruction.

## Settings Reference

Open Settings from the bottom-left gear or the model name in the header.
Settings are global to the selected application data directory. Project folder,
instructions, output requirements, memory, queue and checkpoints are managed
separately in Project.

Changing source defaults does not overwrite a saved preference. A setting saved
as `false` stays false after an upgrade, even when a new installation defaults
to `true`. Settings cannot be saved during an active reply/generation job.

### Chat And Agent Defaults

| UI Setting / Stored Key | Fresh Default | Accepted Values / Behavior |
| --- | --- | --- |
| Temperature / `temperature` | `0.7` | Number from `0` to `2`; lower values usually reduce variation |
| Response tokens / `max_tokens` | `4096` | Integer `64` through `16384`; must be smaller than context size |
| Context / `context_size` | `32768` | API accepts integer `4096` through `131072`; UI offers 8,192 through 131,072 |
| Reasoning / `thinking` | `true` | Passed to the model's chat template for Chat and Agent |
| System prompt / `system_prompt` | Empty string | Up to 16,000 characters; operational tool instructions are added separately |
| Workspace / `agent_workspace` | Empty string | Default folder for newly initialized projects, not a retargeting control for existing chats |
| Allow commands / `agent_commands` | `true` | Enables Agent execution and direct Project run/check actions |
| Python executable / `agent_python` | Empty string | Automatic interpreter selection; an explicit path overrides it |
| Turn budget / `agent_steps` | `256` | `0` for unlimited, or an integer of at least `3`; shared across Plan, Work and Review |

Thinking and the final answer share the response token budget. A small budget
can leave little room for an answer or a complete tool call. An incomplete tool
call is not executed simply because part of its arguments appeared in the stream.
Raise the response budget for involved work, or disable Reasoning when you
prefer shorter non-thinking responses.

Context is a separate limit: it must accommodate instructions, conversation,
attachments, tool schemas/results, and reserved output space. Increasing response
tokens reduces the input space available for the same context window.

### Runtime And Optional Components

| Setting | Default | Purpose |
| --- | --- | --- |
| `model_path` | Resolved local Q4_K_M GGUF | Source `models/`, bundled models, or a matching managed default model |
| `projector_path` | Resolved local Q8_0 projector | Required for images and scanned PDF pages; clear for text-only use |
| `runtime_path` | Empty | Explicit `llama-server` executable, bundled runtime, or discovery |
| `comfy_url` | `http://127.0.0.1:8188` | HTTP on loopback only; no credentials, URL path, query or fragment |
| `comfy_directory`, `comfy_python` | Empty | Local ComfyUI installation and its separate interpreter |
| `image_checkpoint` | Empty | Selected installed SD/SDXL checkpoint |
| `video_model`, `video_clip`, `video_vae` | Empty | Selected Wan model, text encoder and VAE |
| `image_workflow`, `video_workflow` | Empty | Optional ComfyUI API-format JSON; up to 150,000 characters each |
| `whisper_path` | Empty | Local Whisper executable path or discovery |
| `whisper_model_path` | Empty | Local speech recognition weights |

Changing model, projector, runtime path or context size requires a model reload.
Save, unload, and load again; the status reports when a restart is required.
Temperature, response tokens, reasoning and tool preferences are read for
subsequent requests. Settings changes do not retroactively alter an active run.

### Project Settings

| Field | Default | Scope |
| --- | --- | --- |
| Folder / `workspace` | Private folder or captured global/legacy workspace | One saved project configuration per chat |
| Instructions / `instructions` | Empty | Up to 8,000 characters of project-specific instructions |
| Checks / `checks` | `[]` | Up to four named subprocess argv arrays |
| Run before Review / `auto_checks` | `true` | Automatic Agent check execution when checks are configured |
| Expected outputs / `artifacts` | `[]` | Up to eight fixed file-validation rules |
| Memory | Empty | Up to 4,000 characters, shared by canonical folder rather than chat ID |

There is no model-facing configuration tool for rewriting saved checks or output
requirements. That separation is not an OS security boundary: enabled commands
still have the account's filesystem and network access.

## Modes And Setup

The small selector above the input switches between **Chat**, **Agent**, **Image**,
and **Video**. Settings open from the bottom-left gear or the model name in the
header. There are no additional dashboards, cloud accounts, or remote inference
providers.

### Messages

Each saved message has small Copy and More controls. User messages also have
Edit; chat replies have Regenerate. **Edit and Regenerate create a new chat
branch**, keeping the original conversation and its later messages unchanged.
Edits retain the original message's attachments. Regenerate works on older chat
replies, not only the newest one.

Completed assistant code blocks labeled `python`, `python3`, `py`, `bash`, `sh`,
or `shell` have **Run** beside **Copy code**. Clicking Run executes the saved block
exactly as shown, without another model call or approval dialog. The working
directory is this conversation's project folder. Your unsent draft stays intact.
Unlabeled, unsupported, unfinished and stopped-response blocks are copy-only.

Run uses **Settings > Agent > Allow commands**, including when the conversation
is in Chat mode. If disabled, the button opens Agent settings. Python uses the
configured **Python executable** or automatic interpreter discovery. Bash, `sh`
and `shell` blocks use an installed `bash`; Windows needs a Bash installation
such as Git Bash available on PATH. Nothing is installed automatically.

The run appears in chat with live combined stdout/stderr, process information
and its actual exit status; records survive reload. Stop cancels the process
tree. Runs are noninteractive, have a 60-second deadline and the existing
32 MiB output limit. They do not require a loaded language model.
The code is saved in the execution request; its temporary script is removed
afterward. Relative paths resolve inside the project, while Python `__file__`
refers to that temporary script, not a saved project file.

**Run is not sandboxed:** snippets can modify files, install packages or access
the network with your account's permissions. Inspect code before clicking.
Bash syntax (pipes, redirects, loops) is interpreted by Bash, without adding
`set -e` or `pipefail`; a zero exit status does not prove every pipeline step
succeeded. Shell prompt prefixes such as `$` are not stripped. Effects are not
automatically undone, and project artifact checks are not implicitly run.

More offers **Quote**, **Branch from here**, and **Save as Markdown**. Quote uses
selected text when the selection is inside that message, otherwise the whole
message; it appends to your draft. The latest chat reply also offers **Continue**.
The latest agent response offers **Continue task**, an explicit new agent run
that receives the prior execution record and inspects current files first.
It is not a replay of old tool calls or an exact mid-run checkpoint resume.

Branches copy chat history and attachment ownership, preserving generated media
when the original chat is deleted. They do not copy or rewind workspace files,
restart jobs, or undo side effects. Editing/retrying a message uses plain Chat;
agent actions are never rerun implicitly.

You can send the next text message while a Chat or Agent response runs. The Send
arrow stays beside a separate Stop button. Enter sends; Shift+Enter inserts a
newline; Escape in the composer stops the active response. Follow-ups wait for
the current response and execute serially, not as live interruptions of its
instructions. Drafts stay in memory per conversation, not across app restarts.
Up/Down in the composer browse earlier user messages from the current
conversation. Down past the newest message restores the unsent draft. In a
multiline draft, Up starts browsing only from the first line; moving the caret,
selecting text, or using a modifier keeps normal text editing behavior. Browsing
does not copy old attachments into the new message.
Reading older messages does not force-scroll you back
to the latest response; the small down-arrow brings you back when ready.

![Send arrow beside Stop during a live response](app-screenshot-sending.png)

During a response, the arrow sends your next text message and the square stops
the current one. This capture shows a live local response with an unsent draft.

### Models

Open **Settings > Models**. **Library** lists local files; **Use** stops the previous
model and loads the selected one. **Import a model** accepts a local GGUF path or
the native file picker. **Download a model** accepts a public Hugging Face `owner/repository`.
Browse metadata first, then explicitly download a GGUF and optional matching
vision projector. Repository metadata resolves to an immutable revision and
supplies the expected size and SHA-256. Failed downloads remain `.partial` files;
successful files are atomically installed only after verification. Corrupt or
oversized partial downloads are quarantined as `.partial.invalid-*`, allowing a
clean retry without accepting bad weights.

The curated entries are starting points, not promises about behavior or hardware
fit. Check the model card and license. Split GGUFs must be downloaded together
outside this picker and imported locally. Downloading never switches models
silently or modifies the signed app bundle.

### Downloads

Starting a download opens **Downloads** automatically. Each card shows the
current file, file position for multi-file packages, percentage, transferred
bytes, speed, and estimated time remaining when measurable. Percentages apply
to the current file, not the combined package. Resumed bytes are excluded from
the speed calculation.

Connecting, verification, and installation have separate statuses. Unknown
progress uses an indeterminate bar, never an invented percentage. Complete is
shown only when the job succeeds. Cancel, failure messages, and expandable logs
remain on the card; polling does not collapse details or replace a focused control.
A compact progress summary stays visible when switching settings sections.
Recent dictation transcripts are in **Voice**.

### Agent

Select **Agent** and send the request. It always runs **Plan, Work, Review**
automatically, with no workflow sub-menu or per-action approval prompt.
Plan inspects context, Work performs the requested actions, and Review reads and
checks the results. Plan and Review cannot write files or run commands.
Work must make a real workspace tool call; a checklist alone is not execution.
Review automatically reads back changed files
and checks them against the completed writes before producing its summary.
Choose a workspace in settings, or leave it empty for a private per-conversation
folder. Older saved custom-agent workflows are ignored.

The model uses actual llama.cpp function calls. Available file tools list, read,
search, write, and perform exact-text edits inside the selected workspace.
`read_file` supports bounded line ranges with explicit continuation metadata.
`edit_file` requires a prior read, rejects stale content and ambiguous matches,
and changes only the requested text. `update_plan` tracks up to eight tasks,
with at most one in progress. **Requested writes apply
automatically**, so use a workspace where the agent may edit files. Hidden paths
and escaping symlinks are rejected. Diffs remain in the activity log; the app
checks for concurrent file changes and saves previous text in `agent-backups/`.
There are no delete tools.

**Allow commands** is on by default, making the argv-based command tool available
during Work without a confirmation dialog. Turn it off in **Settings > Agent**
to disable execution. Existing saved opt-outs are preserved.
**Commands are not sandboxed:** they can access your account's files and network
beyond the workspace. The default deadline is 60 seconds; an Agent tool call can
request up to 600 seconds. Output remains bounded.
They run in the background, with no terminal window or interactive input.
Each command shows its actual argv and captured combined stdout/stderr directly
in the response. Details contains its folder, exit code, process ID, and duration.
Output is bounded and marked when earlier text is omitted. Failed, cancelled,
missing-executable, and interrupted outcomes stay distinct. Old runs expose saved
Activity output but do not invent exit codes or process IDs.

Command executables must exist on the machine. The frozen Mac backend is not a
general-purpose Python CLI; use an installed Python executable for Python scripts.
Windows includes `python/python.exe`, but does not register it as `python3`.
The dedicated `run_python` tool selects the source/Windows interpreter automatically,
or finds an installed interpreter for a frozen Mac build. Override it in
**Settings > Agent > Tools > Python executable**. It runs existing project `.py`
files with literal arguments, unbuffered output and no bytecode cache.
It never installs Python or packages silently. A missing interpreter is an explicit
error, not a claimed execution. Project file previews also have **Run Python**:
an explicit, authenticated action using the same command setting and process runner,
without calling the model. Direct runs save command evidence and checkpoints.

The fresh-install run budget is **256 model turns** shared across the three stages.
Choose a larger integer in **Settings > Agent > Turn budget**, or **0 for unlimited**.
There is no longer a 32-turn maximum. Values use JavaScript's safe integer range
(up to 9,007,199,254,740,991); zero removes the overall turn-count stop entirely.
Existing saved budgets remain unchanged on upgrade. Context compaction keeps
model requests bounded, but long runs still consume time, memory and disk.
Repeated-call/error guards, artifact repair limits and command timeouts remain.
Stop cancels further work; already completed
file edits remain, with backups for replaced content. An app restart marks
unfinished jobs interrupted; it never silently replays actions.

The response shows Plan/Work/Review progress, turn/tool counts, and elapsed time.
Task lists and individual tool details stay collapsed until opened. Project
context and file-change records stay in the background; browse files from the
top-right Project panel. Polling preserves details and keyboard focus. **Verified** means
the application read a file back and matched the completed write, not that tests
or semantic correctness were proved. Project > Settings provides the folder path.

Ordinary tool errors are returned to the model for correction up to three times;
a fourth stops the run. A missing required Work tool call gets one corrective
turn. Corrections count toward the same overall turn limit. Disallowed tools,
repeated-call loops, cancellation, and read-back mismatches still stop work.
Failed commands may have side effects; there is no automatic command replay.

### Expanded Local Toolkit

The original tools remain available. `discover_tools` loads additional schemas
only when needed, avoiding a large tool menu in every model request:

| Category | Tools |
| --- | --- |
| Execution | `run_python`, `run_command`, `get_environment`, `run_checks` |
| Project | `find_files`, `file_info`, `read_files`, `retrieve_context`, `search_history`, `list_symbols`, `diff_files`, `make_directory`, `copy_file` |
| Data | `inspect_data`, `validate_artifact` |
| Workflows | `load_workflow` |

Project retrieval ranks filenames and text snippets locally, with content hashes
and line numbers. It scans at most 1,000 files and 8 MiB of text, excluding hidden
files, links, dependencies and build directories. It is lexical retrieval, not
embeddings. Python symbol inspection uses the backend's AST parser without
executing the file; it is not a full language server. Copies are text-only and
require a new destination. JSON/CSV inspection returns bounded samples and counts.
History search returns matching saved message excerpts from this conversation only.

Workflow recipes cover Python scripts, data processing, test repairs and static
websites. They provide short steps, not autonomous installation, browser access,
or preapproved commands. Plan/Review remain inspection-only; discovery cannot
enable execution or bypass stage restrictions. Chat receives the extra project,
data and recipe tools but still cannot execute commands.

**Context management** reserves room for responses and tool schemas, then
extractively compacts older turns and completed tool exchanges when needed.
Trusted system instructions, the current request and its attachments, and the
newest tool exchange are preserved. Tool calls/results are kept paired.
Saved history is never rewritten. Compaction statistics and excerpts are saved
in response metadata; they use conservative token estimates, not tokenizer
measurements. Oversized current requests fail explicitly rather than silently
truncating the user's input. Search history or reread files for omitted details.

### Projects, Checks, And Follow-Ups

The file icon at the top right opens **Project** for the current chat.
Every chat has its own saved folder setting, instructions, checks, queue, and
checkpoints. The default is `workspaces/<chat-id>/` inside app data. Existing
agent chats retain their previous folder. The global Agent folder setting is
the default for new projects; changing it does not retarget existing ones.
Branches get a fresh private project folder and keep historical reference
snapshots, but never copy, roll back, or replay workspace changes. Deleting a
chat removes its metadata, not its project files.

Chat and Agent share the same persistent project across follow-up queries.
The first query initializes `src/` (code), `documents/` (notes), and `outputs/`
(generated deliverables) in the app-owned folder. Existing files are not moved
or overwritten, and custom folders keep their existing layout. The compact
Project panel contains one file browser, with Changes, Add files and Settings collapsed.
The full folder path is inside Settings, not repeated in the chat or file list.
**Show in Finder** reveals the browsed folder on Mac; **Open in Explorer** opens
it on Windows. Linux uses its file manager. This works in source web runs and
desktop packages, does not enable Agent commands, and accepts only directories
inside the saved project. Missing folders leave Settings available for repair.

Both modes receive a fresh project outline and recent changed-file paths for
each request. Chat can list, read, search, write, and edit UTF-8 text files
without switching to Agent. It streams normal replies and automatically executes
file tools only when the model calls them. For example: "Create
documents/plan.md", then "Read that plan and add a testing section."
Existing files must be read before Chat replaces them. Focused edits, backups,
workspace restrictions, concurrent-change checks, and read-back remain in effect.
Recognized explicit file instructions (such as "Create notes.md" or "use
edit_file") require tool execution until a write succeeds. A text-only completion
gets one corrective attempt, then an explicit failure rather than a claimed save.
This conservative English syntax check does not replace understanding the request
or guarantee that every requested detail was implemented.

Each response records its originating request, workspace, and actual changes in
the background. Chat does not display automatic project labels, file-result cards,
or file-tool activity panels. Agent progress and command output remain visible.
A text claim or code block alone is not a saved file. Queued Chat
uses the same file tools. Chat is bounded to eight model turns, 24 tool calls,
and three recoverable tool errors; incomplete streamed calls are never executed.
Project file tools accept UTF-8 text regardless of file length. Individual
read results and file references remain bounded to fit the model context;
large files should be inspected in ranges.
Use a tool-capable local model. Chat cannot run scripts or shell commands;
use Agent with Allow commands enabled for execution. Stop retains completed writes.

**Changes** shows recorded text-tool diffs and per-file Undo. Undo restores the
file's pre-response contents, or removes an unchanged file created by that response.
Original bytes and the undone version are retained in backups. Hash mismatches,
missing/corrupt backups and workspace changes block restoration. External edits
are never deliberately overwritten to force an undo. Interrupted restores have
durable recovery receipts. This is not whole-project rollback: commands, directories,
media, manual imports, and other external side effects are not undone. Older releases'
change records without backup pointers are not retroactively undoable.

**Settings > Memory** holds up to 4,000 characters of user-maintained project facts.
Memory is shared by chats using the same canonical folder and included in future
requests. It is separate from instructions and transient context summaries;
the model does not silently modify it. Optimistic version checks prevent an old
editor from overwriting newer memory. A branch's fresh private folder has separate
memory. Clearing the field and saving removes its contents.
Deleting a chat does not clear shared folder memory.

**Files** browses directories, previews text, creates folders/files, and imports
text files. Native apps can choose an existing folder. Hidden paths, traversal,
and escaping links remain excluded. Use `@src/main.py`, `@src/main.py:10-40`, or
`@"notes with spaces.txt:1-20"` in Chat or Agent. Typing `@` suggests files in the
current path. References are captured when a message is submitted, with a
content digest and line range; later edits cannot change saved context.
Editing a message captures its edited references from the source project into
the new branch; the original message and its snapshots remain unchanged.
Limit: eight references, 400 lines and 24,000 characters per reference.

**Checks** accepts up to four named argv arrays, without an implicit shell.
Detect suggests known npm scripts and Python unittest commands; it does not
execute or save them. Review the commands, save, and enable **Allow commands**
in Settings > Agent. Run checks executes them directly. With **Run before Review**
enabled, the agent runs saved checks before finishing Work and can repair its
implementation within a maximum of three check-suite attempts and the existing
model-turn budget. Check definitions are not changed by the agent.

**Expected outputs**, collapsed within Checks, accepts up to eight fixed rules:

```json
[
  {"path": "outputs/report.csv", "kind": "csv", "columns": ["name", "value"]},
  {"path": "outputs/summary.json", "kind": "json", "keys": ["total"]},
  {"path": "documents/notes.txt", "kind": "text", "contains": ["Results"]}
]
```

These checks need no command permission. They verify actual text, Python syntax,
JSON keys or CSV columns/row widths and save the tested content hashes. Changed
`.py`, `.json` and `.csv` files also receive automatic format checks. Chat and Agent
can repair failed output checks twice within their normal turn budget; the third
failure stops completion. Ordinary questions and inspection-only requests do not
trigger unrelated output repairs. Direct Python runs also verify configured outputs.
No model-facing tool is provided for rewriting the configured requirements.
This is not protection against arbitrary unsandboxed code. Last results appear in
Project > Checks and become stale after file changes. Python syntax uses the
backend interpreter's grammar; it is not proof of execution or semantic correctness.
Explicit English file-write requests require a recorded write in Agent as well
as Chat; recognized direct Python execution requests require a successful matching
command record. These conservative guards are not general intent classifiers.

Pass/fail comes from real exit codes, not model claims. Input hashes detect
changes during or after checks; stale or incomplete input evidence is explicit.
Known runner output reporting zero tests is unresolved, not a passing suite.
The hash inventory excludes hidden paths, dependency/build folders, and Python
caches; it is bounded at 1,000 files/directories and 32 MiB. Larger or changing
inputs produce an unresolved freshness result rather than a fabricated pass.
Configured project-check commands use the 60-second command deadline. General
Agent `run_command` and `run_python` calls can explicitly request up to 600 seconds.
All remain unsandboxed and noninteractive.

While a response runs, type a follow-up and click the **Send arrow** or press Enter.
Text-only Chat and Agent follow-ups run serially in the backend, including when
the browser window is closed but the server remains running. Project > Queue
allows editing, pausing, resuming, and removing waiting messages. Stop, a failed
run/check, or restart pauses remaining items. An interrupted dispatch is marked
interrupted, never automatically retried. Up to 20 active follow-ups are allowed.
Queued `@file` references are captured at dispatch so they see preceding changes.

**Checkpoints** retain the most recent 30 bounded state records per chat,
including stages, tasks, checks, commands, file hashes, and pending action intent.
Continue from checkpoint starts a new run, compares current files, and requires
inspection before edits. It is not file rollback or exact instruction replay.
If the checkpoint captured an uncertain command/check, commands are disabled in
that continuation; inspect the result before explicitly requesting a fresh run.

The sidebar search matches chat titles and saved message text, with snippets and
navigation to a matching message. It does not search file contents.

### Images And Video

The chat model understands images but does not generate them. Generation uses
separate models in a local ComfyUI process:

1. In **Settings > Media**, choose **Install**, or configure an existing
   ComfyUI folder, its Python executable, and loopback address.
2. Download SDXL base (about 7 GB) for images, or the Wan 2.1 1.3B FP16 bundle
   (about 14.5 GB including its text encoder and VAE) for video.
3. Select Image or Video beside the composer and describe the result. If
   ComfyUI is not running, the request starts an already-installed engine,
   waits up to two minutes for it to connect, then checks the available models.
   An existing local ComfyUI is reused. No engine, weights, or dependencies
   are installed or downloaded by submitting a prompt.
4. A single installed image checkpoint is chosen automatically when no image
   model was selected. For multiple checkpoints, choose one under Settings >
   Media. The Start and Refresh buttons remain available for manual setup;
   Start now reports Connected when ready without requiring a separate Refresh.

On Mac, setup may use Homebrew to install Python 3.12. On Windows, install a
normal per-user Python 3.12, 3.13, or 3.14 from python.org, or configure an existing
ComfyUI installation. Python 3.12 is the recommended optional-engine choice;
the app's embedded Python is not used for pip installs.
Setup installs ComfyUI dependencies in a separate app-owned virtual environment.
The resolved official ComfyUI commit
is recorded in `offline-ai-revision.txt`. Setup is never triggered at app startup.
Model weights are verified against Hugging Face metadata. Video uses FP16 weights
to avoid depending on FP8 support on Apple Silicon. The built-in video graph
requires current ComfyUI `CreateVideo` and `SaveVideo` nodes.

Image presets support standard SD 1.x/SDXL checkpoints. The video preset is for
Wan 2.1 text-to-video, not arbitrary diffusion architectures. Other models can use
an explicitly supplied ComfyUI API-format JSON workflow in advanced settings.
Only explicit scalar placeholders are replaced: `{{prompt}}`, `{{negative}}`,
`{{seed}}`, `{{width}}`, `{{height}}`, `{{steps}}`. Custom nodes run in your trusted
ComfyUI installation; they are not sandboxed by this app.

The options menu holds dimensions, steps, seed, negative prompt, and video frames.
One GPU task runs at a time; media generation unloads the chat model only after
ComfyUI is reachable and the chosen workflow passes local model validation.
Missing resources or startup failures retain the chat model and appear in the
job error; an exited managed engine includes its recent `media-engine.log` output.
Cancel during startup stops only a process launched for that request, not an
existing external engine.
Reload chat afterward. A job has a 30-minute deadline. Results are saved locally,
shown in the conversation, and downloadable. Videos are real MP4 output, not a
slideshow or placeholder. Image-to-image, video editing, audio output, and training
are not part of these built-in presets.

Built-in workflow/API parameters are validated before submission:

| Parameter | Default | Accepted Range |
| --- | --- | --- |
| Image dimensions | 512 x 512 | Each dimension 256-1536, divisible by 64 |
| Video dimensions | 512 x 320 | Each dimension 256-832, divisible by 64 |
| Steps | 20 | Integer 1-60 |
| Seed | Random when omitted | Integer 0 through `2^53 - 1` |
| Video frames | 33 | 9-81, with `frames % 4 == 1`; the UI offers a subset |
| Video FPS | 16 | Integer 8-30 in the API |
| Negative prompt | Empty | Up to 8,000 characters |

UI presets can be narrower than these API limits. A seed alone does not guarantee
identical output across different models, engine versions, hardware or workflows.
Start with small dimensions and short clips to check the installation before
attempting larger jobs.

For custom workflows, export **API-format JSON** from ComfyUI, not canvas/editor
JSON. Placeholders must occupy an entire scalar value: `"{{prompt}}"` is replaced,
but `"prefix {{prompt}}"` is not interpolated. Width, height, seed and steps
placeholders become numeric values. There are no built-in `{{frames}}` or
`{{fps}}` placeholders. Required custom nodes and models must already be installed
in the trusted ComfyUI environment.

### Dictation

The microphone button fills the draft; it never sends automatically. The native
Mac app requests Microphone and Speech Recognition permission and requires
**on-device English recognition**. It does not fall back to Apple's cloud service.
If the local language assets are unavailable, the app reports that limitation.

Browser and Windows dictation use microphone PCM capture and a local
`whisper-cli` process. The explicit setup button downloads the verified Whisper
base.en model; on Mac it also installs whisper.cpp through Homebrew if needed.
Windows includes whisper-cli. Allow microphone access in the browser and OS
privacy settings. Linux source users must install whisper.cpp and configure its
executable/model paths themselves. Recordings are limited to two minutes, converted to
16 kHz mono WAV, and removed after transcription. Transcripts can be retrieved
from **Settings > Voice**. No raw audio is retained in the chat database.

### Reference

The supplied `locally-uncensored-master.zip` (SHA-256
`d556ed0776011130ae9628c7a853e9341ac12ad95adeb4736f798c90d70bdb1a`)
was used as a feature reference. It identifies Locally Uncensored as AGPL-3.0-only.
These integrations are project-specific Python, plain JavaScript, and Swift
implementations, not a React/Tauri transplant or a disguised copy of its UI.
See `native/licenses/Feature-References.md`. Computer control, MCP, web agents,
cloud inference, and the reference project's full studio are not included.

## Upload Limits

- Up to **8 files per message**, with **no application file-size cap**.
- Text: no decoded character cap per file, with UTF-8, UTF-16,
  UTF-32, or Windows-1252 encoding. Common BOM-less UTF-16 exports are recognized.
  Convert other encodings to UTF-8 first.
- Images: PNG, JPEG, WebP, GIF, and browser-decodable BMP/AVIF. They are normalized
  locally to JPEG at up to **1,568 px** on the longest edge. Animation uses the
  first frame, transparency is flattened onto white, and original image metadata
  is not forwarded. HEIC should be exported as JPEG first. SVG is treated as text.
- PDFs are parsed locally by bundled PDFium. Embedded text keeps page markers;
  sparse/image-only pages are rendered locally and read by the loaded vision
  model. Cite the filename and page number in your prompt. Scanned text can be
  misread, so check important values against the original.
  Selection is limited to 20 pages and eight scanned pages at once, with no
  file-byte, extracted-text, or rendered-image-byte cap. Encrypted, damaged, or
  unsupported PDFs still fail explicitly. The upload API accepts `page_start` and
  `page_end` for an explicit page range. No online OCR service is used.
- JSON, CSV, TSV, Markdown, source code, HTML, XML, logs and other readable
  text files upload with their original contents. Text encoding is detected
  from content rather than extension; JSON/CSV uploads are not silently
  truncated or reformatted.
- XLS/XLSX (including XLSM), DOCX, PPTX, ODT, ODS and EPUB are extracted
  locally into labeled text for chat and Agent context. XLS/XLSX cells include
  sheet names and coordinates; XLSX formulas show their cached values where
  available. Legacy XLS formulas expose stored results, not the formula
  expression. Spreadsheet formatting, embedded images/charts, slide imagery,
  tracked edits and ebook CSS are not interpreted. Macros are never run.
  Image-only document pages need a screenshot or PDF for vision.
  Damaged/encrypted files, generic ZIP archives and other binary formats are
  rejected explicitly. Highly expansive document parts are also refused.
- Attachments and saved file references enter the conversation context; uploading
  does not create a searchable vector database or automatically add a project file.
  Older history/tool exchanges may be extractively compacted for inference,
  while stored history is preserved. Project retrieval is a separate lexical tool.
  The default window is **32,768 tokens**, including images and reserved answer
  space. A current request that still cannot fit fails explicitly, even after
  the file was uploaded. Uploads and Project imports use JSON/base64 and keep
  decoded data in local storage; practical sizes depend on available RAM, disk,
  browser capabilities, PDF processing time, and model context. Split large
  inputs, choose smaller file references, or increase context and reload.

Enter sends a message; Shift+Enter inserts a newline.
Cmd/Ctrl+Shift+O starts a new conversation.
Pending unsent drafts are kept only in the current window's memory.

## Practical Workflows

These are suggested requests, not guarantees that every model will follow every
instruction. Verify saved files and execution evidence. Prefer one bounded change
per request when the model struggles with a large task.

### Create And Run A Python Program

Use Agent when the task includes execution:

```text
Create src/report.py using only the Python standard library.
It should write outputs/report.json with {"status": "ok", "count": 3}.
Run src/report.py using run_python.
Read the generated JSON and report the actual exit code.
Do not install packages or modify unrelated files.
```

For deterministic output expectations, save this rule in
**Project > Checks > Expected outputs**, then save the check configuration:

```json
[
  {
    "path": "outputs/report.json",
    "kind": "json",
    "keys": ["status", "count"],
    "contains": ["\"status\": \"ok\""]
  }
]
```

`keys` checks top-level key presence, not their values or types. `contains` is an
exact text test: compact JSON without spaces would not match this particular
substring. Use a real subprocess check for semantic assertions:

```json
[
  {
    "name": "Report values",
    "argv": [
      "python3",
      "-c",
      "import json; from pathlib import Path; d=json.loads(Path('outputs/report.json').read_text()); assert d['status']=='ok' and d['count']==3"
    ]
  }
]
```

That argv example requires a `python3` command on PATH. For portable or custom
environments, use the actual interpreter's full path in the check. The dedicated
`run_python` tool handles interpreter discovery; generic check argv arrays do not
automatically translate `python3` into the embedded Windows Python.

### Use An Interpreter With Additional Packages

The app does not install dependencies just because a script imports them.
Create and manage a normal Python environment yourself, then put its executable
in **Settings > Agent > Tools > Python executable**. Typical paths end in
`bin/python` on macOS/Linux or `Scripts/python.exe` on Windows.

To see the executable used by a terminal's interpreter:

```bash
python3 -c "import sys; print(sys.executable)"
```

Do not enter a shell command such as `python3 -m ...` into the executable field.
It accepts a path. Do not modify the Windows app's embedded Python with pip; use
a separate environment for dependency-heavy scripts.

### Inspect A CSV Without Running Code

Create/import `documents/counts.csv` in Project with this content:

```csv
name,value
one,1
two,2
three,3
```

Then ask Chat or Agent:

```text
Use discover_tools with category data, then inspect_data on
documents/counts.csv. Report the number of data records excluding the header.
Do not change any files.
```

Relevant CSV result fields are explicit:

```json
{
  "rows": 3,
  "data_rows": 3,
  "header_rows": 1,
  "total_rows": 4,
  "rows_include_header": false
}
```

`rows` is a compatibility alias for `data_rows`. Do not subtract the header again.
Counts refer to parsed CSV records, not physical text lines: a quoted field can
contain a newline. `inspect_data` also returns columns, a bounded sample and an
inconsistent-row count. For a strict width/header check, use `validate_artifact`
or a saved expected-output rule.

### Make A Focused Code Change

```text
Read @src/config.py:1-80 and then reread the current file with read_file.
Change only TIMEOUT = 5 to TIMEOUT = 10 using edit_file.
Preserve comments, other settings and unrelated files.
Run the configured checks and report any failures.
```

The `@` reference is a saved context snapshot, not permission to overwrite a
newer file. A current tool read establishes the edit baseline. If an external
editor changes the file, reread it and reconsider the edit rather than forcing
an overwrite.

### Work With A Long Document

1. Attach a text file or PDF and ask a bounded question with page/section references.
2. For scans, ask the model to flag uncertain or illegible text instead of guessing.
3. For a project text file, reference a relevant range such as `@documents/notes.md:20-90`.
4. Break follow-up work into sections when the current input cannot fit context.
5. Check quotations and important numbers against the original document.

The PDF upload UI does not offer a page-range picker. Split a large document
before uploading, or use the upload API's `page_start`/`page_end` fields.

### Queue A Follow-Up And Recover After A Stop

While a Chat or Agent response is running, type the next request and click the
Send arrow or press Enter. Stop remains available beside Send.
For example, follow a code-generation request with:

```text
Inspect the files produced by the previous request.
Summarize what changed and identify any unverified behavior.
Do not rerun commands or modify files.
```

Queue entries are text-only and dispatch serially. Stop/failure pauses remaining
entries; it does not delete them or automatically replay interrupted work. Inspect
Project > Queue and the saved result before choosing Resume.

For Agent recovery, use **Continue task** or an appropriate checkpoint. These
start fresh runs against current files. If the old command's completion is
uncertain, inspect its side effects before explicitly requesting another run.

### Use Memory Without Mixing It With Instructions

Project instructions describe how to work, for example:

```text
Prefer standard-library Python. Preserve public function signatures.
Keep generated reports in outputs/.
```

Memory records stable facts, for example:

```text
Input CSV columns are customer_id, amount and currency.
The reporting currency is USD.
The entrypoint is src/report.py.
```

Keep memory short and current. It is not automatically learned, a secret store,
or a verified representation of the filesystem. Do not store credentials there:
its contents are included in model context for chats using that folder.

## Tool Reference

Tools are native model function calls, not slash commands or text macros. Typing
a tool name in chat asks the model to use it; it does not directly invoke an API.
The fixed catalogue contains **23 tools**.

**Permissions:** `R` means inspection; `W` means workspace mutation; `X` means
subprocess execution; `P` means checklist progress. Agent Plan/Review allow
inspection and checklist updates, not mutations or commands. Chat does not expose
checklist or command tools. Tools loaded through discovery retain these rules.

### Core Tools

| Tool | Permission / Chat? | Main Arguments | Result And Important Limits |
| --- | --- | --- | --- |
| `list_files` | R / Yes | `path` | Lists up to 200 entries; hidden entries and symlinks excluded |
| `read_file` | R / Yes | `path`, optional `start_line`, `line_count` | Default 200 lines; maximum 400 lines/24,000 characters; reports `next_line` |
| `search_files` | R / Yes | `query` | Case-insensitive literal search, not regex; 1-200 characters, up to 80 matches |
| `write_file` | W / Yes | `path`, `content` | Saves UTF-8 text immediately; up to 100,000 characters; backs up replacements |
| `edit_file` | W / Yes | `path`, `old_text`, `new_text`, optional `replace_all` | Requires a prior tool read; exact unique match unless replacing all |
| `update_plan` | P / No | `tasks` | 1-8 items with `pending`, `in_progress`, `complete`; at most one in progress |
| `run_command` | X / No | `argv`, optional `cwd`, `timeout` | 1-40 literal arguments; relative project cwd; default 60 seconds, maximum 600 |
| `run_python` | X / No | `path`, optional `args`, `timeout` | Existing project `.py` file; up to 32 arguments; interpreter selection described above |
| `run_checks` | X / No | No arguments | Runs configured checks; only offered when checks and command permission are available |
| `get_environment` | R / Yes | No arguments | Reports discovered Python/Node/Git paths and permission state; does not run version probes |
| `discover_tools` | R / Yes | `category` | Loads `project`, `data`, or `workflows` schemas for the current run only |

`read_file` and `read_files` establish the read baseline used by `edit_file`.
Metadata, search results, a UI preview or an old `@file` snapshot are not a
substitute for that tool read. Chat also requires a read before replacing an
existing file with `write_file`.

### Discovered Tools

| Tool | Group / Permission | Arguments | Behavior |
| --- | --- | --- | --- |
| `find_files` | project / R | `pattern` | Relative glob, e.g. `**/*.py`; up to 100 results |
| `file_info` | project / R | `path` | Existence, size, directory flag; text digest/line count when readable |
| `read_files` | project / R | `paths` | 1-5 files, up to 60 lines per excerpt; oversized excerpts direct you to `read_file` |
| `retrieve_context` | project / R | `query` | Local lexical ranking; query up to 300 characters, up to eight matching files with snippets |
| `search_history` | project / R | `query` | Up to eight matching saved message excerpts from this chat; not attachment-body or global chat search |
| `list_symbols` | project / R | `path` | Python functions/classes/imports with line locations; up to 100 symbols and 50 imports; no execution |
| `diff_files` | project / R | `left`, `right` | Text diff, capped at 16,000 characters with a truncation flag |
| `make_directory` | project / W | `path` | Creates a relative folder; directory creation is not covered by file undo |
| `copy_file` | project / W | `source`, `destination` | UTF-8 text copy to a new destination; never intentionally replaces an existing target |
| `inspect_data` | data / R | `path` | `.json` structure or `.csv` metadata/counts and a bounded sample |
| `validate_artifact` | data / R | `path`, `kind`, optional `contains`, `keys`, `columns` | Actual text/Python/JSON/CSV validation with tested content digest |
| `load_workflow` | workflows / R | `name` | Returns `python`, `data`, `fix_tests`, or `website` guidance; no actions execute just by loading it |

All discovered tools are available to Chat when their category is loaded, but
there are no command tools in those categories. In Agent, `make_directory` and
`copy_file` are still Work-only.

Glob/retrieval traversal is bounded to 1,000 files, 1,000 visited directories and
a depth of 12. It excludes hidden paths, symlinks/junction directories,
`node_modules`, `venv`, `__pycache__`, `dist` and `build`. Literal `search_files`
has its own bounded traversal and does not share exactly the same exclusions.
A `limited` or `truncated` result is not a complete project inventory.

### Tool-Call Examples

These JSON objects illustrate model tool arguments. They are not standalone HTTP
endpoints and should not be sent to a guessed `/api/tools` route.

```json
{"path": "src/report.py", "start_line": 1, "line_count": 80}
```

```json
{"path": "src/report.py", "old_text": "LIMIT = 10", "new_text": "LIMIT = 20"}
```

```json
{"path": "src/report.py", "args": ["--format", "json"], "timeout": 120}
```

```json
{"argv": ["python3", "-m", "unittest", "discover", "-s", "tests"], "cwd": ".", "timeout": 120}
```

The objects above correspond to `read_file`, `edit_file`, `run_python`, and
`run_command`, respectively. There is no implicit shell: `"a && b"` in an argv
element is literal text unless a shell executable is explicitly invoked.
Avoid interactive programs; stdin is closed and no terminal window is opened.

### What The Evidence Means

| Evidence | What It Establishes | What It Does Not Establish |
| --- | --- | --- |
| Successful write plus read-back | A file matched the completed text write when checked | Correct behavior of the program |
| Command PID, output and exit code | A local process was launched and its recorded outcome | Absence of side effects or comprehensive test coverage |
| Passing Python format check | The backend Python parser accepted the syntax | Compatibility with every other Python version |
| Passing JSON/CSV output rule | The configured format/keys/columns/text checks passed | Arbitrary semantic correctness |
| Passing configured subprocess check | The command returned success with complete, unchanged inventoried inputs | That the selected checks are sufficient |
| Checkpoint | Saved progress/evidence and file hashes | Filesystem rollback or exact replay |
| Undo receipt | A recorded text change was restored or reconciled | Reversal of commands, media, folders or other external effects |

Text-tool/reference digests are generally computed from decoded text, which can
normalize line endings. Release archive/file checksums and undo's raw-byte
integrity records have different purposes. Do not assume a text digest must
equal a raw `shasum` of a CRLF file.

## Limits Reference

Limits are deliberately visible rather than silently accepting incomplete work.
They are operational bounds, not an operating-system sandbox.

| Area | Current Bound |
| --- | --- |
| User message | 100,000 characters |
| HTTP JSON request | 12 MiB except chat uploads and Project file imports, which have no application body-size cap |
| Upload count and size | Eight attachments per message; no application per-file size cap |
| Decoded text attachment | No application character cap; model context still applies |
| Project text tool read/write | No application per-file size cap; read results are ranged |
| Ranged file read/reference | At most 400 lines and 24,000 characters |
| File references per message | Eight |
| Chat tool session | Eight model turns, 24 tool calls, three recoverable tool errors |
| Agent turns | 256 by default; `0` unlimited, or an integer at least 3 across all stages |
| Tool calls in one model reply | At most eight |
| Command time | Default 60 seconds; general execution tools can request up to 600 |
| Command output | Process output capped at 32 MiB; retained display tails are bounded |
| Stored command tail | Approximately the last 24,000 bytes, decoded for display; earlier output can be omitted |
| Configured checks | Four commands; up to three automatic suite attempts |
| Expected outputs | Eight saved rules; up to two repair opportunities before final failure |
| Check input inventory | 1,000 files/directories, 32 MiB, depth 20; incomplete inventories cannot prove freshness |
| Project outline | Up to 80 entries, three directory levels, 12 recent changed paths |
| Project instructions / memory | 8,000 / 4,000 characters |
| Queue | 20 active entries across chats |
| Checkpoints | Most recent 30 per chat |
| Changes panel | Up to 60 recent matching-workspace change entries |
| PDF selection | 20 pages; at most eight scanned pages |
| PDF processing | No file-byte or extracted-data cap; 45-second worker deadline |
| Dictation recording | Two minutes |
| Media generation job | 30 minutes |

Large output should usually be written to a project file and summarized, rather
than printed endlessly into a command log. Output truncation is not permission
to infer that an unseen portion passed.

## Run From Source

These steps are for development or browser-only use, not required for packaged
Mac or Windows chat. The frontend has no JavaScript package dependencies.
PDF extraction/rendering additionally needs the pinned
`pypdfium2` package in `requirements.txt`; legacy XLS also needs `xlrd`.
The other supported office/ebook formats use Python's ZIP/XML libraries.
Newly rebuilt packaged apps include these dependencies; previously built
installers do not gain source changes automatically.
It requires Python 3.9+ and a recent `llama-server` with
Qwen3.5 multimodal support. This project was tested with Homebrew llama.cpp 1.1.1
on an Apple Silicon Mac with 48 GB of unified memory.

```bash
# macOS, if the runtime is not installed:
brew install llama.cpp

# One-time network download: about 6.4 GB in total.
python3 download_model.py

# Install local PDF support into your chosen Python environment:
python3 -m pip install -r requirements.txt

# Fully local after setup:
python3 -B app.py --open --load-model
```

The downloader resumes interrupted downloads and verifies SHA-256 before accepting
files. It pins repository revision `a713868aa6cd2df2225dee8f77d1b8b07414d742`:

| Asset | Size | Purpose |
| --- | --- | --- |
| `DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic.Q4_K_M.gguf` | 5,780,092,768 bytes | Language model |
| `DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic.mmproj-Q8_0.gguf` | 624,230,112 bytes | Vision projector |

Hashes are in `download_model.py`. Existing files that fail verification are not
overwritten. Move them aside and retry. If you already have compatible GGUF files,
set their absolute paths in **Settings > System > Runtime files**.
Clear the projector path for text-only use.

On Windows, install Python and a current official llama.cpp Windows release.
Put `llama-server.exe` and its accompanying DLLs together on `PATH`, or set the
runtime's full path in model settings. Run the commands above with `py -3` in
place of `python3`. The downloader uses `curl`, included in Windows 10/11.
The prebuilt Windows app avoids this manual runtime setup.

On Linux, install a current llama.cpp build using its upstream instructions, make
`llama-server` available on `PATH`, then run the Python commands above.
Memory usage exceeds model file size and grows with context. Reduce context if
loading fails or the system starts swapping.

## Package For macOS

Build on an Apple Silicon Mac with Python 3.9+, Apple's command-line developer
tools, a working `llama-server`, and the verified model files in `models/`.
The one-time build-tool installation is isolated under
`~/Library/Caches/Offline AI Build/venv`, not in the runtime app or project:

```bash
bash build_macos.sh --install-build-deps
```

Subsequent builds need no build-tool download:

```bash
bash build_macos.sh
# Default: dist/. Existing outputs must be moved before rebuilding.
```

Each build produces:

- `Offline AI.app`: native window, frozen Python backend, local web assets,
  a complete llama.cpp library/plugin bundle, licenses, and the GGUF weights.
- `Offline-AI-1.8.2-arm64-macOS-26.0.dmg`: drag-to-Applications disk image
  when built with `--version 1.8.2`.
- `macos-build-manifest.json`: source/model hashes, native-library inputs, architecture,
  macOS requirement, and signing status.
- `macos-SHA256SUMS.txt`: disk-image checksum.

Existing app artifacts are not overwritten automatically. Move the current
app and Mac metadata out of `dist/` or choose another `--output-dir` before
rebuilding. Temporary compiler,
freezer, and disk-image staging files stay outside the workspace.
Mac builds stage model files with APFS copy-on-write; keep model inputs and
temporary staging on the same APFS volume.
The HFS+ installer uses a controlled copy into a temporary volume, omits Finder
metadata, and verifies the copied app's signature before compression. If installer
creation fails, the validated `.app` and its manifest are still saved; the build
exits with an error rather than reporting a complete release.

Useful options:

```bash
# Only create the app, without a disk image:
bash build_macos.sh --no-dmg --output-dir dist/macos-app

# Smaller build: user selects external GGUF files in model settings:
bash build_macos.sh --without-models --output-dir dist/macos-small

# Use another compatible local llama.cpp build:
bash build_macos.sh --runtime /absolute/path/to/llama-server --output-dir dist/macos-custom
```

The build follows native-library dependencies, copies dynamically loaded ggml
plugins, rewrites their paths to bundled files, checks architecture/minimum OS,
and signs the nested code before signing the app. It also relocates ggml's
compiled plugin-directory string while preserving its byte length, then runs
inference from the bundled plugin directory. A traced device check rejects
Homebrew/developer-library dependencies before disk-image creation.
Model files must match the
pinned SHA-256 checksums. No chat database, uploads, or personal settings are
copied into the bundle. If source files change during the build, it stops rather
than producing a mixed-version app.

### Signing And Notarization

To sign with your installed Developer ID certificate:

```bash
MACOS_SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" \
  bash build_macos.sh --output-dir dist/macos-signed
```

This enables hardened-runtime signing and a secure timestamp. Submitting the
resulting disk image with `xcrun notarytool`, then stapling the accepted ticket
with `xcrun stapler`, is a separate, explicit release step requiring your Apple
developer credentials. It is not performed automatically. The current artifact
is a locally signed build, not a notarized or Mac App Store release.

### Additional Models

The current checkpoint ships inside `Contents/Resources/models/`. Explicit
external model/projector paths remain supported. Bundled defaults are resolved
again at launch, so moving the app does not leave stale default paths in settings.

`~/Library/Application Support/Offline AI/models/` stores managed GGUF downloads,
outside the signed app. The in-app library tracks imported and downloaded paths.
Optional generation and speech components use `engines/`; installing them is
separate from switching the bundled chat model.

## Package For Windows

The Windows portable release is cross-built on Mac with MinGW-w64. It uses
official Windows embedded Python and llama.cpp/whisper.cpp binaries, not a renamed
Mac executable. Pinned downloads and SHA-256 values are in
`native/windows-inputs.json`. The build requires MinGW-w64, `gh` for public GitHub
assets, the verified files in `models/`, and redistribution notices in
`~/Library/Caches/Offline AI Windows Build/`:
`llama-LICENSE.txt`, `whisper-LICENSE.txt`, `MinGW-COPYING.txt`,
`GCC-RUNTIME-EXCEPTION.txt`, and `GPL-3.0.txt`.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 native/package_windows.py
# Default: dist/. Existing outputs must be moved before rebuilding.
```

The output is a full `Offline AI/` folder, a ZIP64 portable archive, a build
manifest (`windows-build-manifest.json`), and `windows-SHA256SUMS.txt`. The builder audits x64 PE images, DLL dependencies,
input/model hashes, and ZIP integrity. These checks do not execute Windows code.
Use `Verify Windows.cmd` on Windows before treating a cross-build as runtime
verified. Authenticode signing is a separate release step.

## Privacy And Storage

The app and inference server bind only to `127.0.0.1`. The inference process is
started with `--offline`, local file paths, and a per-launch API key. App API
requests require a per-launch token; Host/Origin checks and a restrictive
Content Security Policy block cross-site access and remote page assets.

Chatting, image processing, and file reading do not need an internet connection.
Downloading dependencies/models is a separate, explicit setup step. Links in
model answers open externally only when clicked. The model has no web-browsing
tool. Enabled automatic agent commands can use the network, so treat them as
programs running with your own account, not as offline-only or sandboxed tools.

On macOS, private data is stored at:

```text
~/Library/Application Support/Offline AI/
  chats.sqlite3     Conversations, uploads, settings, jobs, transcripts, model inventory
  runtime.log       Local inference diagnostics
  app.lock          Single-instance database ownership
  models/           Optional managed chat models
  engines/          Optional ComfyUI, virtual environment, and speech models
  media/            Generated images and videos
  workspaces/       Default per-conversation agent folders
  agent-backups/    Previous contents of automatic agent file edits
  media-engine.log  Owned ComfyUI diagnostics
```

Windows uses `%LOCALAPPDATA%\Offline AI` with the same private data layout.
Linux uses `$XDG_DATA_HOME/offline-ai`, defaulting to `~/.local/share/offline-ai`.
`--data-dir /absolute/path` selects another database directory. Source runs use
the project's `models/` folder; packaged runs use bundled or managed model files.
For isolated native-app testing, `OFFLINE_AI_DATA_DIR` overrides the database
directory and uses a nonpersistent web view. `OFFLINE_AI_PORT` overrides the
native launcher's default port.

Storage is **unencrypted** and intended for a trusted personal device, not a
shared-host or remote-user service. Local processes running as you can access it.
Deleting a conversation removes its database records and attachments, but is not
forensic secure erasure of database pages, backups, or filesystem snapshots.
Its associated generation jobs and generated media are also removed. Agent
workspace files and edit backups are retained, including files in a folder you
selected. Standalone setup jobs and dictation transcripts are separate job records.
Do not expose the server through a public proxy or tunnel.

## Backup, Upgrade, And Recovery

### Make A Consistent Backup

Quit the desktop app or stop the source server before copying its data directory.
Back up the **whole directory**, including any `chats.sqlite3-wal` and
`chats.sqlite3-shm` files that remain, media, and `agent-backups`. Also copy custom
project folders separately: an absolute folder selected in Project settings is
not moved into the app's data directory.

The application bundle is not your conversation backup. Bundled model weights
can be restored from a verified release; your conversations and project files
cannot. Backups contain unencrypted prompts, attachments, command output and
settings. Store them on trusted encrypted storage.

### Upgrade Without Resetting Preferences

1. Stop active responses and commands, then quit the app.
2. Make the backup described above.
3. Replace the application or extract the new Windows folder separately.
4. Start the new version using the same data directory.
5. Verify your conversation list, model selection and project paths.

An upgrade does not clear history or intentionally rewrite saved choices.
Fresh defaults apply only when a setting has no saved value. An older saved
12-turn budget stays 12 until changed in Settings. Choose 256, a larger number,
or 0 for unlimited. Previously disabled commands/thinking stay disabled.
Downgrading a database to an older application is not guaranteed: restore a
pre-upgrade backup rather than assuming older code understands all new records.

### Recover An Interrupted Task

After an unexpected quit, inspect Project > Checkpoints, the actual files, and
saved command output. Interrupted jobs do not automatically replay. A pending
command may have changed files before its final result was saved; absence of
a successful exit code does not prove absence of side effects.

**Continue task** starts a new run that inspects current state, not an exact
process resume. Remaining follow-ups pause on restart or failure; review them
in Project > Queue before resuming. Project > Changes can offer individual Undo
when current bytes still match the recorded version. For command effects or
externally changed files, use your own backup or version control.
Stop is cancellation, not rollback.

## Troubleshooting

- **Model not loaded:** open settings and click **Load model**.
- **Missing runtime:** reinstall the packaged app. For source runs, install
  llama.cpp or set the executable's absolute path.
- **Model error:** open **Settings > System > Diagnostics**. A mismatched projector,
  unsupported runtime version, corrupt GGUF, or insufficient memory can prevent loading.
- **Changed model/context settings:** save, unload, then load the model.
- **Long "Thinking" phase:** disable **Reasoning mode** in model settings, or allow more response tokens.
  Reasoning consumes the same response token budget as the final answer.
- **Context too large:** start a new conversation, split the document, or increase
  the context window and reload. Saved history is retained; older model-input
  turns may be replaced with labeled extractive summaries to fit the window.
- **Interrupted response:** use **Regenerate response**. Incomplete responses are
  not sent back to the model as if they were finished answers.
- **Port occupied by another app:** use `--port 8766` in browser mode.
- **Old launcher says to stay beside app.py:** use the self-contained app from
  `dist/Offline AI.app`, not the archived source launcher.
- **Windows app requests a runtime:** install the matching offline Microsoft
  prerequisite from the extracted folder; do not move only the EXE.
- **Microphone unavailable:** allow browser/OS microphone access and verify the
  configured local recognition engine. Native Mac speech also needs on-device
  English language assets.
- **Another instance owns the data folder:** use the existing app, or select both
  a different port and a different data directory.

## Architecture And Repository Map

The browser and native windows share the same local web interface. The native
launcher starts an owned Python backend and displays its loopback URL. Python
stores records in SQLite, launches the local inference server, and mediates
tool calls. A generation lock serializes model work and protects settings and
project mutations from conflicting with a running response.

```text
Browser / WKWebView / WebView2
              |
       loopback HTTP + SSE
              |
        Python application
         /      |       \
     SQLite   tools   llama-server
                |
       files and child processes
```

| Path | Responsibility |
| --- | --- |
| `app.py` | HTTP routing, settings, storage, Chat streaming and generation coordination |
| `app_paths.py` | Platform data and packaged-resource locations |
| `local_agent.py` | Plan/Work/Review, workspace tools and Chat tool sessions |
| `local_toolkit.py` | Expanded tools, Python runner and data/output validation |
| `local_context.py` | Input estimation and extractive compaction |
| `local_projects.py` | Projects, references, checks, follow-ups and checkpoints |
| `local_changes.py` | File-change previews, backups and conflict-aware undo |
| `local_jobs.py` | Persistent jobs, cancellation and command evidence |
| `local_documents.py` | Local PDF parsing and rendered page attachments |
| `local_formats.py` | Local workbook, office document and EPUB text extraction |
| `local_media.py`, `local_engines.py` | Optional media workflows, engines and speech |
| `model_library.py`, `download_model.py` | Model inventory, downloads and hash verification |
| `platform_support.py` | Platform-specific process and file-browser helpers |
| `web/` | Shared HTML/CSS, chat, jobs and Project controls |
| `native/` | Native launchers, packaging, notices and package verification |
| `tests/` | Isolated Python, frontend, browser and opt-in real-model tests |
| `dist/` | Versioned bundles, installers, manifests and verification reports |
| `release-validation/` | Saved evidence for earlier source feature milestones |

There is no frontend framework build step or application npm dependency tree.
The backend uses the standard library plus PDFium's Python package and xlrd
for legacy XLS workbooks.
Optional engines and packaging/test tools have separate dependencies.

## Local API Reference

This is an internal loopback API, not a hosted multi-user API or a versioned
compatibility promise. `/api/bootstrap` supplies the per-launch token; send it
as `X-Local-Token` on protected requests. Do not log it or expose the server
externally. Bootstrap also includes private local paths and settings.

Below, `{chat}` and `{job}` mean identifiers returned by the API. JSON requests
have a 12 MiB limit except file uploads and Project imports, which have no
application body-size cap. Invalid input normally returns 400, authentication failures
403, missing records 404, and conflicting active work 409. Background acceptance
returns 202 and is not proof of successful completion.

| Method and path | Purpose |
| --- | --- |
| `GET /api/bootstrap` | Settings, platform, token and feature metadata |
| `GET /api/status`, `/api/logs` | Model state and bounded inference log |
| `POST /api/settings` | Validate and save recognized settings while idle |
| `POST /api/model/start`, `/api/model/stop` | Load/unload configured local model |
| `GET /api/models` | Registered and bundled models |
| `POST /api/models/browse` | Explicit online repository lookup |
| `POST /api/models/download`, `/api/models/import`, `/api/models/select` | Download, register or activate a model |
| `GET /api/chats?q=...`, `POST /api/chats` | Search/list or create conversations |
| `GET /api/chats/{chat}`, `DELETE /api/chats/{chat}` | Read or delete a conversation |
| `POST /api/chats/{chat}/stream` | Stream a Chat response using SSE |
| `POST /api/chats/{chat}/uploads` | Attach supported content |
| `POST /api/chats/{chat}/jobs` | Start an Agent, image or video job |
| `POST /api/chats/{chat}/branch` | Branch history without replaying actions |
| `GET /api/chats/{chat}/project`, `POST` same path | Read/save project configuration |
| `POST /api/chats/{chat}/files`, `/reference` | List a directory or snapshot a file range |
| `POST /api/chats/{chat}/folder`, `/project-file` | Create a folder or new text file |
| `POST /api/chats/{chat}/open-folder` | Reveal a project directory in Finder/Explorer |
| `POST /api/chats/{chat}/memory` | Save folder memory with an optimistic version |
| `POST /api/chats/{chat}/check-suggestions`, `/checks` | Suggest or execute configured checks |
| `POST /api/chats/{chat}/change-preview`, `/undo-file` | Inspect or undo a recorded file change |
| `POST /api/chats/{chat}/run-python` | Execute an existing project Python file |
| `POST /api/chats/{chat}/run-code` | Run a completed saved assistant code block using `message_id` and zero-based `block_index` |
| `POST /api/chats/{chat}/queue` | Persist a text follow-up with a request identifier |
| `POST /api/chats/{chat}/queue/{entry}` | Edit, pause, cancel or resume a follow-up |
| `GET /api/jobs`, `/api/jobs/{job}` | Job summaries and detailed evidence |
| `POST /api/jobs/{job}/cancel`, `/api/cancel` | Stop work; completed effects remain |
| `GET /api/media/catalog` | Optional local media capabilities |
| `POST /api/engines/install`, `/api/media/start`, `/api/media/stop` | Explicit engine setup and lifecycle |
| `POST /api/voice/transcribe` | Submit audio for local transcription |
| `GET /assets/{asset}` | Authenticated media, including byte-range playback |
| `POST /api/shutdown` | Stop an owned desktop backend only |

Consult `app.py` and its HTTP tests for exact payloads. Shortened paths in a
table row use the same prefix as that row's first path. Never blindly retry a
mutation after a connection error: it may already have changed a file or started
a command. Follow-ups use request identifiers to avoid duplicate enqueueing.
No API call grants a sandbox to generated code.

## Tests

Code-block execution is covered by `tests/test_chat_files.py`,
`tests/test_frontend.cjs` and `tests/code_scenarios.cjs`. HTTP and browser tests
execute real isolated Python/Bash processes, verify workspace writes and saved
output, and cover failures, cancellation, permissions and unsupported blocks.
The browser suite uses explicit assistant-message fixtures, not model inference.

Expanded tools, Python subprocesses, discovery permissions, artifact repair,
context preservation, memory concurrency and undo are covered by
`tests/test_tool_expansion.py`, `tests/test_context_management.py` and
`tests/test_chat_files.py`. Live tests additionally exercise dedicated Python
execution, discovered CSV tools and memory after long-history compaction.
Browser scenarios cover direct Python execution, persisted advanced settings,
diffs, conflicting external edits and undo without new chat panels.
Initial source results are preserved in [Expanded toolkit validation](release-validation/toolkit/README.md).
Current packaged results and limitations are in the [distribution record](dist/README.md).

Projects, references, queue ordering/recovery, real checks, checkpoints, chat
search, and PDF text/scan understanding are covered by `tests/test_projects.py`,
`tests/project_scenarios.cjs`, and the expanded live-model tests. Current evidence
is in [Project workflow validation](release-validation/projects/README.md).
Shared Chat/Agent file execution and per-query project context are covered in
[Chat file workflow validation](release-validation/chat-files/README.md).

Command execution evidence, legacy output display, and prior-run continuation
are covered in [Command output validation](release-validation/command-output/README.md).
The subprocess tests execute isolated Python scripts and check output, side
effects, exit status, cancellation, timeouts, missing tools, and saved history.
Browser fixtures test presentation only; live model and package tests separately
verify actual Python tool calls.

Collapsed sidebar alignment, its persistent background, and desktop/narrow
drawer behavior are covered in [Sidebar rail validation](release-validation/sidebar-rail/README.md).

Chat actions, safe branching, in-flight drafts, scrolling, agent progress, and
continuation are covered by `tests/chat_scenarios.cjs`. It uses a local fixture
server, not a model or normal app storage. Backend tests cover branch ownership,
targeted edits, stale-read protection, and bounded recovery. Opt-in model tests
also exercise real `edit_file` and `update_plan` calls. Current results are in
[Chat and agent validation](release-validation/chat-agent/README.md).

Settings navigation, download states, cancellation, editing, keyboard access,
the footer, and narrow layouts are covered in `tests/settings_scenarios.cjs`.
Transfer states in that browser test use explicit fixtures, not large real
downloads. Backend tests separately check byte counters, resume-aware speed,
verification, paired model/projector progress, and summary API fields. Results
are in [Settings validation](release-validation/settings-redesign/README.md).

The automatic-agent checks cover fixed stage order, writes and enabled commands
without approval, backups, cancellation, workspace boundaries, and legacy
settings. Earlier results are in the
[agent validation report](release-validation/agent-automatic/README.md).
The [historical 1.2 report](release-validation/README.md) records earlier media,
speech, and platform verification; its approval-based agent tests describe that
older release, not current behavior.

Deterministic tests need no model or network:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
node --test tests/test_frontend.cjs
node --check web/app.js
node --check web/features.js
```

Opt-in tests run the real downloaded model, use temporary databases, start an
isolated loopback server, and clean up their processes:

```bash
RUN_LIVE_MODEL_TESTS=1 PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

These cover multi-turn memory, text-file extraction, real image understanding,
cancellation/regeneration, explicit context-overflow errors, real agent file reads,
and automatic writes followed by review with no approval exchange. The deterministic
suite also covers encoding, limits, history persistence, interrupted sessions,
attachment ownership, SSE parsing, local access controls, database locking,
download verification/resume, job state, workspace boundaries, media graph and
transport contracts, audio validation, and generated-video byte ranges.
Unit protocol tests use explicit fixtures. Separately, real ComfyUI SDXL
512x512/20-step image generation, Wan 512x320/33-frame/20-step H.264 video generation,
and local Whisper transcription have passed in isolated storage on this Mac.
Reports are in `release-validation/optional-*.json`. The real Chromium test in
`tests/browser_scenarios.cjs` exercises layout, automatic agent writes/backups, cancellation, reload,
and prerecorded microphone input. It needs Playwright and the fixture/model paths
specified by `OFFLINE_AI_PLAYWRIGHT`, `OFFLINE_AI_SPEECH_FIXTURE`, and
`OFFLINE_AI_WHISPER_MODEL`; it never records the physical microphone.

Physical microphone permission dialogs, live native speech, native Windows
execution, and exhaustive high-resolution/long-video tests remain unverified.

Verify the full packaged artifact, not just a source checkout:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_package.py \
  "dist/Offline AI.app" --report dist/macos-package-verification.json \
  --dmg dist/Offline-AI-1.8.2-arm64-macOS-26.0.dmg
```

Add `--optional-data-dir "/absolute/path/to/isolated/optional-test-data"` to
exercise the frozen backend with an existing ComfyUI/Whisper validation setup.
It reuses those engine/model paths but creates fresh temporary chats; it does not
install packages or use the normal app database.

The verifier clones the app into a temporary directory outside the project,
removes Homebrew from `PATH`, uses a temporary home/database, checks the signature
and native dependencies, exercises real text/file/image inference, verifies
dynamic library loading, and opens/closes the native window. Its temporary chats
are cleaned up; the normal user's chat database is not used. It needs the full
model-inclusive build and macOS UI-automation permission for the window check.

Check the Windows bundle without executing it:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 native/verify_windows.py \
  "dist/Offline AI" --static-only --report dist/windows-package-verification.json
```

The current release coverage summary is `dist/README.md`. Checksums and
platform-specific verification reports stay in `dist/`.

## FAQ And Current Limitations

**Does offline mean commands cannot use the internet?** No. Inference and built-in
file tools are local. Enabled processes run with your account's permissions and
can access the network. Disable commands or use a separately managed isolated
environment when that is required.

**Is there a content filter?** The default system prompt is empty and the app adds
no moderation filter. The model still has learned behavior and may refuse,
misunderstand or produce incorrect output.

**Does a larger turn budget guarantee success?** No. It removes premature budget
stops, not reasoning errors. Define concrete checks, inspect outputs, and stop
unproductive work. Unlimited mode retains error/repeat guards and does not
promise unlimited computer resources.

**Can a follow-up interrupt the current task?** No. It waits for serial dispatch.
Use Stop to interrupt, then inspect completed effects. Busy follow-ups are
text-only; attachments and image/video submission require idle generation.

**Can I undo everything?** No. Undo covers individual file-tool changes whose
current bytes match the recorded version. Commands, imports, directories,
external effects and generated media are not automatically rolled back.

**Are memory and history the same?** No. Memory is a short user-edited note shared
by canonical project folder. History belongs to a conversation. Branching does
not snapshot workspace files. Deleting a chat does not clear shared memory.

**Can any GGUF use every feature?** No. Tool calls, reasoning syntax and vision
depend on the model/runtime. A text model does not become multimodal by attaching
an unrelated projector. Model registration is not compatibility certification.

**What is not implemented?** Multi-agent teams, LSP integration, embedding-based
retrieval, remote accounts, managed persistent background command services and
automatic semantic correctness proofs. Retrieval is bounded lexical search.
Checks prove only the conditions they actually evaluate.

**Is Windows fully tested?** Builds are statically checked on this Mac. Native
Windows launch, drivers, microphone permissions and hardware performance require
a Windows host and are not claimed as verified. Optional media quality and
physical microphone behavior are separate from core Chat/Agent regression tests.
