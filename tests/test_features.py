"""Feature protocol tests; all network/model responses here are explicit fixtures."""
import base64
import hashlib
import http.client
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import wave
import zipfile

import app
from local_agent import AGENT_STEPS, TOOLS, Workspace, model_turn, run_agent
from local_engines import Engines, unpack_engine
from local_jobs import Cancelled, FeatureError, Jobs, TERMINAL
from local_media import Comfy, Media, build_graph, local_address
from model_library import ModelLibrary, download_asset, repository_files, repository_name


class Context:
    def __init__(self):
        self.id = "fixture"
        self.cancelled = threading.Event()
        self.values = {}
        self.approvals = []
        self.events = []
        self.updates = []

    def check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def update(self, **values):
        self.check()
        self.values.update(values)
        self.updates.append(dict(self.values))

    def trace(self, title, detail="", **kwargs):
        self.check()
        self.events.append({"title": title, "detail": detail, **kwargs})

    def approve(self, *args):
        self.approvals.append(args)


class LocalTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="offline-ai-features-test-")
        self.root = Path(self.temporary.name)
        self.store = app.Store(self.root / "data")
        self.jobs = Jobs(self.store)

    def tearDown(self):
        self.jobs.close()
        self.temporary.cleanup()

    def wait(self, job, state=None):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            current = self.jobs.get(job["id"])
            if current["state"] == state or state is None and current["state"] in TERMINAL:
                return current
            threading.Event().wait(0.01)
        self.fail("Job did not reach the expected state.")


class JobTests(LocalTest):
    def test_completed_job_and_message_survive_reopen(self):
        chat = self.store.create_chat()
        job = self.jobs.submit("agent", "Example", lambda ctx: {"content": "Complete"}, chat["id"], "reply")
        self.assertEqual(self.wait(job)["state"], "complete")
        self.assertEqual(self.store.chat(chat["id"])["messages"][0]["content"], "Complete")
        self.assertEqual(Jobs(self.store).get(job["id"])["state"], "complete")

    def test_approval_is_single_use_and_cancel_releases_resources(self):
        released = threading.Event()
        job = self.jobs.submit("agent", "Write", lambda ctx: ctx.approve("Write file", "detail", "diff"),
                               finalizer=released.set)
        pending = self.wait(job, "approval")
        with self.assertRaises(FeatureError):
            self.jobs.decide(job["id"], "stale", True)
        self.jobs.cancel(job["id"])
        self.assertEqual(self.wait(job)["state"], "cancelled")
        self.assertTrue(released.wait(2))
        with self.assertRaises(FeatureError):
            self.jobs.decide(job["id"], pending["approval"]["id"], True)

    def test_declined_action_fails_without_running_followup(self):
        applied = threading.Event()
        def task(context):
            context.approve("Write", "details")
            applied.set()
        job = self.jobs.submit("agent", "Write", task)
        pending = self.wait(job, "approval")
        self.jobs.decide(job["id"], pending["approval"]["id"], False)
        self.assertEqual(self.wait(job)["state"], "error")
        self.assertFalse(applied.is_set())

    def test_restart_marks_unfinished_job_interrupted(self):
        data = {"id": "old", "state": "running", "created": 0, "approval": None}
        with self.store.connection() as db:
            db.execute("INSERT INTO jobs VALUES (?, ?)", ("old", json.dumps(data)))
        self.assertEqual(Jobs(self.store).get("old")["state"], "interrupted")

    def test_deleting_chat_also_removes_its_saved_job_content(self):
        chat = self.store.create_chat()
        job = self.jobs.submit("agent", "Private request", lambda context: {"content": "Private result"},
                               chat["id"], "reply")
        self.wait(job)
        self.jobs.close()
        self.jobs.delete_chat(chat["id"])
        self.assertFalse(self.jobs.list())


