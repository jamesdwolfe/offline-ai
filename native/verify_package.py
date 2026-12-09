#!/usr/bin/env python3
"""Relocate a built app and test its bundled runtime with temporary private data."""
import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from native.macos_bundle import audit_bundle, run
from app_paths import data_directory


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha256(path):
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(port, path, body=None, token=""):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        connection.request("GET" if body is None else "POST", path,
                           None if body is None else json.dumps(body),
                           {"Content-Type": "application/json", "X-Local-Token": token})
        response = connection.getresponse()
        raw = response.read()
        require(response.status in (200, 201, 202),
                f"{'GET' if body is None else 'POST'} {path}: HTTP {response.status}: {raw.decode(errors='replace')}")
        if response.headers.get("Content-Type", "").startswith("text/event-stream"):
            packets = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith(b"data: ")]
            final = next((item["message"] for item in packets if item["type"] == "done"), None)
            require(final and final["state"] == "complete", f"Generation failed: {final}")
            return final
        return json.loads(raw) if path.startswith("/api/") else raw.decode()
    finally:
        connection.close()


def wait_ready(port, process, log):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        require(process.poll() is None, "Packaged process exited: " + log.read_text(errors="replace")[-5000:])
        try:
            bootstrap = request(port, "/api/bootstrap")
            status = request(port, "/api/status", token=bootstrap["token"])
            if status["state"] == "ready":
                return bootstrap, status
            if status["state"] == "error":
                detail = request(port, "/api/logs", token=bootstrap["token"])["log"]
                raise RuntimeError("The bundled model failed to load:\n" + detail)
        except (OSError, http.client.HTTPException):
            pass
        threading.Event().wait(0.25)
    raise RuntimeError("Timed out waiting for the bundled model.")


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise RuntimeError("Packaged process did not shut down gracefully.")


def wait_job(port, token, job):
    deadline = time.monotonic() + 240
    while job["state"] not in ("complete", "error", "cancelled", "interrupted", "approval"):
        require(time.monotonic() < deadline, "Packaged project job timed out.")
        threading.Event().wait(0.2)
        job = request(port, f"/api/jobs/{job['id']}", token=token)
    require(job["state"] == "complete", f"Packaged project job failed: {job}")
    return job


def red_png():
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)
    pixels = (b"\x00" + b"\xf5\x12\x12" * 192) * 192
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 192, 192, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def verify_optional(port, token, directory, report):
    require(directory.resolve() != data_directory().resolve(), "Optional test inputs must use isolated storage.")
    with sqlite3.connect((directory / "chats.sqlite3").as_uri() + "?mode=ro", uri=True) as db:
        settings = json.loads(db.execute("SELECT data FROM settings WHERE id=1").fetchone()[0])
    keys = ("comfy_directory", "comfy_python", "image_checkpoint", "video_model",
            "video_clip", "video_vae", "whisper_path", "whisper_model_path")
    media_port = free_port()
    request(port, "/api/settings", {**{key: settings[key] for key in keys},
                                   "comfy_url": f"http://127.0.0.1:{media_port}"}, token)
    request(port, "/api/media/start", {}, token)
    try:
        deadline = time.monotonic() + 120
        while True:
            try:
                request(port, "/api/media/catalog", token=token)
                break
            except RuntimeError:
                require(time.monotonic() < deadline, "Packaged optional engine did not start.")
                threading.Event().wait(0.5)
        report["checks"]["frozen_backend_starts_optional_engine"] = "pass"

        def wait_job(job):
            deadline = time.monotonic() + 300
            while job["state"] not in ("complete", "error", "cancelled", "interrupted"):
                require(time.monotonic() < deadline, "Packaged optional job timed out.")
                threading.Event().wait(0.25)
                job = request(port, f"/api/jobs/{job['id']}", token=token)
            require(job["state"] == "complete", f"Packaged optional job failed: {job}")
            return job

        for kind in ("image", "video"):
            chat = request(port, "/api/chats", {}, token)["id"]
            job = request(port, f"/api/chats/{chat}/jobs",
                          {"kind": kind, "content": "Clouds moving across a blue sky.",
                           "width": 256, "height": 256, "steps": 4, "frames": 9, "seed": 84}, token)
            job = wait_job(job)
            require(job.get("assets"), "Packaged media job returned no file.")
            asset = job["assets"][0]
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            try:
                connection.request("GET", asset["url"], headers={"Cookie": f"offline_ai_session={token}"})
                response = connection.getresponse()
                content = response.read()
                require(response.status == 200 and len(content) == asset["size"],
                        "Packaged generated media download failed.")
                require(content.startswith(b"\x89PNG\r\n\x1a\n") if kind == "image" else b"ftyp" in content[:32],
                        "Packaged generated media had the wrong format.")
            finally:
                connection.close()
            report["checks"]["frozen_backend_" + kind + "_inference_and_download"] = "pass"
        audio = base64.b64encode((directory / "speech-fixture.wav").read_bytes()).decode()
        transcript = wait_job(request(port, "/api/voice/transcribe", {"data": audio}, token))["content"]
        require("speech test" in transcript.lower(), "Packaged Whisper returned an unexpected transcript.")
        report["checks"]["frozen_backend_local_whisper"] = "pass"
    finally:
        request(port, "/api/media/stop", {}, token)
    with socket.socket() as sock:
        require(sock.connect_ex(("127.0.0.1", media_port)) != 0, "Packaged app left the media engine running.")
    report["checks"]["frozen_backend_optional_engine_shutdown"] = "pass"


