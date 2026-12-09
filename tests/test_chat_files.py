"""Real HTTP/file operations with explicit streamed model-tool fixtures."""
import http.client
import json
from pathlib import Path
import threading
import time
from unittest.mock import patch

import app
from local_agent import ChatTools
from test_app import FakeConnection
from test_features import LocalTest


def tool_stream(name, arguments, finished=True, reason="tool_calls"):
    encoded = json.dumps(arguments)
    pieces = [
        {"index": 0, "id": "file-call", "type": "function",
         "function": {"name": name, "arguments": encoded[:len(encoded) // 2]}},
        {"index": 0, "function": {"arguments": encoded[len(encoded) // 2:]}},
    ]
    frames = [json.dumps({"choices": [{"delta": {"tool_calls": [piece]}}]}) for piece in pieces]
    frames.append(json.dumps({"choices": [{"delta": {}, "finish_reason": reason}]}))
    return FakeConnection(("".join("data: " + frame + "\n\n" for frame in frames)
                           + ("data: [DONE]\n\n" if finished else "")).encode())


def answer():
    return FakeConnection(b'data: {"choices":[{"delta":{"content":"Done."},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')


class ChatFileTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.application = app.Application(self.root / "application")
        self.application.runtime.status = lambda _: {"state": "ready", "vision": True}
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.server.app = self.application
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.chat = self.application.store.create_chat()["id"]
        self.projects = self.application.store.projects
        self.workspace = self.projects.workspace(self.chat)

    def tearDown(self):
        self.application.closing = True
        self.application.cancel()
        self.application.jobs.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        super().tearDown()

    def request(self, action, body=None, expected_status=None, auth=True):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            headers = {"Content-Type": "application/json"}
            if auth:
                headers["X-Local-Token"] = self.application.token
            connection.request("POST" if body is not None else "GET",
                               f"/api/chats/{self.chat}/{action}", json.dumps(body) if body is not None else None,
                               headers)
            response = connection.getresponse()
            raw = response.read()
            if expected_status is None:
                self.assertLess(response.status, 400, raw)
            else:
                self.assertEqual(response.status, expected_status, raw)
            return raw
        finally:
            connection.close()

    def generate(self, connections, content="Create the requested file.", **body):
        with patch.object(self.application.runtime, "connection", side_effect=connections):
            raw = self.request("stream", {"content": content, **body})
        frames = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith(b"data: ")]
        self.assertEqual(frames[-1]["type"], "done")
        return frames[-1]["message"], frames

    def test_chat_creates_verified_file_from_fragmented_tool_call(self):
        reply, frames = self.generate([tool_stream("write_file", {"path": "outputs/result.txt", "content": "CREATED"}), answer()])
        self.assertEqual(reply["state"], "complete", reply)
        self.assertEqual((self.workspace.root / "outputs/result.txt").read_text(), "CREATED")
        self.assertEqual(reply["changes"][0]["action"], "created")
        self.assertTrue(reply["changes"][0]["verified"])
        self.assertEqual(len(reply["changes"][0]["sha256"]), 64)
        saved = self.application.store.chat(self.chat)["messages"]
        self.assertEqual(reply["request_id"], saved[0]["id"])
        self.assertEqual(saved[-1]["changes"], reply["changes"])
        self.assertTrue(any(frame["type"] == "activity" for frame in frames))

    def test_chat_discovers_data_tools_and_validates_actual_json(self):
        (self.workspace.root / "data.json").write_text('{"count":3}')
        final = answer()
        reply, _ = self.generate([
            tool_stream("discover_tools", {"category": "data"}),
            tool_stream("inspect_data", {"path": "data.json"}),
            tool_stream("validate_artifact", {"path": "data.json", "kind": "json", "keys": ["count"]}),
            final,
        ], "Inspect the JSON data.")
        self.assertEqual(reply["state"], "complete", reply)
        self.assertIn("inspect_data", {t["function"]["name"] for t in final.payload["tools"]})
        self.assertNotIn("run_python", {t["function"]["name"] for t in final.payload["tools"]})

    def test_output_requirements_repair_streamed_file_before_completion(self):
        self.projects.save(self.chat, {"artifacts": [{"path": "result.json", "kind": "json", "keys": ["ok"]}]})
        reply, _ = self.generate([
            tool_stream("write_file", {"path": "result.json", "content": "{}"}), answer(),
            tool_stream("edit_file", {"path": "result.json", "old_text": "{}", "new_text": '{"ok":true}'}), answer(),
        ], "Create result.json.")
        self.assertEqual(reply["state"], "complete", reply)
        self.assertEqual(reply["artifact_checks"][0]["state"], "passed")

    def test_project_undo_is_authenticated_serialized_and_persists(self):
        reply, _ = self.generate([tool_stream("write_file", {"path": "undo.txt", "content": "CREATED"}), answer()])
        body = {"message_id": reply["id"], "path": "undo.txt"}
        self.request("undo-file", body, expected_status=403, auth=False)
        with self.application.generation_lock:
            self.request("undo-file", body, expected_status=409)
        preview = json.loads(self.request("change-preview", body))
        self.assertIn("+CREATED", preview["diff"])
        self.request("undo-file", body)
        self.assertFalse((self.workspace.root / "undo.txt").exists())
        project = json.loads(self.request("project"))
        self.assertEqual(project["changes"][0]["undo_state"], "complete")
        self.assertTrue(json.loads(self.request("undo-file", body))["already_undone"])

    def test_memory_api_preserves_unsaved_concurrent_edits(self):
        memory = json.loads(self.request("project"))["memory"]
        body = {"content": "PERSISTENT-FACT", "sha256": memory["sha256"]}
        self.request("memory", body, expected_status=403, auth=False)
        with self.application.generation_lock:
            self.request("memory", body, expected_status=409)
        self.request("memory", body)
        self.request("memory", {**body, "content": "stale"}, expected_status=409)
        final = answer()
        reply, _ = self.generate([final], "What do you know?")
        self.assertEqual(reply["state"], "complete")
        self.assertTrue(any("PERSISTENT-FACT" in str(m["content"]) for m in final.payload["messages"]))

    def test_direct_python_run_needs_permission_and_uses_real_process(self):
        (self.workspace.root / "hello.py").write_text("print('DIRECT-PYTHON')\n")
        self.application.store.save_settings({**app.DEFAULTS, "agent_commands": False})
        self.request("run-python", {"path": "hello.py"}, expected_status=400)
        self.application.store.save_settings({**app.DEFAULTS, "agent_commands": True})
        self.request("run-python", {"path": "hello.py"}, expected_status=403, auth=False)
        self.request("run-python", {"path": "../hello.py"}, expected_status=400)
        with self.application.generation_lock:
            self.request("run-python", {"path": "hello.py"}, expected_status=409)
        job = json.loads(self.request("run-python", {"path": "hello.py"}))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = self.application.jobs.public(job["id"])
            if result["state"] in ("complete", "error"):
                break
            threading.Event().wait(0.02)
        self.assertEqual(result["state"], "complete", result)
        self.assertEqual(result["commands"][0]["output"], "DIRECT-PYTHON\n")
        self.assertEqual(result["commands"][0]["exit_code"], 0)
        self.assertTrue(result["checkpoint_id"])

    def code_message(self, content, **extra):
        message = {"id": app.identifier(), "role": "assistant", "state": "complete",
                   "content": content, "created": time.time(), **extra}
        self.application.store.save_message(self.chat, message)
        return {"message_id": message["id"], "block_index": 0}

    def wait_code(self, job):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            result = self.application.jobs.public(job["id"])
            if result["state"] in ("complete", "error", "cancelled"):
                return result
            threading.Event().wait(0.02)
        self.fail("Code run did not finish")

    def test_code_blocks_execute_python_and_bash_in_project_with_saved_evidence(self):
        for language, code, expected in [
            ("python", "from pathlib import Path\nPath('python-result.txt').write_text('actual')\nprint('PYTHON-CODE')", "PYTHON-CODE"),
            ("bash", "printf actual > bash-result.txt\nprintf 'BASH-CODE\\n' | tr A-Z a-z", "bash-code"),
        ]:
            body = self.code_message("```text\nnot executable\n```\n```" + language + "\n" + code + "\n```")
            body["block_index"] = 1
            job = json.loads(self.request("run-code", body))
            result = self.wait_code(job)
            self.assertEqual(result["state"], "complete", result)
            command = result["commands"][0]
            self.assertEqual(command["exit_code"], 0)
            self.assertIn(expected, command["output"])
            self.assertEqual(command["cwd"], str(self.workspace.root.resolve()))
            self.assertFalse(Path(command["argv"][-1]).exists())
            self.assertTrue(result["checkpoint_id"])
            messages = self.application.store.chat(self.chat)["messages"]
            self.assertIn(code, next(m["content"] for m in messages if m["id"] == result["request_id"]))
            self.assertEqual(messages[-1]["commands"][0]["exit_code"], 0)
        for name in ("python-result.txt", "bash-result.txt"):
            self.assertEqual((self.workspace.root / name).read_text(), "actual")

    def test_code_runs_require_auth_permission_idle_and_original_saved_code(self):
        body = self.code_message("```python\nprint('safe')\n```")
        count = len(self.application.store.chat(self.chat)["messages"])
        self.request("run-code", body, auth=False, expected_status=403)
        with self.application.generation_lock:
            self.request("run-code", body, expected_status=409)
        self.application.store.save_settings({**app.DEFAULTS, "agent_commands": False})
        self.request("run-code", body, expected_status=400)
        self.application.store.save_settings({**app.DEFAULTS, "agent_commands": True})
        for extra in ({"code": "substituted"}, {"language": "bash"}, {"block_index": True},
                      {"block_index": -1}, {"block_index": "0"}):
            self.request("run-code", {**body, **extra}, expected_status=400)
        self.request("run-code", {**body, "message_id": "other-chat"}, expected_status=404)
        self.request("run-code", {**body, "block_index": 10}, expected_status=404)
        self.assertEqual(len(self.application.store.chat(self.chat)["messages"]), count)
        self.assertEqual(self.application.jobs.list(), [])

    def test_code_run_rejects_incomplete_unsupported_and_user_blocks(self):
        for content, extra in [
            ("```python\nprint('unfinished')", {}),
            ("```javascript\nalert(1)\n```", {}),
            ("```\nprint(1)\n```", {}),
            ("```python\n \n```", {}),
            ("```python\nprint(1)\n```", {"role": "user"}),
            ("```python\nprint(1)\n```", {"state": "streaming"}),
            ("```python\nprint(1)\n```", {"state": "stopped"}),
            ("```python\n" + "x" * 100001 + "\n```", {}),
        ]:
            self.request("run-code", self.code_message(content, **extra), expected_status=400)
        self.assertEqual(self.application.jobs.list(), [])

    def test_code_failures_preserve_output_and_release_generation_lock(self):
        for language, code, exit_code in [
            ("python", "import sys\nprint('before error', flush=True)\nsys.exit(7)", 7),
            ("bash", "echo 'before error'\nexit 9", 9),
        ]:
            body = self.code_message(f"```{language}\n{code}\n```")
            result = self.wait_code(json.loads(self.request("run-code", body)))
            self.assertEqual(result["state"], "error", result)
            self.assertEqual(result["commands"][0]["exit_code"], exit_code)
            self.assertIn("before error", result["commands"][0]["output"])
            self.assertTrue(self.application.generation_lock.acquire(blocking=False))
            self.application.generation_lock.release()

    def test_code_run_can_be_cancelled_and_missing_interpreters_do_not_start_jobs(self):
        body = self.code_message("```bash\necho ready\nsleep 30\n```")
        with patch("local_toolkit.shutil.which", return_value=None):
            self.request("run-code", body, expected_status=400)
        self.assertEqual(self.application.jobs.list(), [])
        job = json.loads(self.request("run-code", body))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = self.application.jobs.public(job["id"])
            if result.get("commands", [{}])[0].get("pid"):
                break
            threading.Event().wait(0.02)
        self.application.jobs.cancel(job["id"])
        result = self.wait_code(job)
        self.assertEqual(result["state"], "cancelled", result)
        self.assertEqual(result["commands"][0]["state"], "cancelled")
        self.assertIsNotNone(result["commands"][0]["exit_code"])

    def test_followup_reads_and_edits_same_project_file(self):
        self.generate([tool_stream("write_file", {"path": "src/example.py", "content": "print('before')\n"}), answer()])
        reply, _ = self.generate([
            tool_stream("read_file", {"path": "src/example.py"}),
            tool_stream("edit_file", {"path": "src/example.py", "old_text": "before", "new_text": "after"}),
            answer(),
        ], "Change the existing file.")
        self.assertEqual(reply["state"], "complete", reply)
        self.assertEqual((self.workspace.root / "src/example.py").read_text(), "print('after')\n")
        self.assertEqual(reply["changes"][0]["action"], "modified")
        self.assertTrue(list((self.application.store.directory / "agent-backups").glob("*.txt")))
        self.assertIn("src/example.py", self.projects.describe(self.chat)["recent_files"])

    def test_existing_write_requires_a_read(self):
        target = self.workspace.root / "note.txt"
        target.write_text("user version")
        reply, _ = self.generate([tool_stream("write_file", {"path": "note.txt", "content": "overwrite"}), answer()],
                                 "Inspect the existing workspace.")
        self.assertEqual(target.read_text(), "user version")
        self.assertEqual(reply["changes"], [])
        self.assertTrue(any("Read the existing file" in step["detail"] for step in reply["steps"]))

    def test_incomplete_tool_calls_never_execute(self):
        for finished, reason in ((False, "tool_calls"), (True, "length")):
            with self.subTest(finished=finished, reason=reason):
                reply, _ = self.generate([tool_stream("write_file", {"path": "never.txt", "content": "bad"},
                                                        finished=finished, reason=reason)])
                self.assertEqual(reply["state"], "error")
                self.assertFalse((self.workspace.root / "never.txt").exists())

    def test_chat_cannot_execute_commands(self):
        reply, _ = self.generate([tool_stream("run_command", {"argv": ["never-execute"]})])
        self.assertEqual(reply["state"], "error")
        self.assertIn("Commands require Agent", reply["error"])
        self.assertEqual(reply.get("commands", []), [])

    def test_path_escape_is_rejected_and_error_returned_to_model(self):
        final = answer()
        reply, _ = self.generate([tool_stream("write_file", {"path": "../escape.txt", "content": "bad"}), final],
                                 "Inspect the requested path.")
        self.assertEqual(reply["state"], "complete")
        self.assertFalse((self.workspace.root.parent / "escape.txt").exists())
        self.assertIn("error", json.loads(final.payload["messages"][-1]["content"]))

    def test_cancellation_before_tool_execution_keeps_files_untouched(self):
        connection = tool_stream("write_file", {"path": "never.txt", "content": "bad"})
        request = connection.request
        def cancelled(*args):
            request(*args)
            self.application.active["cancel"].set()
        connection.request = cancelled
        reply, _ = self.generate([connection])
        self.assertEqual(reply["state"], "stopped")
        self.assertFalse((self.workspace.root / "never.txt").exists())

    def test_failure_after_write_preserves_file_and_evidence(self):
        reply, _ = self.generate([
            tool_stream("write_file", {"path": "outputs/kept.txt", "content": "kept"}),
            FakeConnection(b'{"error":"model failed"}', 500),
        ])
        self.assertEqual(reply["state"], "error")
        self.assertEqual((self.workspace.root / "outputs/kept.txt").read_text(), "kept")
        self.assertTrue(reply["changes"][0]["verified"])
        self.assertEqual(reply["changes"], self.application.store.chat(self.chat)["messages"][-1]["changes"])

    def test_external_changes_invalidate_final_readback(self):
        for deleted in (False, True):
            with self.subTest(deleted=deleted):
                path = f"outputs/changed-{deleted}.txt"
                target = self.workspace.root / path
                final = answer()
                getresponse = final.getresponse
                def changed():
                    target.unlink() if deleted else target.write_text("user change")
                    return getresponse()
                final.getresponse = changed
                reply, _ = self.generate([tool_stream("write_file", {"path": path, "content": "model change"}), final])
                self.assertEqual(reply["state"], "error")
                self.assertFalse(reply["changes"][0]["verified"])
                if not deleted:
                    self.assertEqual(target.read_text(), "user change")

    def test_private_layout_and_project_snapshot_for_plain_chat(self):
        connection = answer()
        reply, _ = self.generate([connection], "Just answer a question.")
        self.assertEqual(reply["changes"], [])
        self.assertEqual({p.name for p in self.workspace.root.iterdir()}, {"src", "documents", "outputs"})
        self.assertIn(str(self.workspace.root), connection.payload["messages"][0]["content"])
        self.assertIn("outputs/", connection.payload["messages"][0]["content"])
        project = json.loads(self.request("project"))
        self.assertEqual(set(project["structure"]["tree"]), {"src/", "documents/", "outputs/"})
        other = self.application.store.create_chat()["id"]
        self.assertNotEqual(self.projects.get(other)["workspace"], reply["workspace"])
        self.assertEqual(self.projects.files(other)["files"], [])

    def test_custom_workspace_is_not_scaffolded(self):
        custom = self.root / "custom"
        custom.mkdir()
        (custom / "existing.txt").write_text("keep")
        self.projects.save(self.chat, {"workspace": str(custom)})
        reply, _ = self.generate([answer()], "Answer without changing files.")
        self.assertEqual(reply["state"], "complete")
        self.assertEqual([p.name for p in custom.iterdir()], ["existing.txt"])
        self.assertEqual(self.projects.describe(self.chat)["layout"], {})

    def test_queued_chat_has_real_file_tools_and_request_evidence(self):
        results = iter([
            {"tool_calls": [{"id": "queued-write", "type": "function", "function": {
                "name": "write_file", "arguments": json.dumps({"path": "outputs/queued.txt", "content": "QUEUED"})}}]},
            {"content": "Queued write complete."},
        ])
        with patch("app.model_turn", side_effect=lambda *args, **kwargs: next(results)):
            self.request("queue", {"kind": "chat", "content": "Create a queued file."})
            deadline = time.monotonic() + 5
            while True:
                rows = self.application.queue_snapshot(self.chat)
                if rows and rows[0]["state"] not in ("queued", "starting", "running"):
                    break
                self.assertLess(time.monotonic(), deadline)
                threading.Event().wait(0.01)
        self.assertEqual(rows[0]["state"], "complete", rows)
        self.assertEqual((self.workspace.root / "outputs/queued.txt").read_text(), "QUEUED")
        messages = self.application.store.chat(self.chat)["messages"]
        self.assertEqual(messages[-1]["request_id"], messages[0]["id"])
        self.assertTrue(messages[-1]["changes"][0]["verified"])

    def test_structure_listing_is_bounded(self):
        for index in range(90):
            (self.workspace.root / f"file-{index}.txt").write_text("file")
        description = self.projects.describe(self.chat)
        self.assertEqual(len(description["tree"]), 80)
        self.assertTrue(description["limited"])

    def test_shared_dispatch_preserves_media_prompt(self):
        with patch.object(self.application.media, "prepare", return_value={}) as prepare, \
                patch.object(self.application.media, "generate", return_value={"content": "Media fixture complete."}), \
                patch.object(self.application.runtime, "stop"):
            job = self.application.start_job(self.chat, {"kind": "image", "content": "Original media prompt"})
            deadline = time.monotonic() + 5
            while job["state"] not in ("complete", "error", "cancelled"):
                self.assertLess(time.monotonic(), deadline)
                threading.Event().wait(0.01)
                job = self.application.jobs.public(job["id"])
        self.assertEqual(job["state"], "complete", job)
        self.assertEqual(prepare.call_args[0][1], "Original media prompt")

    def test_missing_write_claim_is_corrected_with_actual_tool_execution(self):
        claim = answer()
        reply, frames = self.generate([claim, tool_stream("write_file", {"path": "result.txt", "content": "actual"}), answer()],
                                      "Create the real file result.txt.")
        self.assertEqual(claim.payload["tool_choice"], "required")
        self.assertEqual(reply["state"], "complete", reply)
        self.assertEqual((self.workspace.root / "result.txt").read_text(), "actual")
        self.assertEqual(reply["tool_count"], 1)
        self.assertEqual(reply["content"], "Done.")
        self.assertTrue(any(frame["type"] == "activity" and frame["message"]["content"] == "" for frame in frames))

    def test_repeated_text_only_write_claim_is_not_accepted_as_success(self):
        reply, _ = self.generate([answer(), answer()], "Read documents/plan.txt, then use edit_file to replace its contents.")
        self.assertEqual(reply["state"], "error")
        self.assertIn("did not execute the requested file change", reply["error"])
        self.assertEqual(reply["content"], "")
        self.assertEqual(reply["changes"], [])

    def test_write_request_detection_does_not_force_explanations_or_attachment_text(self):
        for request in ("How do I edit notes.md?", "Explain how to create a file.", "Write a poem about the ocean.",
                        "Write a poem about files.", "Create a list of files that may need changes."):
            with self.subTest(request=request):
                self.assertFalse(ChatTools.is_write_request(request))
        for request in ("Create notes.md.", "Please update the file.", "Could you save the script?",
                        "Read documents/plan.txt, then use edit_file to replace OLD with NEW."):
            with self.subTest(request=request):
                self.assertTrue(ChatTools.is_write_request(request))
        connection = answer()
        reply, _ = self.generate([connection], "How do I edit notes.md?")
        self.assertEqual(connection.payload["tool_choice"], "auto")
        self.assertEqual(reply["state"], "complete")

    def test_queued_unexecuted_write_is_reported_as_failure(self):
        with patch("app.model_turn", return_value={"content": "The file was created."}) as model:
            self.request("queue", {"kind": "chat", "content": "Create missing.txt."})
            deadline = time.monotonic() + 5
            while True:
                rows = self.application.queue_snapshot(self.chat)
                if rows and rows[0]["state"] not in ("queued", "starting", "running"):
                    break
                self.assertLess(time.monotonic(), deadline)
                threading.Event().wait(0.01)
        self.assertEqual(rows[0]["state"], "error", rows)
        self.assertEqual(model.call_count, 2)
        self.assertTrue(model.call_args.kwargs["require_tool"])
        self.assertFalse((self.workspace.root / "missing.txt").exists())

    def test_open_folder_resolves_only_current_project_directories(self):
        self.application.store.save_settings({**app.DEFAULTS, "agent_commands": False})
        (self.workspace.root / "documents").mkdir()
        with patch("app.reveal_folder") as reveal:
            self.request("open-folder", {})
            reveal.assert_called_with(self.workspace.root)
            self.request("open-folder", {"path": "documents"})
            reveal.assert_called_with(self.workspace.root / "documents")
        self.assertEqual(self.application.store.chat(self.chat)["messages"], [])
        self.assertFalse(self.application.store.settings()["agent_commands"])

    def test_open_folder_rejects_escaping_paths_files_and_extra_actions(self):
        (self.workspace.root / "file.txt").write_text("file")
        (self.workspace.root / "outside").symlink_to(self.root)
        with patch("app.reveal_folder") as reveal:
            for body in ({"path": "../"}, {"path": str(self.root)}, {"path": "outside"},
                         {"path": "file.txt"}, {"path": "https://example.com"}, {"path": ".hidden"},
                         {"path": ".", "command": "anything"}):
                with self.subTest(body=body):
                    self.request("open-folder", body, expected_status=400)
        reveal.assert_not_called()

    def test_open_folder_requires_authentication(self):
        with patch("app.reveal_folder") as reveal:
            self.request("open-folder", {}, expected_status=403, auth=False)
        reveal.assert_not_called()

    def test_open_folder_reports_launcher_failure(self):
        with patch("app.reveal_folder", side_effect=OSError("unavailable")):
            result = json.loads(self.request("open-folder", {}, expected_status=503))
        self.assertIn("Copy the folder path", result["error"])

    def test_project_settings_remain_available_when_custom_folder_disappears(self):
        custom = self.root / "removed-project"
        custom.mkdir()
        self.projects.save(self.chat, {"workspace": str(custom)})
        custom.rmdir()
        project = json.loads(self.request("project"))
        self.assertEqual(project["workspace"], str(custom.resolve()))
        self.assertTrue(project["structure"]["unavailable"])
        with patch("app.reveal_folder") as reveal:
            self.request("open-folder", {}, expected_status=400)
        reveal.assert_not_called()