class WorkspaceTests(LocalTest):
    def workspace(self):
        root = self.root / "workspace"
        root.mkdir(exist_ok=True)
        self.store.save_settings({**app.DEFAULTS, "agent_workspace": str(root)})
        return Workspace(root, self.root / "backups")

    def test_paths_cannot_escape_or_read_hidden_files(self):
        workspace = self.workspace()
        (workspace.root / ".env").write_text("private")
        (workspace.root / "outside").symlink_to(self.root / "data")
        (workspace.root / "alias").symlink_to(workspace.root / ".env")
        for path in ("../data", "/etc/passwd", ".env", "outside/chats.sqlite3", "alias"):
            with self.subTest(path=path), self.assertRaises(FeatureError):
                workspace.path(path)

    def test_write_is_automatic_and_preserves_diff_and_previous_content(self):
        workspace = self.workspace()
        path = workspace.root / "note.txt"
        path.write_text("before\n")
        context = Context()
        result = workspace.execute(context, "write_file", {"path": "note.txt", "content": "after\n"})
        self.assertTrue(result["backup_saved"])
        self.assertEqual(path.read_text(), "after\n")
        self.assertEqual(context.approvals, [])
        self.assertIn("-before", context.events[0]["detail"])
        self.assertEqual(next(workspace.backups.iterdir()).read_text(), "before\n")

    def test_large_workspace_text_can_be_read_written_and_checked_for_undo(self):
        from local_changes import ChangeHistory
        workspace = self.workspace()
        original = "one line of project text\n" * 20000
        path = workspace.root / "large.txt"
        path.write_text(original)
        self.assertGreater(path.stat().st_size, 400000)
        context = Context()
        excerpt = workspace.execute(context, "read_file", {"path": "large.txt", "start_line": 19999,
                                                            "line_count": 2})
        self.assertIn("one line of project text", str(excerpt))
        updated = original + "the last line\n"
        self.assertTrue(workspace.execute(context, "write_file", {"path": "large.txt",
                                                                   "content": updated})["backup_saved"])
        self.assertEqual(path.read_text(), updated)
        self.assertEqual(ChangeHistory.current(workspace, path), updated.encode())

    def test_changed_file_before_automatic_write_is_not_overwritten(self):
        workspace = self.workspace()
        path = workspace.root / "note.txt"
        path.write_text("before")
        context = Context()
        context.trace = lambda *args: path.write_text("user edit")
        with self.assertRaisesRegex(FeatureError, "changed"):
            workspace.execute(context, "write_file", {"path": "note.txt", "content": "replacement"})
        self.assertEqual(path.read_text(), "user edit")

    def test_workspace_commands_require_explicit_execution_permission(self):
        with self.assertRaises(FeatureError):
            self.workspace().execute(Context(), "run_command", {"argv": ["echo", "hello"]})

    def test_default_enabled_command_completes_without_approval(self):
        workspace = self.workspace()
        self.assertTrue(self.store.settings()["agent_commands"])
        with patch("local_jobs.JobContext.approve", side_effect=AssertionError("Unexpected approval")):
            job = self.jobs.submit("agent", "Automatic command", lambda ctx: {
                "content": workspace.execute(ctx, "run_command", {
                    "argv": [sys.executable, "-c", "print('AUTOMATIC-COMMAND')"]},
                    commands=self.store.settings()["agent_commands"])["output"]})
            result = self.wait(job)
        self.assertEqual(result["state"], "complete", result)
        self.assertEqual(result["content"].strip(), "AUTOMATIC-COMMAND")
        self.assertIsNone(result["approval"])

    def test_cancelled_write_does_not_change_the_file(self):
        workspace = self.workspace()
        target = workspace.root / "note.txt"
        target.write_text("before")
        context = Context()
        context.cancelled.set()
        with self.assertRaises(Cancelled):
            workspace.execute(context, "write_file", {"path": "note.txt", "content": "after"})
        self.assertEqual(target.read_text(), "before")
        self.assertFalse(workspace.backups.exists())

    def test_read_and_literal_search(self):
        workspace = self.workspace()
        (workspace.root / "note.txt").write_text("alpha\nMAPLE-528\n")
        context = Context()
        self.assertIn("MAPLE-528", workspace.execute(context, "read_file", {"path": "note.txt"})["content"])
        matches = workspace.execute(context, "search_files", {"query": "maple"})
        self.assertEqual(matches["matches"][0]["line"], 2)

    def test_agent_executes_native_tools_and_returns_final_answer(self):
        workspace = self.workspace()
        (workspace.root / "note.txt").write_text("MAPLE-528")
        chat = self.store.create_chat()
        settings = {**app.DEFAULTS, "agent_workspace": str(workspace.root)}
        calls = [
            {"content": "", "tool_calls": [{"id": "call1", "type": "function",
                "function": {"name": "read_file", "arguments": '{"path":"note.txt"}'}}]},
            {"content": "Plan: use the reference in note.txt."},
            {"tool_calls": [{"id": "call2", "function": {
                "name": "read_file", "arguments": '{"path":"note.txt"}'}}]},
            {"content": "The note contains MAPLE-528."},
            {"content": "The reference is MAPLE-528."},
        ]
        context = Context()
        with patch("local_agent.model_turn", side_effect=calls) as turn:
            result = run_agent(context, None, self.store, settings, chat["id"],
                               [{"role": "user", "content": "Read the note"}])
        self.assertIn("MAPLE-528", result["content"])
        self.assertEqual(turn.call_count, 5)
        self.assertTrue(any(message["role"] == "tool" for message in turn.call_args.args[2]))
        self.assertEqual([event["title"] for event in context.events
                          if event["title"] in ("Plan", "Work", "Review")], ["Plan", "Work", "Review"])
        self.assertEqual(context.approvals, [])

    def test_plan_stage_refuses_write_tool(self):
        chat = self.store.create_chat()
        reply = {"content": "", "tool_calls": [{"id": "x", "function": {
            "name": "write_file", "arguments": '{"path":"x","content":"bad"}'}}]}
        with patch("local_agent.model_turn", return_value=reply), self.assertRaises(FeatureError):
            run_agent(Context(), None, self.store, app.DEFAULTS, chat["id"], [])

    def test_review_stage_refuses_write_tool(self):
        chat = self.store.create_chat()
        replies = [{"content": "Plan"}, {"tool_calls": [{"id": "work", "function": {
                    "name": "list_files", "arguments": '{"path":"."}'}}]},
                   {"content": "Work"}, {"tool_calls": [{"id": "x", "function": {
            "name": "write_file", "arguments": '{"path":"x","content":"bad"}'}}]}]
        with patch("local_agent.model_turn", side_effect=replies), self.assertRaises(FeatureError):
            run_agent(Context(), None, self.store, app.DEFAULTS, chat["id"], [])

    def test_agent_uses_one_fixed_workflow_and_ignores_saved_legacy_steps(self):
        self.assertEqual([step["name"] for step in AGENT_STEPS], ["Plan", "Work", "Review"])
        self.assertEqual([step["tools"] for step in AGENT_STEPS], ["read", True, "read"])
        self.store.save_settings({**app.DEFAULTS, "temperature": 0.2, "agent_workflow": "old custom steps"})
        self.assertNotIn("agent_workflow", self.store.settings())
        self.assertEqual(self.store.settings()["temperature"], 0.2)

    def test_work_stage_writes_automatically_and_review_sees_result(self):
        workspace = self.workspace()
        settings = {**app.DEFAULTS, "agent_workspace": str(workspace.root)}
        replies = [{"content": "Plan: create result.txt."},
                   {"tool_calls": [{"id": "w", "function": {"name": "write_file",
                    "arguments": '{"path":"result.txt","content":"AUTOMATIC"}'}}]},
                   {"content": "Created result.txt."},
                   {"tool_calls": [{"id": "r", "function": {"name": "read_file",
                    "arguments": '{"path":"result.txt"}'}}]},
                   {"content": "Verified AUTOMATIC in result.txt."}]
        context = Context()
        systems, answers = [], iter(replies)
        choices = []
        def turn(runtime, job_context, messages, config, tools, require_tool=False):
            systems.append(messages[0]["content"])
            choices.append(require_tool)
            return next(answers)
        with patch("local_agent.model_turn", side_effect=turn):
            result = run_agent(context, None, self.store, settings, self.store.create_chat()["id"], [])
        self.assertEqual((workspace.root / "result.txt").read_text(), "AUTOMATIC")
        self.assertIn("Verified", result["content"])
        self.assertEqual(context.approvals, [])
        self.assertIn("Current stage: Plan.", systems[0])
        self.assertIn("Current stage: Work.", systems[1])
        self.assertIn("Current stage: Review.", systems[3])
        self.assertIn('Confirmed writes in this run: ["result.txt"]', systems[3])
        self.assertEqual(choices, [False, True, False, False, False])
        self.assertEqual(context.values["verified_files"], ["result.txt"])
        self.assertTrue(any(event["title"] == "Verified result.txt" for event in context.events))
        self.assertEqual([event["title"] for event in context.events if event["title"].endswith(" result")],
                         ["Plan result", "Work result", "Review result"])

    def test_each_stage_can_read_the_same_file_without_a_false_loop(self):
        workspace = self.workspace()
        (workspace.root / "note.txt").write_text("REFERENCE")
        replies = []
        for stage in ("Plan", "Work", "Review"):
            replies.extend([{"tool_calls": [{"id": stage, "function": {
                "name": "read_file", "arguments": '{"path":"note.txt"}'}}]}, {"content": stage + " complete"}])
        settings = {**app.DEFAULTS, "agent_workspace": str(workspace.root)}
        with patch("local_agent.model_turn", side_effect=replies):
            result = run_agent(Context(), None, self.store, settings, self.store.create_chat()["id"], [])
        self.assertEqual(result["content"], "Review complete")

    def test_planning_can_inspect_a_missing_file_then_work_creates_it(self):
        workspace = self.workspace()
        replies = [{"tool_calls": [{"id": "before", "function": {
                    "name": "read_file", "arguments": '{"path":"new.txt"}'}}]},
                   {"content": "Plan: create the missing file."},
                   {"tool_calls": [{"id": "write", "function": {
                    "name": "write_file", "arguments": '{"path":"new.txt","content":"CREATED"}'}}]},
                   {"content": "Created."},
                   {"tool_calls": [{"id": "after", "function": {
                    "name": "read_file", "arguments": '{"path":"new.txt"}'}}]},
                   {"content": "Verified CREATED."}]
        settings = {**app.DEFAULTS, "agent_workspace": str(workspace.root)}
        context = Context()
        with patch("local_agent.model_turn", side_effect=replies) as turn:
            result = run_agent(context, None, self.store, settings, self.store.create_chat()["id"], [])
        self.assertEqual((workspace.root / "new.txt").read_text(), "CREATED")
        self.assertEqual(result["content"], "Verified CREATED.")
        self.assertTrue(any(event["title"] == "read_file unavailable" for event in context.events))
        missing = next(message for message in turn.call_args.args[2]
                       if message.get("tool_call_id") == "before")
        self.assertFalse(json.loads(missing["content"])["exists"])
        self.assertEqual(context.approvals, [])

    def test_repeated_tool_loop_within_one_stage_is_still_stopped(self):
        reply = {"tool_calls": [{"id": "x", "function": {
            "name": "list_files", "arguments": '{"path":"."}'}}]}
        with patch("local_agent.model_turn", return_value=reply), self.assertRaisesRegex(FeatureError, "repeated"):
            run_agent(Context(), None, self.store, app.DEFAULTS, self.store.create_chat()["id"], [])

    def test_long_and_unlimited_runs_cross_previous_and_default_budgets(self):
        for budget in (400, 0):
            with self.subTest(budget=budget):
                replies = [{"content": "Plan"}] + [
                    {"tool_calls": [{"id": str(index), "function": {
                        "name": "search_files", "arguments": json.dumps({"query": f"needle-{index}"})}}]}
                    for index in range(270)
                ] + [{"content": "Work complete"}, {"content": "Reviewed"}]
                context = Context()
                with patch("local_agent.model_turn", side_effect=replies) as turn:
                    result = run_agent(context, None, self.store, {**app.DEFAULTS, "agent_steps": budget},
                                       self.store.create_chat()["id"], [])
                self.assertEqual(turn.call_count, 273)
                self.assertEqual(result["content"], "Reviewed")
                self.assertEqual(context.values["turn_limit"], budget)
                if not budget:
                    self.assertFalse(any("/0" in update.get("stage", "") for update in context.updates))

    def test_finite_budget_preserves_completed_file_actions(self):
        workspace = self.workspace()
        replies = [{"content": "Plan"}, {"tool_calls": [{"id": "write", "function": {
            "name": "write_file", "arguments": '{"path":"kept.txt","content":"retained"}'}}]},
            {"tool_calls": [{"id": "read", "function": {
                "name": "read_file", "arguments": '{"path":"kept.txt"}'}}]}]
        with patch("local_agent.model_turn", side_effect=replies), self.assertRaisesRegex(FeatureError, "turn budget"):
            run_agent(Context(), None, self.store, {**app.DEFAULTS, "agent_steps": 3,
                      "agent_workspace": str(workspace.root)}, self.store.create_chat()["id"], [])
        self.assertEqual((workspace.root / "kept.txt").read_text(), "retained")

    def test_unlimited_runs_still_stop_on_cancellation_and_repeated_calls(self):
        settings = {**app.DEFAULTS, "agent_steps": 0}
        context = Context()
        def cancel(*args, **kwargs):
            context.cancelled.set()
            return {"content": "Plan"}
        with patch("local_agent.model_turn", side_effect=cancel), self.assertRaises(Cancelled):
            run_agent(context, None, self.store, settings, self.store.create_chat()["id"], [])
        reply = {"tool_calls": [{"id": "x", "function": {
            "name": "list_files", "arguments": '{"path":"."}'}}]}
        with patch("local_agent.model_turn", return_value=reply), self.assertRaisesRegex(FeatureError, "repeated"):
            run_agent(Context(), None, self.store, settings, self.store.create_chat()["id"], [])

    def test_work_cannot_complete_without_a_real_tool_call(self):
        with patch("local_agent.model_turn", side_effect=[
                {"content": "Plan"}, {"content": "I changed the file."}, {"content": "I changed the file."}]), \
                self.assertRaisesRegex(FeatureError, "required tool in Work"):
            run_agent(Context(), None, self.store, app.DEFAULTS, self.store.create_chat()["id"], [])

    def test_review_rejects_output_changed_after_the_agent_write(self):
        workspace = self.workspace()
        replies = iter([{"content": "Plan"}, {"tool_calls": [{"id": "w", "function": {
            "name": "write_file", "arguments": '{"path":"note.txt","content":"agent text"}'}}]},
            {"content": "Written"}])
        def turn(*args, **kwargs):
            reply = next(replies)
            if reply.get("content") == "Written":
                (workspace.root / "note.txt").write_text("concurrent user edit")
            return reply
        settings = {**app.DEFAULTS, "agent_workspace": str(workspace.root)}
        with patch("local_agent.model_turn", side_effect=turn), self.assertRaisesRegex(FeatureError, "Review failed"):
            run_agent(Context(), None, self.store, settings, self.store.create_chat()["id"], [])
        self.assertEqual((workspace.root / "note.txt").read_text(), "concurrent user edit")

    def test_each_stage_is_anchored_to_the_latest_request(self):
        history = [{"role": "user", "content": "OLD-TASK"},
                   {"role": "assistant", "content": "OLD-TASK was completed"},
                   {"role": "user", "content": [{"type": "text", "text": "CURRENT-TASK"},
                                               {"type": "text", "text": "ATTACHED-DATA"}]}]
        replies = [{"content": "Plan"}, {"tool_calls": [{"id": "x", "function": {
                    "name": "list_files", "arguments": '{"path":"."}'}}]},
                   {"content": "Work"}, {"content": "Review"}]
        with patch("local_agent.model_turn", side_effect=replies) as turn:
            run_agent(Context(), None, self.store, app.DEFAULTS, self.store.create_chat()["id"], history)
        prompts = [message["content"] for message in turn.call_args.args[2]
                   if message["role"] == "user" and isinstance(message["content"], str)
                   and "Current task (latest user request):" in message["content"]]
        self.assertEqual(len(prompts), 3)
        for prompt in prompts:
            self.assertTrue(prompt.endswith("CURRENT-TASK"))
            self.assertNotIn("OLD-TASK", prompt)
            self.assertNotIn("ATTACHED-DATA", prompt)

    def test_required_tool_choice_is_sent_to_the_runtime(self):
        runtime = Mock()
        connection = runtime.connection.return_value
        connection.sock = None
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"choices": [{"message": {"content": "", "tool_calls": []}}]}).encode()
        runtime.headers.return_value = {}
        model_turn(runtime, Context(), [], app.DEFAULTS, TOOLS[:4], require_tool=True)
        self.assertEqual(json.loads(connection.request.call_args.args[2])["tool_choice"], "required")
        self.assertTrue(json.loads(connection.request.call_args.args[2])["chat_template_kwargs"]["enable_thinking"])


