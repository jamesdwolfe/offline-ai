"""Isolated projects, execution evidence, checkpoints, queue recovery, and PDFs."""
import base64
import importlib.util
import json
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch
import zlib

import app
from local_agent import run_agent
from local_documents import extract_pdf
from local_jobs import FeatureError
from local_projects import inventory
from test_features import LocalTest


def pdf_fixture(text="Local PDF reference PDF-384. This is searchable page text.", scanned=False, pages=1, scan_text=""):
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    children = []
    for index in range(pages):
        page_id = len(objects) + 1
        children.append(f"{page_id} 0 R")
        if scanned:
            width, height = (400, 110) if scan_text else (100, 100)
            pixels = bytearray(bytes([255, 255, 255] if scan_text else [240, 30, 30]) * width * height)
            patterns = {
                "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
                "C": ["01111", "10000", "10000", "10000", "10000", "10000", "01111"],
                "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
                "N": ["10001", "11001", "11001", "10101", "10011", "10011", "10001"],
                "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
                "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
                "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
            }
            for offset, letter in enumerate(scan_text):
                for y, row in enumerate(patterns[letter]):
                    for x, value in enumerate(row):
                        if value == "1":
                            for dy in range(8):
                                for dx in range(8):
                                    position = ((25 + y * 8 + dy) * width + 20 + offset * 48 + x * 8 + dx) * 3
                                    pixels[position:position + 3] = b"\0\0\0"
            image = zlib.compress(pixels)
            objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Resources << /XObject << /Im0 {page_id+2} 0 R >> >> /Contents {page_id+1} 0 R >>".encode())
            content = f"q {width} 0 0 {height} 0 0 cm /Im0 Do Q".encode()
            objects.append(b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream")
            objects.append(f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode /Length ".encode()
                           + str(len(image)).encode() + b" >>\nstream\n" + image + b"\nendstream")
        else:
            objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 700 300] /Resources << /Font << /F1 3 0 R >> >> /Contents {page_id+1} 0 R >>".encode())
            content = ("BT /F1 16 Tf 20 200 Td (" + text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") Tj ET").encode()
            objects.append(b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(children)}] /Count {pages} >>".encode()
    data = b"%PDF-1.4\n"
    offsets = [0]
    for index, value in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{index} 0 obj\n".encode() + value + b"\nendobj\n"
    position = len(data)
    data += f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode()
    data += b"".join(f"{offset:010} 00000 n \n".encode() for offset in offsets[1:])
    return data + f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{position}\n%%EOF\n".encode()


class ProjectTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.chat = self.store.create_chat()["id"]
        self.projects = self.store.projects
        self.workspace = self.projects.workspace(self.chat)

    def test_chats_have_distinct_persistent_project_folders(self):
        other = self.store.create_chat()["id"]
        self.assertNotEqual(self.projects.get(self.chat)["workspace"], self.projects.get(other)["workspace"])
        self.projects.save(self.chat, {"instructions": "Keep code readable."})
        reopened = app.Store(self.store.directory)
        self.assertEqual(reopened.projects.get(self.chat)["instructions"], "Keep code readable.")
        self.assertEqual(reopened.projects.get(self.chat)["workspace"], str(self.workspace.root))

    def test_global_workspace_change_does_not_retarget_existing_project(self):
        self.store.save_settings({**app.DEFAULTS, "agent_workspace": str(self.root)})
        self.assertEqual(self.projects.get(self.chat)["workspace"], str(self.workspace.root))
        other = self.store.create_chat()["id"]
        self.assertEqual(self.projects.get(other)["workspace"], str(self.root.resolve()))

    def test_file_listing_rejects_traversal_hidden_paths_and_symlinks(self):
        (self.workspace.root / ".env").write_text("secret")
        (self.workspace.root / "outside").symlink_to(self.root)
        (self.workspace.root / "docs").mkdir()
        (self.workspace.root / "docs" / "a.txt").write_text("hello")
        self.assertEqual([f["path"] for f in self.projects.files(self.chat)["files"]], ["docs"])
        for path in ("../", ".env", "outside/data", "C:/outside"):
            with self.subTest(path=path), self.assertRaises(FeatureError):
                self.projects.files(self.chat, path)

    def test_references_are_bounded_snapshots_not_live_reads(self):
        target = self.workspace.root / "notes with spaces.txt"
        target.write_text("one\ntwo\nthree")
        refs = self.projects.references(self.chat, 'Inspect @"notes with spaces.txt:2-3" and @"notes with spaces.txt:2-3"')
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["content"], "two\nthree")
        self.store.save_message(self.chat, {"id": "u", "role": "user", "content": "Inspect", "references": refs,
                                           "created": time.time(), "state": "complete"})
        target.write_text("changed")
        context = app.model_messages(self.store, self.chat, app.DEFAULTS)
        self.assertIn("two\nthree", context[0]["content"][1]["text"])
        self.assertNotIn("changed", context[0]["content"][1]["text"])
        with self.assertRaises(FeatureError):
            self.projects.references(self.chat, "@../data/chats.sqlite3")

    def test_edit_branch_refreshes_references_without_mutating_original(self):
        (self.workspace.root / "old.py").write_text("old data")
        (self.workspace.root / "new.py").write_text("new data")
        original = {"id": "original", "role": "user", "content": "Read @old.py", "created": time.time(),
                    "state": "complete", "references": self.projects.references(self.chat, "Read @old.py")}
        self.store.save_message(self.chat, original)
        branch = self.store.branch_chat(self.chat, {"message_id": "original", "content": "Read @new.py"})
        self.assertEqual(branch["messages"][-1]["references"][0]["content"], "new data")
        self.assertEqual(branch["messages"][-1]["references"][0]["path"], "new.py")
        self.assertEqual(self.store.chat(self.chat)["messages"][-1], original)
        self.assertNotEqual(self.projects.get(branch["id"])["workspace"], str(self.workspace.root))
        count = len(self.store.chats())
        with self.assertRaises(FeatureError):
            self.store.branch_chat(self.chat, {"message_id": "original", "content": "Read @missing.py"})
        self.assertEqual(len(self.store.chats()), count)

    def test_long_references_require_explicit_range_and_missing_files_fail(self):
        (self.workspace.root / "long.txt").write_text("line\n" * 401)
        with self.assertRaises(FeatureError):
            self.projects.references(self.chat, "@long.txt")
        self.assertEqual(self.projects.references(self.chat, "@long.txt:1-10")[0]["end_line"], 10)
        self.assertEqual(self.projects.references(self.chat, "What is in @long.txt:1-10?")[0]["end_line"], 10)
        self.assertEqual(self.projects.references(self.chat, "Email person@example.com"), [])
        with self.assertRaises(FeatureError):
            self.projects.references(self.chat, "@missing.py")

    def test_project_check_schema_does_not_accept_shell_strings(self):
        for value in (["python3 test.py"], [{"name": "Bad", "argv": "python3 test.py"}],
                      [{"name": "Bad", "argv": []}], [{"name": "Bad", "argv": [""]}]):
            with self.subTest(value=value), self.assertRaises(FeatureError):
                self.projects.save(self.chat, {"checks": value})

    def check_job(self, script, enabled=True):
        self.projects.save(self.chat, {"checks": [{"name": "Unit tests", "argv": [sys.executable, "-c", script]}]})
        job = self.jobs.submit("agent", "Checks", lambda context:
                              self.projects.run_checks(context, self.chat, enabled), self.chat, app.identifier())
        return self.wait(job)

    def test_real_checks_record_exit_output_and_input_hash(self):
        (self.workspace.root / "input.txt").write_text("version one")
        result = self.check_job("print('ACTUAL-CHECK')")
        self.assertTrue(result["passed"])
        check = result["checks"][0]
        self.assertEqual(check["state"], "passed")
        self.assertEqual(check["exit_code"], 0)
        self.assertEqual(check["output"], "ACTUAL-CHECK\n")
        self.assertEqual(check["input_sha256"], inventory(self.workspace.root)["sha256"])
        self.assertEqual(self.store.chat(self.chat)["messages"][-1]["checks"], result["checks"])

    def test_failed_and_disabled_checks_never_claim_success(self):
        failed = self.check_job("raise SystemExit(5)")
        self.assertFalse(failed["passed"])
        self.assertEqual(failed["checks"][0]["exit_code"], 5)
        disabled = self.check_job("raise RuntimeError('must not run')", False)
        self.assertFalse(disabled["passed"])
        self.assertEqual(disabled["checks"][0]["state"], "not_run")
        self.assertNotIn("commands", disabled)

    def test_check_that_changes_inputs_is_unresolved(self):
        result = self.check_job("from pathlib import Path; Path('new.py').write_text('changed')")
        self.assertFalse(result["passed"])
        self.assertEqual(result["checks"][0]["state"], "unresolved")

    def test_empty_unittest_suite_is_not_reported_as_passing_tests(self):
        (self.workspace.root / "tests").mkdir()
        self.projects.save(self.chat, {"checks": [{"name": "Tests", "argv": [
            sys.executable, "-m", "unittest", "discover", "-s", "tests"]}]})
        result = self.wait(self.jobs.submit("agent", "Checks", lambda context:
                                           self.projects.run_checks(context, self.chat, True)))
        self.assertEqual(result["checks"][0]["exit_code"], 0)
        self.assertEqual(result["checks"][0]["state"], "unresolved")
        self.assertFalse(result["passed"])

    def test_checkpoint_records_pending_intent_and_detects_changed_files(self):
        target = self.workspace.root / "value.txt"
        target.write_text("before")
        def task(context):
            context.update(task="Change value")
            checkpoint = self.projects.checkpoint(context, self.chat, "Work",
                                                  {"tool": "run_command", "arguments": {"argv": ["never-run"]}})
            return {"checkpoint": checkpoint}
        result = self.wait(self.jobs.submit("agent", "Record", task, self.chat, "reply"))
        saved = result["checkpoint"]
        self.assertEqual(saved["state"], "action_pending")
        target.write_text("after")
        resumed = self.projects.resume_context(self.chat, saved["id"])
        self.assertEqual(resumed["changed_since_checkpoint"], ["value.txt"])
        self.assertEqual(resumed["pending"]["arguments"]["argv"], ["never-run"])
        self.assertNotIn("commands", result)
        other = self.store.create_chat()["id"]
        with self.assertRaises(FeatureError):
            self.projects.resume_context(other, saved["id"])
        self.projects.save(self.chat, {"workspace": str(self.root)})
        with self.assertRaisesRegex(FeatureError, "folder"):
            self.projects.resume_context(self.chat, saved["id"])

    def test_search_matches_message_content_and_treats_wildcards_literally(self):
        self.store.save_message(self.chat, {"id": "search", "role": "assistant", "content": "A rare TOKEN-593 and 10%.",
                                           "created": time.time(), "state": "complete"})
        found = self.store.chats("token-593")
        self.assertEqual(found[0]["match_id"], "search")
        self.assertEqual(self.store.chats("_TOKEN"), [])
        self.assertEqual(len(self.store.chats("10%")), 1)
        self.assertEqual(self.store.chats("not found"), [])

    def test_queue_edit_cancel_ownership_and_restart_do_not_replay(self):
        key = self.projects.enqueue(self.chat, {"kind": "agent", "content": "First"})
        self.projects.queue_action(self.chat, key, "edit", "Updated")
        self.assertEqual(self.projects.queue(self.chat)[0]["content"], "Updated")
        with self.assertRaises(FeatureError):
            self.projects.queue_action(self.store.create_chat()["id"], key, "cancel")
        reopened = app.Store(self.store.directory)
        self.assertEqual(reopened.projects.queue(self.chat)[0]["state"], "paused")
        reopened.projects.queue_action(self.chat, key, "resume")
        self.assertEqual(reopened.projects.claim()["id"], key)
        reopened = app.Store(self.store.directory)
        self.assertEqual(reopened.projects.queue(self.chat)[0]["state"], "interrupted")
        with self.assertRaises(FeatureError):
            reopened.projects.queue_action(self.chat, key, "resume")

    def test_retried_queue_request_does_not_duplicate_work(self):
        body = {"kind": "chat", "content": "Once", "request_id": "one-request"}
        first = self.projects.enqueue(self.chat, body)
        self.assertEqual(self.projects.enqueue(self.chat, body), first)
        self.assertEqual(len(self.projects.queue(self.chat)), 1)
        with self.assertRaises(FeatureError):
            self.projects.enqueue(self.chat, {**body, "content": "Different"})

    def test_delete_chat_cascades_metadata_but_preserves_workspace(self):
        (self.workspace.root / "keep.txt").write_text("user work")
        self.projects.enqueue(self.chat, {"kind": "chat", "content": "queued"})
        self.store.delete_chat(self.chat)
        self.assertEqual(self.projects.queue(), [])
        self.assertTrue((self.workspace.root / "keep.txt").is_file())

    def test_agent_checks_repair_once_without_weakening_evaluator(self):
        target = self.workspace.root / "value.txt"
        target.write_text("bad")
        self.projects.save(self.chat, {"checks": [{"name": "Value", "argv": [
            sys.executable, "-c", "from pathlib import Path; assert Path('value.txt').read_text() == 'good'"]}]})
        def call(name, **arguments):
            return {"tool_calls": [{"id": app.identifier(), "function": {"name": name, "arguments": json.dumps(arguments)}}]}
        replies = [{"content": "Plan"}, call("read_file", path="value.txt"), {"content": "Work"},
                   call("write_file", path="value.txt", content="good"), {"content": "Fixed"}, {"content": "Reviewed"}]
        with patch("local_agent.model_turn", side_effect=replies):
            job = self.jobs.submit("agent", "Fix", lambda context: run_agent(
                context, None, self.store, {**app.DEFAULTS, "agent_commands": True}, self.chat,
                [{"role": "user", "content": "Make value good and verify."}]), self.chat, "reply")
            result = self.wait(job)
        self.assertEqual(result["state"], "complete", result.get("error"))
        self.assertEqual(target.read_text(), "good")
        self.assertEqual(result["checks"][0]["state"], "passed")
        self.assertEqual([c["exit_code"] for c in result["commands"]], [1, 0])
        self.assertTrue(self.projects.checkpoints(self.chat))

    def test_checkpoint_continuation_supplies_changes_without_replaying_command(self):
        target = self.workspace.root / "note.txt"
        target.write_text("before")
        first = self.wait(self.jobs.submit("agent", "Checkpoint", lambda context: {
            "checkpoint": self.projects.checkpoint(context, self.chat, "Work", {
                "tool": "run_command", "arguments": {"argv": ["never-replay-this"]}})}, self.chat, "first"))
        target.write_text("user change")
        resume = self.projects.resume_context(self.chat, first["checkpoint"]["id"])
        replies = iter([{"content": "Inspect"}, {"tool_calls": [{"id": "read", "function": {
            "name": "read_file", "arguments": '{"path":"note.txt"}'}}]}, {"content": "Read"}, {"content": "Reviewed"}])
        systems = []
        def model(*args, **kwargs):
            systems.append(args[2][0]["content"])
            return next(replies)
        def task(context):
            context.resume_checkpoint = resume
            return run_agent(context, None, self.store, {**app.DEFAULTS, "agent_commands": True}, self.chat,
                             [{"role": "user", "content": "Continue by inspecting the checkpoint."}])
        with patch("local_agent.model_turn", side_effect=model):
            result = self.wait(self.jobs.submit("agent", "Continue", task, self.chat, "second"))
        self.assertEqual(result["state"], "complete", result.get("error"))
        self.assertIn("never-replay-this", systems[0])
        self.assertIn('"changed_since_checkpoint": ["note.txt"]', systems[0])
        self.assertEqual(result["commands"], [])
        self.assertEqual(target.read_text(), "user change")

    def test_detected_checks_are_suggestions_not_execution(self):
        (self.workspace.root / "package.json").write_text('{"scripts":{"test":"echo test","lint":"echo lint"}}')
        (self.workspace.root / "tests").mkdir()
        (self.workspace.root / "tests" / "test_example.py").write_text("pass")
        suggestions = self.projects.suggest_checks(self.chat)
        self.assertEqual([item["name"] for item in suggestions], ["Test", "Lint", "Python tests"])
        self.assertEqual(self.projects.get(self.chat)["checks"], [])
        self.assertEqual(self.jobs.list(), [])

    def test_shutdown_waits_for_completion_callback_and_rejects_new_jobs(self):
        entered, release, closed = threading.Event(), threading.Event(), threading.Event()
        def finalize():
            entered.set()
            release.wait(2)
        job = self.jobs.submit("agent", "Close", lambda context: {"content": "Done"}, finalizer=finalize)
        self.wait(job)
        self.assertTrue(entered.wait(1))
        def close():
            self.jobs.close()
            closed.set()
        closer = threading.Thread(target=close)
        closer.start()
        try:
            self.assertFalse(closed.wait(0.05))
        finally:
            release.set()
            closer.join(3)
        self.assertTrue(closed.is_set())
        self.assertEqual(self.jobs.threads, {})
        with self.assertRaisesRegex(FeatureError, "shutting down"):
            self.jobs.submit("agent", "Must not launch", lambda context: {})


class QueueExecutionTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.application = app.Application(self.root / "application")
        self.application.runtime.status = lambda settings: {"state": "ready", "vision": True}
        self.chat = self.application.store.create_chat()["id"]

    def tearDown(self):
        self.application.closing = True
        self.application.jobs.close()
        super().tearDown()

    def await_queue(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            rows = self.application.store.projects.queue(self.chat)
            if all(row["state"] not in ("queued", "running", "starting") for row in rows):
                return rows
            threading.Event().wait(0.01)
        self.fail("Queue did not settle.")

    def test_followups_run_serially_and_are_persisted(self):
        seen = []
        def model(runtime, context, messages, settings, tools):
            seen.append(messages[-1]["content"][0]["text"])
            return {"content": "Answer " + seen[-1]}
        projects = self.application.store.projects
        self.application.generation_lock.acquire()
        for text in ("first", "second"):
            projects.enqueue(self.chat, {"kind": "chat", "content": text})
        with patch("app.model_turn", side_effect=model):
            self.application.finish_generation()
            rows = self.await_queue()
        self.assertEqual(seen, ["first", "second"])
        self.assertEqual([r["state"] for r in rows], ["complete", "complete"])
        self.assertEqual(len(self.application.store.chat(self.chat)["messages"]), 4)

    def test_queue_failure_pauses_remaining_items(self):
        projects = self.application.store.projects
        self.application.generation_lock.acquire()
        for text in ("failure", "do not run"):
            projects.enqueue(self.chat, {"kind": "chat", "content": text})
        with patch("app.model_turn", side_effect=FeatureError("actual failure")):
            self.application.finish_generation()
            rows = self.await_queue()
        self.assertEqual([r["state"] for r in rows], ["error", "paused"])
        self.assertIn("actual failure", rows[0]["error"])

    def test_public_completion_waits_for_execution_lock_release(self):
        entered, release = threading.Event(), threading.Event()
        finish = self.application.finish_generation
        def slow_finish():
            entered.set()
            release.wait(3)
            finish()
        with patch("app.model_turn", return_value={"content": "Done"}), \
                patch.object(self.application, "finish_generation", side_effect=slow_finish):
            self.application.store.projects.enqueue(self.chat, {"kind": "chat", "content": "A queued task"})
            self.application.pump_queue()
            try:
                self.assertTrue(entered.wait(2))
                row = self.application.store.projects.queue(self.chat)[0]
                self.assertEqual(row["state"], "complete")
                self.assertTrue(self.application.generation_lock.locked())
                public = self.application.jobs.public(row["job_id"])
                self.assertEqual(public["state"], "running")
                self.assertEqual(public["stage"], "Finishing")
                self.assertEqual(self.application.queue_snapshot(self.chat)[0]["state"], "running")
                thread = self.application.jobs.threads[row["job_id"]]
            finally:
                release.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(self.application.jobs.public(row["job_id"])["state"], "complete")
            self.assertEqual(self.application.queue_snapshot(self.chat)[0]["state"], "complete")
            self.assertFalse(self.application.generation_lock.locked())


@__import__("unittest").skipUnless(importlib.util.find_spec("pypdfium2"), "Install requirements.txt for real PDF tests")
class PdfTests(LocalTest):
    def test_embedded_text_has_page_citations(self):
        result = extract_pdf(pdf_fixture(pages=2))
        self.assertEqual(result["page_count"], 2)
        self.assertIn("[Page 2]", result["content"])
        self.assertIn("PDF-384", result["content"])
        self.assertFalse(result["needs_vision"])

    def test_embedded_text_over_old_character_cap_is_not_truncated(self):
        text = "Local PDF paragraph " * 1500
        result = extract_pdf(pdf_fixture(text=text, pages=4))
        self.assertGreater(len(result["content"]), 100000)
        self.assertIn("[Page 4]", result["content"])
        self.assertIn("Local PDF paragraph", result["content"][-100:])

    def test_scanned_pages_are_rendered_locally_for_vision(self):
        result = extract_pdf(pdf_fixture(scanned=True))
        self.assertTrue(result["needs_vision"])
        self.assertEqual(result["scans"][0]["page"], 1)
        self.assertTrue(base64.b64decode(result["scans"][0]["content"].split(",")[1]).startswith(b"\x89PNG"))
        self.assertEqual(result["page_info"], [{"page": 1, "method": "vision"}])

    def test_pdf_upload_worker_and_model_context_keep_page_identity(self):
        chat = self.store.create_chat()["id"]
        attachment = app.parse_upload({"name": "scan.pdf", "data": base64.b64encode(pdf_fixture(scanned=True)).decode()})
        self.store.add_upload(chat, attachment)
        self.store.save_message(chat, {"id": "pdf", "role": "user", "content": "Read this page",
                                      "created": time.time(), "attachment_ids": [attachment["id"]]})
        parts = app.model_messages(self.store, chat, app.DEFAULTS)[0]["content"]
        self.assertIn("Scanned page 1 of scan.pdf", parts[-2]["text"])
        self.assertEqual(parts[-1]["type"], "image_url")
        self.assertNotIn("scans", app.public_attachment(attachment))
        self.assertNotIn("content", app.public_attachment(attachment))

    def test_page_and_scan_limits_are_explicit_not_silent_truncation(self):
        with self.assertRaises(FeatureError):
            extract_pdf(pdf_fixture(pages=21))
        selected = extract_pdf(pdf_fixture(pages=21), 10, 12)
        self.assertEqual(selected["selected_pages"], [10, 12])
        self.assertEqual(len(selected["page_info"]), 3)
        with self.assertRaises(FeatureError):
            extract_pdf(pdf_fixture(scanned=True, pages=9))
        for raw in (b"%PDF-1.4 broken", b"not a pdf"):
            with self.assertRaises(FeatureError):
                extract_pdf(raw)