def verify(bundle, report, optional_directory=None):
    manifest_path = bundle / "Contents" / "Resources" / "build-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(manifest["models_included"], "The full inference test requires bundled model files.")
    report["build_manifest_sha256"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    report["minimum_macos"] = manifest["minimum_macos"]
    for name, checksum in manifest["source_sha256"].items():
        require(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == checksum,
                f"Source changed since this package was built: {name}")
    for model in manifest["models"]:
        path = bundle / "Contents" / "Resources" / "models" / model["filename"]
        require(path.stat().st_size == model["size"] and sha256(path) == model["sha256"],
                f"Packaged model failed verification: {model['filename']}")
    report["checks"]["packaged_model_checksums"] = "pass"
    require(not list(bundle.rglob("chats.sqlite3*")), "A private chat database was included in the package.")
    report["checks"]["no_private_database_in_bundle"] = "pass"
    with (bundle / "Contents" / "Info.plist").open("rb") as source:
        metadata = plistlib.load(source)
    require(metadata.get("NSMicrophoneUsageDescription") and metadata.get("NSSpeechRecognitionUsageDescription"),
            "Native dictation privacy declarations are missing.")
    report["checks"]["native_dictation_privacy_declarations"] = "pass"
    report["not_exercised"] = ["Physical microphone permissions and live speech recognition",
                              "Optional component installation from the packaged app"]
    if optional_directory is None:
        report["not_exercised"].append("Real ComfyUI image/video and Whisper inference from the packaged app")

    with tempfile.TemporaryDirectory(prefix="offline-ai-relocation-") as directory:
        work = Path(directory).resolve()
        relocated = work / "Relocated App" / "Offline AI.app"
        relocated.parent.mkdir()
        run(["/bin/cp", "-cR", bundle, relocated])
        run(["codesign", "--verify", "--deep", "--strict", relocated])
        images, _ = audit_bundle(relocated)
        report["macho_images_audited"] = len(images)
        report["checks"]["relocated_signature_and_dependencies"] = "pass"
        home = work / "empty-home"
        home.mkdir()
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("PYTHON", "_PYI", "DYLD_", "LLAMA_", "GGML_"))}
        env.update(PATH="/usr/bin:/bin", HOME=str(home), DYLD_PRINT_LIBRARIES="1")

        backend = relocated / "Contents" / "Helpers" / "OfflineAIServer.app" / "Contents" / "MacOS" / "offline-ai-server"
        port = free_port()
        data = work / "backend-data"
        log_path = work / "backend.log"
        with log_path.open("wb") as log:
            process = subprocess.Popen([str(backend), "--port", str(port), "--data-dir", str(data), "--load-model"],
                                       cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                bootstrap, status = wait_ready(port, process, log_path)
                require(bootstrap.get("packaged") is True, "The app is not using its frozen backend.")
                for key in ("model_path", "projector_path"):
                    require(relocated in Path(bootstrap["settings"][key]).parents, f"{key} points outside the bundle.")
                require(status["vision"], "The bundled vision projector is not loaded.")
                token = bootstrap["token"]
                require(bootstrap["settings"]["agent_commands"] is True and bootstrap["settings"]["thinking"] is True,
                        "Fresh packaged settings did not enable commands and thinking.")
                report["checks"]["packaged_command_and_thinking_defaults"] = "pass"
                require(bootstrap["settings"]["agent_steps"] == 256,
                        "Fresh packaged Agent budget must be 256 turns.")
                request(port, "/api/settings", {"agent_steps": 0}, token)
                require(request(port, "/api/bootstrap")["settings"]["agent_steps"] == 0,
                        "Packaged settings did not retain unlimited turns.")
                request(port, "/api/settings", {"agent_steps": 256}, token)
                report["checks"]["packaged_long_and_unlimited_turn_settings"] = "pass"
                request(port, "/api/settings", {"temperature": 0, "max_tokens": 1024}, token)
                thinking_chat = request(port, "/api/chats", {}, token)["id"]
                thinking = request(port, f"/api/chats/{thinking_chat}/stream", {
                    "content": "What is 17 multiplied by 19? Give only the number in your final answer."}, token)
                require("323" in thinking["content"] and thinking.get("reasoning", "").strip(),
                        "The packaged model did not provide a thinking-enabled answer.")
                report["thinking_evidence"] = {"answer": thinking["content"],
                                               "reasoning_characters": len(thinking["reasoning"]),
                                               "metrics": thinking["metrics"]}
                report["checks"]["packaged_thinking_chat_inference"] = "pass"
                # These small-budget smoke tests explicitly opt out of reasoning.
                request(port, "/api/settings", {"temperature": 0, "max_tokens": 128, "thinking": False}, token)
                html = request(port, "/")
                require('id="prompt"' in html and 'id="mode"' in html, "Packaged interface assets are missing.")
                require('id="settings-button"' in html and 'href="#i-settings"' in html,
                        "The packaged bottom-left Settings control is missing.")
                require('id="sidebar-rail"' in html, "The packaged collapsed sidebar rail is missing.")
                require('data-settings-tab="downloads"' in html and 'id="download-overview-progress"' in html,
                        "The packaged settings sections and download overview are missing.")
                require('id="message-editor"' in html and 'id="jump-latest"' in html,
                        "The packaged message editor or navigation control is missing.")
                require('id="workflow"' not in html and 'id="approval-panel"' not in html,
                        "The packaged agent still shows workflow or approval controls.")
                require(bootstrap.get("agent_stages") == ["Plan", "Work", "Review"],
                        "The packaged agent does not use the fixed three-stage flow.")
                require("color-scheme: light" in request(port, "/style.css"), "Packaged stylesheet is missing.")
                require("const features" in request(port, "/features.js"), "Packaged feature controls are missing.")
                report["checks"]["bundled_web_assets_and_model_paths"] = "pass"

                chat = request(port, "/api/chats", {}, token)["id"]
                reply = request(port, f"/api/chats/{chat}/stream",
                                {"content": "Reply with only the text PACKAGED-OK."}, token)
                require("PACKAGED-OK" in reply["content"], f"Unexpected text response: {reply['content']}")
                report["checks"]["text_inference"] = "pass"
                for name, content, prompt, expected in [
                    ("notes.custom", b"The reference code is MAPLE-528.",
                     "What is the reference code in the attached file? Reply with only the code.", "MAPLE-528"),
                    ("vision.png", red_png(),
                     "What is the predominant color in this image? Reply with one word.", "red"),
                ]:
                    attachment = request(port, f"/api/chats/{chat}/uploads",
                                         {"name": name, "data": base64.b64encode(content).decode()}, token)
                    reply = request(port, f"/api/chats/{chat}/stream",
                                    {"content": prompt, "attachment_ids": [attachment["id"]]}, token)
                    require(expected.lower() in reply["content"].lower(), f"Unexpected {name} response: {reply['content']}")
                report["checks"]["text_file_understanding"] = "pass"
                report["checks"]["vision_inference"] = "pass"
                require(len(request(port, f"/api/chats/{chat}", token=token)["messages"]) == 6,
                        "Conversation history was not saved.")
                report["checks"]["conversation_persistence"] = "pass"
                original = request(port, f"/api/chats/{chat}", token=token)
                branch = request(port, f"/api/chats/{chat}/branch", {
                    "message_id": original["messages"][2]["id"],
                    "content": "What reference code is in the attached file? Reply with only that code.",
                }, token)
                require(len(branch["messages"]) == 3 and branch["messages"][-1]["attachments"],
                        "The packaged edit did not preserve its attachment or branch point.")
                reply = request(port, f"/api/chats/{branch['id']}/stream",
                                {"respond_to": branch["messages"][-1]["id"]}, token)
                require("MAPLE-528" in reply["content"], "The packaged branch lost its attached context.")
                require(request(port, f"/api/chats/{chat}", token=token) == original,
                        "Branching changed the original conversation.")
                report["checks"]["packaged_non_destructive_edit_and_attachment_inference"] = "pass"
                models = request(port, "/api/models", token=token)
                require(any(model["selected"] and model["available"] for model in models), "Packaged model library is empty.")
                report["checks"]["packaged_model_library"] = "pass"

                # Tool workflows use the shipped thinking mode and normal reply budget.
                request(port, "/api/settings", {"thinking": True, "max_tokens": 4096}, token)
                report["tool_model_settings"] = {"thinking": True, "max_tokens": 4096,
                                                 "temperature": 0, "model_wait_seconds": 240}
                agent_chat = request(port, "/api/chats", {}, token)["id"]
                workspace = data / "workspaces" / agent_chat
                workspace.mkdir(parents=True)
                (workspace / "note.txt").write_text("The reference code is PACKED-539.")
                job = request(port, f"/api/chats/{agent_chat}/jobs",
                              {"kind": "agent", "content": "Use read_file to read note.txt. Return its reference code."}, token)
                deadline = time.monotonic() + 240
                while job["state"] not in ("complete", "error", "cancelled", "interrupted", "approval"):
                    require(time.monotonic() < deadline, "Packaged agent timed out.")
                    threading.Event().wait(0.2)
                    job = request(port, f"/api/jobs/{job['id']}", token=token)
                require(job["state"] == "complete" and "PACKED-539" in job.get("content", ""),
                        f"Packaged agent failed: {job}")
                require(any(step["title"] == "read_file completed" for step in job["steps"]),
                        "The packaged agent did not actually use its file tool.")
                require([step["title"] for step in job["steps"] if step["title"] in ("Plan", "Work", "Review")]
                        == ["Plan", "Work", "Review"], "The packaged agent skipped a required stage.")
                report["checks"]["packaged_agent_tool_call"] = "pass"
                job = request(port, f"/api/chats/{agent_chat}/jobs", {
                    "kind": "agent", "content": "Create result.txt containing exactly PACKAGED-AUTOMATIC. "
                    "Read it back to verify the contents."}, token)
                deadline = time.monotonic() + 240
                while job["state"] not in ("complete", "error", "cancelled", "interrupted", "approval"):
                    require(time.monotonic() < deadline, "Packaged automatic agent write timed out.")
                    threading.Event().wait(0.2)
                    job = request(port, f"/api/jobs/{job['id']}", token=token)
                require(job["state"] == "complete", f"Packaged automatic write failed: {job}")
                require((workspace / "result.txt").read_text().strip() == "PACKAGED-AUTOMATIC",
                        "The packaged agent did not apply the requested write.")
                require([step["title"] for step in job["steps"] if step["title"] in ("Plan", "Work", "Review")]
                        == ["Plan", "Work", "Review"], "The automatic write skipped a required stage.")
                require(any(step["title"] == "write_file completed" for step in job["steps"])
                        and "result.txt" in job.get("verified_files", []),
                        "The packaged agent did not write and inspect the result.")
                report["checks"]["packaged_automatic_agent_write_and_review"] = "pass"
                saved_agent = request(port, f"/api/chats/{agent_chat}", token=token)["messages"][-1]
                require(saved_agent.get("job_kind") == "agent" and saved_agent.get("phase") == "Review"
                        and saved_agent.get("changes", [{}])[0].get("verified"),
                        "The packaged agent did not persist its stage and verified change summary.")
                report["checks"]["packaged_agent_progress_persistence"] = "pass"
                request(port, "/api/settings", {"agent_commands": True}, token)
                command_chat = request(port, "/api/chats", {}, token)["id"]
                command_workspace = data / "workspaces" / command_chat
                command_workspace.mkdir(parents=True)
                (command_workspace / "hello.py").write_text(
                    "from pathlib import Path\nPath('executed.txt').write_text('PACKAGED-PYTHON')\nprint('Hello, World!')\n")
                argv = [sys.executable, "hello.py"]
                job = request(port, f"/api/chats/{command_chat}/jobs", {
                    "kind": "agent", "content": "Run the existing hello.py using run_command with exactly this argv: "
                    + json.dumps(argv) + ". Do not rewrite the script. Report its actual output and exit code."}, token)
                deadline = time.monotonic() + 240
                while job["state"] not in ("complete", "error", "cancelled", "interrupted", "approval"):
                    require(time.monotonic() < deadline, "Packaged Python command timed out.")
                    threading.Event().wait(0.2)
                    job = request(port, f"/api/jobs/{job['id']}", token=token)
                require(job["state"] == "complete", f"Packaged Python command failed: {job}")
                command = next((item for item in job.get("commands", []) if item["argv"] == argv), None)
                require(command and command["state"] == "complete" and command["exit_code"] == 0
                        and command["pid"] > 0 and command["output"] == "Hello, World!\n"
                        and command["cwd"] == str(command_workspace),
                        f"The packaged command has no matching successful execution evidence: {job}")
                require((command_workspace / "executed.txt").read_text() == "PACKAGED-PYTHON",
                        "The packaged Python script did not produce its side effect.")
                saved = request(port, f"/api/chats/{command_chat}", token=token)["messages"][-1]
                require(saved.get("commands") == job["commands"], "Packaged command evidence was not saved.")
                report["checks"]["packaged_python_execution_and_persisted_evidence"] = "pass"
                report["command_evidence"] = command
                report["command_runtime_note"] = "The test uses the host Python interpreter explicitly; the Mac app does not bundle a general-purpose Python CLI."
                require("command-output" in request(port, "/features.js")
                        and ".command-output" in request(port, "/style.css"),
                        "The packaged command-output UI is missing.")
                report["checks"]["packaged_command_output_assets"] = "pass"
                request(port, f"/api/chats/{command_chat}/project", {"checks": [{"name": "Marker", "argv": [
                    sys.executable, "-c", "from pathlib import Path; assert Path('executed.txt').read_text() == 'PACKAGED-PYTHON'"]}]}, token)
                checked = wait_job(port, token, request(port, f"/api/chats/{command_chat}/checks", {}, token))
                require(checked["checks"][0]["state"] == "passed" and checked["checks"][0]["exit_code"] == 0,
                        "Packaged project check did not actually pass.")
                project = request(port, f"/api/chats/{command_chat}/project", token=token)
                require(project["checkpoints"], "No packaged checkpoint was saved.")
                report["checks"]["packaged_project_checks_and_checkpoint"] = "pass"
                (command_workspace / "data.py").write_text(
                    "import json\nfrom pathlib import Path\n"
                    "Path('outputs/payload.json').write_text(json.dumps({'code':'PACKAGED-TOOLS'}))\n"
                    "print('PACKAGED-TOOLS')\n")
                request(port, "/api/settings", {"agent_python": sys.executable}, token)
                request(port, f"/api/chats/{command_chat}/project", {"artifacts": [{
                    "path": "outputs/payload.json", "kind": "json", "keys": ["code"], "contains": ["PACKAGED-TOOLS"]}]}, token)
                direct = wait_job(port, token, request(port, f"/api/chats/{command_chat}/run-python",
                                                       {"path": "data.py"}, token))
                require(direct["commands"][0]["exit_code"] == 0
                        and direct["commands"][0]["output"] == "PACKAGED-TOOLS\n"
                        and direct["artifact_checks"][0]["state"] == "passed"
                        and json.loads((command_workspace / "outputs/payload.json").read_text())["code"] == "PACKAGED-TOOLS",
                        "The packaged Python runner or expected-output validation failed.")
                report["checks"]["packaged_dedicated_python_and_output_validation"] = "pass"
                reference_chat = request(port, "/api/chats", {}, token)["id"]
                request(port, f"/api/chats/{reference_chat}/project-file",
                        {"path": "docs/reference.txt", "content": "The project key is PROJECT-628."}, token)
                reply = request(port, f"/api/chats/{reference_chat}/stream",
                                {"content": "What is the project key in @docs/reference.txt? Reply only with the key."}, token)
                require("PROJECT-628" in reply["content"], "Packaged file references did not reach the model.")
                reference_message = request(port, f"/api/chats/{reference_chat}", token=token)["messages"][0]
                require(reference_message["references"][0]["sha256"], "File reference snapshot has no digest.")
                report["checks"]["packaged_project_reference_inference"] = "pass"
                file_chat = request(port, "/api/chats", {}, token)["id"]
                created = request(port, f"/api/chats/{file_chat}/stream", {"content":
                    "Use write_file to create documents/plan.txt containing exactly PACKAGED-CHAT. "
                    "Create the real file, not a code block."}, token)
                file_workspace = data / "workspaces" / file_chat
                target = file_workspace / "documents" / "plan.txt"
                require(target.read_text().strip() == "PACKAGED-CHAT"
                        and created["changes"][0]["verified"], "Packaged Chat did not create and verify the file.")
                edited = request(port, f"/api/chats/{file_chat}/stream", {"content":
                    "Read documents/plan.txt, then use edit_file to replace PACKAGED-CHAT with PACKAGED-EDIT. "
                    "Modify the actual file."}, token)
                report["chat_file_evidence"] = {"created": created, "edited": edited,
                                              "current_file": target.read_text()}
                require(target.read_text().strip() == "PACKAGED-EDIT"
                        and edited["changes"][0]["action"] == "modified" and edited["changes"][0]["verified"],
                        "Packaged Chat did not edit and verify the existing file.")
                project = request(port, f"/api/chats/{file_chat}/project", token=token)
                require({"src/", "documents/", "outputs/", "documents/plan.txt"}.issubset(project["structure"]["tree"]),
                        "The packaged project structure is incomplete.")
                projects_script = request(port, "/projects.js")
                require('id="project-reveal"' in html and "open-folder" in projects_script
                        and 'id="project-context"' not in html and "project-results" not in projects_script,
                        "Packaged Project panel does not match the background-only context UI.")
                report["checks"]["packaged_compact_project_panel_assets"] = "pass"
                report["checks"]["packaged_chat_file_create_edit_and_layout"] = "pass"
                require(all(f'id="{name}"' in html for name in
                            ("project-changes", "project-memory", "project-artifacts", "run-project-python")),
                        "The packaged toolkit controls are missing.")
                (file_workspace / "documents/table.csv").write_text("name,value\none,1\ntwo,2\nthree,3\n")
                inspected = request(port, f"/api/chats/{file_chat}/stream", {"content":
                    "Use discover_tools with category data, then inspect_data on documents/table.csv. "
                    "How many data rows are there excluding the header? Reply with the count."}, token)
                report["data_tool_evidence"] = inspected
                inspection = next((s for s in inspected.get("steps", []) if s["title"] == "inspect_data completed"), None)
                require(inspection,
                        "The packaged model did not discover and execute the CSV tool.")
                counts = json.loads(inspection["detail"])["data"]
                require(counts["data_rows"] == 3 and counts["total_rows"] == 4 and counts["rows_include_header"] is False,
                        "Packaged CSV counts did not distinguish data records from the header.")
                require("3" in inspected["content"],
                        "The model misreported the CSV data-row count: " + inspected["content"])
                report["checks"]["packaged_discovered_data_tool"] = "pass"
                request(port, f"/api/chats/{file_chat}/memory",
                        {"content": "The project key is BUNDLE-MEMORY-864.", "sha256": project["memory"]["sha256"]}, token)
                remembered = request(port, f"/api/chats/{file_chat}/stream", {"content":
                    "What is the exact project key in the user-maintained project memory? Return only the key."}, token)
                require("BUNDLE-MEMORY-864" in remembered["content"], "Packaged project memory did not reach inference.")
                report["checks"]["packaged_project_memory_inference"] = "pass"
                change = {"message_id": edited["id"], "path": "documents/plan.txt"}
                preview = request(port, f"/api/chats/{file_chat}/change-preview", change, token)
                require(not preview["conflict"] and "PACKAGED-EDIT" in preview["diff"],
                        "The packaged saved-change diff was unavailable.")
                request(port, f"/api/chats/{file_chat}/undo-file", change, token)
                require(target.read_text().strip() == "PACKAGED-CHAT", "Packaged undo did not restore the original file.")
                restored = request(port, f"/api/chats/{file_chat}/project", token=token)
                require(any(c["message_id"] == edited["id"] and c["undo_state"] == "complete"
                            for c in restored["changes"]), "The packaged undo receipt was not persisted.")
                report["checks"]["packaged_diff_and_persistent_undo"] = "pass"
                queued = request(port, f"/api/chats/{reference_chat}/queue",
                                 {"kind": "chat", "content": "Use write_file to create outputs/queued.txt containing exactly "
                                  "QUEUED-FILE. After actually saving it, reply with only QUEUED-LOCAL."}, token)
                deadline = time.monotonic() + 240
                while True:
                    queue = request(port, f"/api/chats/{reference_chat}/project", token=token)["queue"]
                    item = next(item for item in queue if item["id"] == queued["id"])
                    if item["state"] in ("complete", "error", "interrupted", "paused"):
                        break
                    require(time.monotonic() < deadline, "Packaged queue timed out.")
                    threading.Event().wait(0.2)
                require(item["state"] == "complete", f"Packaged queued follow-up failed: {item}")
                require("QUEUED-LOCAL" in request(port, f"/api/chats/{reference_chat}", token=token)["messages"][-1]["content"],
                        "Queued reply did not persist.")
                report["checks"]["packaged_queued_followup"] = "pass"
                require((data / "workspaces" / reference_chat / "outputs" / "queued.txt").read_text().strip() == "QUEUED-FILE",
                        "Packaged queued Chat did not write its requested file.")
                report["checks"]["packaged_queued_file_write"] = "pass"
                request(port, "/api/settings", {"thinking": False, "max_tokens": 512}, token)
                sys.path.insert(0, str(ROOT / "tests"))
                from test_projects import pdf_fixture
                for name, raw, prompt, expected in [
                    ("document.pdf", pdf_fixture(), "What is the reference code on page 1? Only give the code.", "PDF-384"),
                    ("scan.pdf", pdf_fixture(scanned=True, scan_text="SCAN742"),
                     "Read the seven letters and digits printed on this scanned page. Reply only with the code.", "SCAN742"),
                ]:
                    pdf_chat = request(port, "/api/chats", {}, token)["id"]
                    uploaded = request(port, f"/api/chats/{pdf_chat}/uploads",
                                       {"name": name, "data": base64.b64encode(raw).decode()}, token)
                    require(uploaded["kind"] == "pdf" and uploaded["page_info"][0]["page"] == 1,
                            "The packaged PDF parser lost page identity.")
                    reply = request(port, f"/api/chats/{pdf_chat}/stream",
                                    {"content": prompt, "attachment_ids": [uploaded["id"]]}, token)
                    require(expected in reply["content"].replace(" ", "").upper(), f"Packaged PDF understanding failed: {reply}")
                report["checks"]["packaged_pdf_text_and_scanned_code"] = "pass"
                request(port, "/api/settings", {"agent_commands": False}, token)
                if optional_directory is not None:
                    verify_optional(port, token, optional_directory, report)
                    request(port, "/api/model/start", {}, token)
                    wait_ready(port, process, log_path)
                    report["checks"]["chat_model_reload_after_media"] = "pass"
            finally:
                stop(process)

        logs = log_path.read_text(errors="replace") + (data / "runtime.log").read_text(errors="replace")
        loaded = [line for line in logs.splitlines() if re.match(r"dyld\[\d+\]:", line)]
        require(loaded, "Dynamic-library load tracing produced no evidence.")
        forbidden = [line for line in loaded if "/opt/homebrew/" in line or "/Library/Developer/" in line]
        require(not forbidden, "External libraries were loaded:\n" + "\n".join(forbidden))
        require(any("libggml-metal.so" in line and str(relocated) in line for line in loaded),
                "The bundled Metal plugin was not loaded.")
        report["checks"]["no_homebrew_or_developer_runtime_libraries"] = "pass"
        report["checks"]["bundled_metal_plugin"] = "pass"
        report["checks"]["backend_shutdown"] = "pass"

        native_port = free_port()
        native_log = work / "native.log"
        native_env = {**env, "OFFLINE_AI_DATA_DIR": str(work / "native-data"), "OFFLINE_AI_PORT": str(native_port)}
        with native_log.open("wb") as log:
            native = subprocess.Popen([str(relocated / "Contents" / "MacOS" / "OfflineAI")],
                                      cwd=work, env=native_env, stdout=log, stderr=subprocess.STDOUT)
            try:
                bootstrap, _ = wait_ready(native_port, native, native_log)
                require(bootstrap.get("packaged") is True, "Native launcher did not use its packaged backend.")
                window_script = (
                    'tell application "System Events" to get name of every window of '
                    f'(first application process whose unix id is {native.pid})'
                )
                deadline = time.monotonic() + 10
                observations = []
                while True:
                    windows = subprocess.check_output(["osascript", "-e", window_script], text=True).strip()
                    observations.append(windows)
                    if "Offline AI" in windows:
                        break
                    require(native.poll() is None, "The native app exited while waiting for its window.")
                    if time.monotonic() >= deadline:
                        report["native_window_observations"] = observations
                        report["native_log_tail"] = native_log.read_text(errors="replace")[-6000:]
                        raise RuntimeError("Native app window was not visible within 10 seconds.")
                    threading.Event().wait(0.25)
                report["native_window_observations"] = observations
                report["checks"]["relocated_native_window"] = "pass"
            finally:
                stop(native)
        with socket.socket() as sock:
            require(sock.connect_ex(("127.0.0.1", native_port)) != 0, "Native app left its backend running.")
        report["checks"]["native_shutdown_cleans_up_backend"] = "pass"
    report["status"] = "pass"


def verify_disk_image(image, bundle, report):
    run(["hdiutil", "verify", image], stdout=subprocess.DEVNULL)
    mountpoint = Path(tempfile.mkdtemp(prefix="offline-ai-final-dmg-"))
    attached = False
    try:
        run(["hdiutil", "attach", image, "-readonly", "-nobrowse", "-mountpoint", mountpoint],
            stdout=subprocess.DEVNULL)
        attached = True
        mounted = mountpoint / "Offline AI.app"
        run(["codesign", "--verify", "--deep", "--strict", mounted])
        relative = Path("Contents/Resources/build-manifest.json")
        require((mounted / relative).read_bytes() == (bundle / relative).read_bytes(),
                "The DMG contains a different build from the verified app.")
        require((mountpoint / "Applications").is_symlink()
                and os.readlink(mountpoint / "Applications") == "/Applications",
                "The Applications install link is missing.")
        require((mountpoint / "Read Me.md").is_file(), "The installer instructions are missing.")
        report["checks"]["mounted_dmg_signature_and_manifest"] = "pass"
        report["checks"]["dmg_install_link_and_instructions"] = "pass"
    finally:
        if attached:
            run(["hdiutil", "detach", mountpoint], stdout=subprocess.DEVNULL)
        mountpoint.rmdir()
    report["disk_image_sha256"] = sha256(image)
    report["checks"]["compressed_dmg_integrity"] = "pass"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--optional-data-dir", type=Path, help="Reuse isolated optional-engine setup without installing anything")
    parser.add_argument("--dmg", type=Path, help="Also verify and mount the compressed disk image")
    args = parser.parse_args()
    report = {"status": "fail", "app": str(args.app.resolve()), "checks": {}}
    try:
        verify(args.app.resolve(), report, args.optional_data_dir.resolve() if args.optional_data_dir else None)
        if args.dmg:
            verify_disk_image(args.dmg.resolve(), args.app.resolve(), report)
    except Exception as error:
        report["status"] = "fail"
        report["error"] = str(error)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2), flush=True)
    if report["status"] != "pass":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