class DownloadTests(LocalTest):
    def response(self, content, status=200, headers=None):
        response = io.BytesIO(content)
        response.status = status
        response.headers = headers or {}
        return response

    def test_huggingface_repository_validation(self):
        self.assertEqual(repository_name("https://huggingface.co/owner/model"), "owner/model")
        for value in ("https://evil.example/model", "../secret", "owner/model?x=y"):
            with self.assertRaises(FeatureError):
                repository_name(value)

    def test_catalog_accepts_only_hashed_safe_weights(self):
        data = {"sha": "a" * 40, "siblings": [
            {"rfilename": "good.gguf", "lfs": {"sha256": "b" * 64, "size": 10}},
            {"rfilename": "../escape.gguf", "lfs": {"sha256": "b" * 64, "size": 10}},
            {"rfilename": "unverified.gguf"},
        ]}
        with patch("model_library.hf_open", return_value=self.response(json.dumps(data).encode())):
            listing = repository_files("owner/model")
        self.assertEqual([item["filename"] for item in listing["files"]], ["good.gguf"])

    def test_download_resumes_and_only_installs_matching_hash(self):
        content = b"GGUF-fixture-content"
        asset = {"filename": "model.gguf", "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        (self.root / "model.gguf.partial").write_bytes(content[:4])
        with patch("model_library.hf_open", return_value=self.response(content[4:], 206, {
                "Content-Range": f"bytes 4-{len(content)-1}/{len(content)}"})) as opened:
            path = download_asset(Context(), "owner/model", "a" * 40, asset, self.root)
        self.assertEqual(path.read_bytes(), content)
        self.assertEqual(opened.call_args.args[1], {"Range": "bytes=4-"})
        self.assertFalse((self.root / "model.gguf.partial").exists())

    def test_bad_hash_is_not_promoted_to_model(self):
        asset = {"filename": "model.gguf", "size": 4, "sha256": "b" * 64}
        with patch("model_library.hf_open", return_value=self.response(b"GGUF")), self.assertRaises(FeatureError):
            download_asset(Context(), "owner/model", "a" * 40, asset, self.root)
        self.assertFalse((self.root / "model.gguf").exists())

    def test_local_import_checks_gguf_header(self):
        path = self.root / "invalid.gguf"
        path.write_bytes(b"not a model")
        with self.assertRaises(FeatureError):
            ModelLibrary(self.store, self.jobs).register(path)

    def test_resumed_transfer_reports_current_file_bytes_speed_and_verification(self):
        content = b"GGUF12345678"
        asset = {"filename": "model.gguf", "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        (self.root / "model.gguf.partial").write_bytes(content[:4])
        class Chunks(io.BytesIO):
            def read(self, size=-1):
                return super().read(min(size, 4))
        response = Chunks(content[4:])
        response.status, response.headers = 206, {"Content-Range": "bytes 4-11/12"}
        context = Context()
        with patch("model_library.hf_open", return_value=response), \
                patch("model_library.time.monotonic", side_effect=[100, 101, 102]):
            download_asset(context, "owner/model", "a" * 40, asset, self.root, file_index=2, file_count=3)
        transferring = [item for item in context.updates if item["download_phase"] == "downloading" and item["speed"]]
        self.assertEqual(transferring[0]["received"], 8)
        self.assertEqual(transferring[0]["speed"], 4)
        self.assertEqual(transferring[0]["eta"], 1)
        self.assertEqual(transferring[0]["file_index"], 2)
        self.assertEqual(transferring[0]["file_count"], 3)
        verifying = next(item for item in context.updates if item["download_phase"] == "verifying")
        self.assertIsNone(verifying["progress"])
        self.assertIsNone(verifying["speed"])
        self.assertEqual(verifying["received"], len(content))
        self.assertEqual(context.values["download_phase"], "ready")
        self.assertEqual(context.values["progress"], 1)

    def test_verified_existing_file_reports_ready_without_downloading(self):
        content = b"GGUF"
        (self.root / "model.gguf").write_bytes(content)
        asset = {"filename": "model.gguf", "size": 4, "sha256": hashlib.sha256(content).hexdigest()}
        context = Context()
        with patch("model_library.hf_open") as opened:
            download_asset(context, "owner/model", "a" * 40, asset, self.root)
        opened.assert_not_called()
        self.assertEqual(context.values["received"], 4)
        self.assertEqual(context.values["download_phase"], "ready")
        self.assertIsNone(context.values["speed"])

    def test_model_and_projector_report_separate_file_positions(self):
        payloads = [b"GGUF model", b"GGUF projector"]
        files = [{"filename": name, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
                 for name, raw in zip(("model.gguf", "mmproj.gguf"), payloads)]
        listing = {"revision": "a" * 40, "files": files}
        with patch("model_library.repository_files", return_value=listing), \
                patch("model_library.hf_open", side_effect=[self.response(raw) for raw in payloads]), \
                patch.object(self.jobs, "update", wraps=self.jobs.update) as updated:
            job = ModelLibrary(self.store, self.jobs).download({
                "repository": "owner/model", "filename": "model.gguf", "projector": "mmproj.gguf"})
            result = self.wait(job)
        self.assertEqual(result["state"], "complete", result)
        positions = [(call.kwargs["file_index"], call.kwargs["file_count"])
                     for call in updated.call_args_list if "file_index" in call.kwargs]
        self.assertEqual(positions, [(1, 2), (2, 2)])
        self.assertEqual(result["file_name"], "mmproj.gguf")

    def test_job_summaries_keep_transfer_metrics(self):
        ready, release = threading.Event(), threading.Event()
        def task(context):
            context.update(download_phase="downloading", file_name="model.gguf", file_index=1, file_count=2,
                           received=30, total=100, speed=10, eta=7, progress=0.3)
            ready.set()
            release.wait(2)
        job = self.jobs.submit("download", "Model", task)
        try:
            self.assertTrue(ready.wait(2))
            summary = next(item for item in self.jobs.list(summaries=True) if item["id"] == job["id"])
            self.assertEqual(summary["received"], 30)
            self.assertEqual(summary["total"], 100)
            self.assertEqual(summary["speed"], 10)
            self.assertEqual(summary["eta"], 7)
            self.assertEqual(summary["file_count"], 2)
            self.assertEqual(summary["download_phase"], "downloading")
        finally:
            release.set()
            self.wait(job)


def schema():
    result = {name: {} for name in ("CLIPTextEncode", "EmptyLatentImage", "KSampler", "VAEDecode",
              "SaveImage", "ModelSamplingSD3", "EmptyHunyuanLatentVideo", "CreateVideo", "SaveVideo")}
    for node, key, names in [
        ("CheckpointLoaderSimple", "ckpt_name", ["image.safetensors"]),
        ("UNETLoader", "unet_name", ["wan.safetensors"]),
        ("CLIPLoader", "clip_name", ["text.safetensors"]),
        ("VAELoader", "vae_name", ["vae.safetensors"]),
    ]:
        result[node] = {"input": {"required": {key: [names]}}}
    return result


class MediaTests(LocalTest):
    def settings(self):
        return {**app.DEFAULTS, "image_checkpoint": "image.safetensors",
                "video_model": "wan.safetensors", "video_clip": "text.safetensors", "video_vae": "vae.safetensors"}

    def test_engine_is_loopback_only(self):
        self.assertEqual(local_address("http://127.0.0.1:8188"), ("127.0.0.1", 8188))
        for address in ("https://example.com", "http://127.0.0.1@evil.example", "file:///etc/passwd",
                        "http://localhost:8188/proxy", "http://169.254.169.254", "http://localhost:bad"):
            with self.assertRaises(FeatureError):
                local_address(address)

    def test_image_graph_has_seed_prompt_and_save_node(self):
        graph, seed = build_graph("image", "A red square", {"seed": 42}, self.settings(), schema())
        self.assertEqual(seed, 42)
        self.assertEqual(graph["2"]["inputs"]["text"], "A red square")
        self.assertEqual(graph["7"]["class_type"], "SaveImage")

    def test_video_graph_produces_real_video_not_frame_placeholder(self):
        graph, _ = build_graph("video", "Clouds", {}, self.settings(), schema())
        self.assertEqual(graph["11"]["class_type"], "SaveVideo")
        self.assertEqual(graph["11"]["inputs"]["format"], "mp4")
        with self.assertRaises(FeatureError):
            build_graph("video", "Clouds", {"frames": 32}, self.settings(), schema())

    def test_custom_workflow_replaces_only_explicit_placeholders(self):
        settings = {**self.settings(), "image_workflow": json.dumps({
            "1": {"class_type": "SaveImage", "inputs": {"text": "{{prompt}}", "seed": "{{seed}}"}}})}
        graph, _ = build_graph("image", "Test", {"seed": 4}, settings, schema())
        self.assertEqual(graph["1"]["inputs"], {"text": "Test", "seed": 4})

    def test_media_result_is_persisted_from_engine_bytes(self):
        chat = self.store.create_chat()
        payload = b"\x89PNG\r\n\x1a\nfixture"
        def request(client, path, body=None, **kwargs):
            if path == "/object_info":
                return schema()
            if path == "/prompt":
                return {"prompt_id": "test"}
            if path == "/history/test":
                return {"test": {"status": {"completed": True}, "outputs": {
                    "7": {"images": [{"filename": "image.png", "subfolder": "", "type": "output"}]}}}}
            if path.startswith("/view?"):
                return payload
            raise AssertionError(path)
        media = Media(self.store)
        with patch.object(Comfy, "request", request):
            result = media.generate(Context(), "image", "fixture", {}, self.settings(), chat["id"])
        self.assertEqual(len(result["assets"]), 1)
        metadata, path = media.asset(result["assets"][0]["id"])
        self.assertEqual(path.read_bytes(), payload)
        self.assertEqual(metadata["mime"], "image/png")
        media.remove_chat_files(chat["id"])
        self.assertFalse(path.exists())

    def test_engine_failure_is_not_reported_as_success(self):
        responses = [schema(), {"prompt_id": "test"}, {"test": {"status": {"status_str": "error", "messages": ["failed"]}}},
                     {}, {"queue_running": []}]
        with patch.object(Comfy, "request", side_effect=responses), self.assertRaises(FeatureError):
            Media(self.store).generate(Context(), "image", "fixture", {}, self.settings(), self.store.create_chat()["id"])


class VoiceAndEngineTests(LocalTest):
    def test_archive_rejects_traversal(self):
        memory = io.BytesIO()
        with zipfile.ZipFile(memory, "w") as archive:
            archive.writestr("root/../../escape", "bad")
        with self.assertRaises(FeatureError):
            unpack_engine(memory.getvalue(), self.root / "engine")

    def test_invalid_audio_is_rejected_before_process_start(self):
        engine = Engines(self.store, self.jobs)
        with self.assertRaises(FeatureError):
            engine.transcribe(Context(), base64.b64encode(b"not audio").decode(), app.DEFAULTS)

    def test_wav_transcription_uses_local_cli_and_removes_audio(self):
        recording = io.BytesIO()
        with wave.open(recording, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b"\0\0" * 3200)
        model = self.root / "voice.bin"
        model.write_bytes(b"fixture")
        context = Context()
        paths = []
        def process(arguments, **kwargs):
            paths.append(Path(arguments[arguments.index("-f") + 1]))
            Path(arguments[arguments.index("-of") + 1] + ".txt").write_text("Local transcript")
        context.process = process
        result = Engines(self.store, self.jobs).transcribe(
            context, base64.b64encode(recording.getvalue()).decode(),
            {**app.DEFAULTS, "whisper_path": "/fixture/whisper-cli", "whisper_model_path": str(model)})
        self.assertEqual(result["content"], "Local transcript")
        self.assertFalse(paths[0].exists())


class FeatureHTTPTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.application = app.Application(self.root / "http")
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.server.app = self.application
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.application.jobs.close()
        self.application.engines.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        super().tearDown()

    def request(self, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        connection.request("POST" if body is not None else "GET", path,
                           json.dumps(body) if body is not None else None,
                           {"Content-Type": "application/json", "X-Local-Token": self.application.token, **(headers or {})})
        response = connection.getresponse()
        result = response.status, dict(response.headers), response.read()
        connection.close()
        return result

    def test_bootstrap_sets_private_media_cookie_and_serves_feature_script(self):
        status, headers, body = self.request("/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        self.assertEqual(json.loads(body)["agent_stages"], ["Plan", "Work", "Review"])
        self.assertNotIn("workflows", json.loads(body))
        self.assertEqual(self.request("/features.js")[0], 200)

    def test_assets_require_cookie_and_support_video_ranges(self):
        chat = self.application.store.create_chat()
        directory = self.application.media.directory
        directory.mkdir()
        (directory / "fixture.mp4").write_bytes(b"0123456789")
        asset = {"filename": "fixture.mp4", "mime": "video/mp4"}
        with self.application.store.connection() as db:
            db.execute("INSERT INTO media_assets VALUES (?, ?, ?)", ("asset", chat["id"], json.dumps(asset)))
        self.assertEqual(self.request("/assets/asset")[0], 403)
        status, headers, body = self.request("/assets/asset", headers={
            "Cookie": "offline_ai_session=" + self.application.token, "Range": "bytes=2-5"})
        self.assertEqual((status, body), (206, b"2345"))
        self.assertEqual(headers["Content-Range"], "bytes 2-5/10")

    def test_bad_job_request_does_not_mutate_chat(self):
        chat = self.application.store.create_chat()
        status, _, _ = self.request(f"/api/chats/{chat['id']}/jobs", {"kind": "agent", "content": "hello"})
        self.assertEqual(status, 503)
        self.assertFalse(self.application.store.chat(chat["id"])["messages"])
        self.assertFalse(self.application.generation_lock.locked())

    def test_legacy_workflow_request_cannot_override_fixed_agent(self):
        chat = self.application.store.create_chat()
        with patch.object(self.application.runtime, "status", return_value={"state": "ready", "vision": True}), \
                patch("app.run_agent", return_value={"content": "Reviewed"}) as runner:
            status, _, body = self.request(f"/api/chats/{chat['id']}/jobs", {
                "kind": "agent", "content": "Test", "workflow": "custom"})
            self.assertEqual(status, 202)
            job = json.loads(body)
            worker = self.application.jobs.threads.get(job["id"])
            if worker:
                worker.join(timeout=3)
            self.assertEqual(self.application.jobs.get(job["id"])["state"], "complete")
            self.assertEqual(len(runner.call_args.args), 6)
            self.assertFalse(runner.call_args.kwargs)

    def test_unsafe_engine_settings_are_rejected(self):
        self.assertEqual(self.request("/api/settings", {"comfy_url": "http://evil.example"})[0], 400)

    def test_settings_cannot_change_while_generation_owns_the_model(self):
        self.application.generation_lock.acquire()
        try:
            self.assertEqual(self.request("/api/settings", {"temperature": 0.2})[0], 409)
        finally:
            self.application.generation_lock.release()
        self.assertEqual(self.application.store.settings()["temperature"], app.DEFAULTS["temperature"])

    def test_missing_media_engine_does_not_unload_chat(self):
        chat = self.application.store.create_chat()
        with patch.object(self.application.media, "prepare", side_effect=FeatureError("Engine unavailable")), \
                patch.object(self.application.runtime, "stop") as stop:
            job = self.application.start_job(chat["id"], {"kind": "image", "content": "Test"})
            worker = self.application.jobs.threads.get(job["id"])
            if worker:
                worker.join(timeout=3)
            self.assertEqual(self.application.jobs.get(job["id"])["state"], "error")
            stop.assert_not_called()
        self.assertFalse(self.application.generation_lock.locked())


if __name__ == "__main__":
    unittest.main()
