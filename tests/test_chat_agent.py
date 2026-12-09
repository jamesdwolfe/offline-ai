"""Original conversation and agent improvements; isolated data and explicit model fixtures."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import app
import test_app
import test_features
from local_agent import Workspace, run_agent
from local_jobs import FeatureError, Jobs
from local_media import Media


class BranchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="offline-ai-branches-")
        self.store = app.Store(Path(self.temp.name))
        self.media = Media(self.store)
        self.chat = self.store.create_chat()["id"]

    def tearDown(self):
        self.temp.cleanup()

    def message(self, role, content, **extra):
        message = {"id": app.identifier(), "role": role, "content": content,
                   "created": time.time(), "state": "complete", **extra}
        self.store.save_message(self.chat, message)
        return message

    def test_edit_preserves_original_and_clones_attached_files(self):
        upload = test_app.upload("notes.custom", b"PRIVATE-REFERENCE")
        self.store.add_upload(self.chat, upload)
        user = self.message("user", "Original", attachment_ids=[upload["id"]])
        self.message("assistant", "Old answer")
        branch = self.store.branch_chat(self.chat, {"message_id": user["id"], "content": "Edited"})
        self.assertEqual(len(branch["messages"]), 1)
        self.assertEqual(branch["messages"][0]["content"], "Edited")
        self.assertEqual(branch["title"], "Branch: Edited")
        self.assertNotEqual(branch["messages"][0]["id"], user["id"])
        self.assertNotEqual(branch["messages"][0]["attachment_ids"], [upload["id"]])
        self.assertEqual(self.store.chat(self.chat)["messages"][0]["content"], "Original")
        self.store.delete_chat(self.chat)
        self.assertIn("PRIVATE-REFERENCE", app.model_messages(self.store, branch["id"], app.DEFAULTS)[0]["content"][1]["text"])

    def test_retry_branch_keeps_old_answer_and_later_messages(self):
        user = self.message("user", "Question")
        answer = self.message("assistant", "First answer")
        self.message("user", "Later question")
        branch = self.store.branch_chat(self.chat, {"message_id": answer["id"], "mode": "before"})
        self.assertEqual([message["content"] for message in branch["messages"]], [user["content"]])
        self.assertEqual(len(self.store.chat(self.chat)["messages"]), 3)

    def test_agent_branch_is_detached_and_never_creates_a_job(self):
        self.message("user", "Create a file")
        answer = self.message("assistant", "Created", job_id="old-job", job_kind="agent",
                              changes=[{"path": "result.txt", "verified": True}])
        branch = self.store.branch_chat(self.chat, {"message_id": answer["id"]})
        self.assertNotIn("job_id", branch["messages"][-1])
        self.assertEqual(branch["messages"][-1]["job_kind"], "agent")
        self.assertEqual(Jobs(self.store).list(), [])
        self.assertFalse((self.store.directory / "workspaces" / branch["id"]).exists())

    def test_media_branches_survive_original_deletion_without_file_duplication(self):
        self.media.directory.mkdir()
        file = self.media.directory / "source.png"
        file.write_bytes(b"image fixture")
        asset = {"id": "asset", "filename": file.name, "url": "/assets/asset", "mime": "image/png", "size": 13}
        with self.store.connection() as db:
            db.execute("INSERT INTO media_assets VALUES (?, ?, ?)", ("asset", self.chat, json.dumps(asset)))
        answer = self.message("assistant", "", assets=[asset], job_kind="image")
        branch = self.store.branch_chat(self.chat, {"message_id": answer["id"]})
        clone = branch["messages"][0]["assets"][0]
        self.assertNotEqual(clone["id"], asset["id"])
        self.media.remove_chat_files(self.chat)
        self.store.delete_chat(self.chat)
        self.assertTrue(file.is_file())
        self.assertEqual(self.media.asset(clone["id"])[1], file)
        self.media.remove_chat_files(branch["id"])
        self.store.delete_chat(branch["id"])
        self.assertFalse(file.exists())

    def test_invalid_branch_is_atomic(self):
        user = self.message("user", "Original")
        for body in ({"message_id": "other"}, {"message_id": user["id"], "mode": "invalid"},
                     {"message_id": user["id"], "content": ""},
                     {"message_id": user["id"], "content": "x" * 100001}):
            with self.subTest(body=str(body)[:100]), self.assertRaises(app.AppError):
                self.store.branch_chat(self.chat, body)
        self.assertEqual(len(self.store.chats()), 1)

    def test_missing_media_rolls_back_entire_branch(self):
        answer = self.message("assistant", "", assets=[{"id": "missing"}])
        with self.assertRaises(app.AppError):
            self.store.branch_chat(self.chat, {"message_id": answer["id"]})
        self.assertEqual(len(self.store.chats()), 1)

    def test_running_message_cannot_be_branched(self):
        answer = self.message("assistant", "In progress", state="streaming")
        with self.assertRaises(app.AppError):
            self.store.branch_chat(self.chat, {"message_id": answer["id"]})


class BranchHTTPTests(unittest.TestCase):
    def setUp(self):
        self.http = test_app.HTTPTests()
        self.http.setUp()
        self.application, self.chat = self.http.application, self.http.chat
        self.user = {"id": "user", "role": "user", "content": "Question",
                     "state": "complete", "created": time.time()}
        self.application.store.save_message(self.chat, self.user)

    def tearDown(self):
        self.application.jobs.close()
        self.http.tearDown()

    def test_branch_requires_auth_and_honors_generation_lock(self):
        endpoint = f"/api/chats/{self.chat}/branch"
        self.assertEqual(self.http.request(endpoint, {"message_id": "user"}, auth=False)[0], 403)
        with self.application.generation_lock:
            self.assertEqual(self.http.request(endpoint, {"message_id": "user"})[0], 409)
        status, raw, _ = self.http.request(endpoint, {"message_id": "user"})
        self.assertEqual(status, 201)
        self.assertNotEqual(json.loads(raw)["id"], self.chat)

    def test_respond_to_does_not_duplicate_the_user_message(self):
        reply = test_app.FakeConnection(b'data: {"choices":[{"delta":{"content":"Answer"}}]}\n\ndata: [DONE]\n\n')
        status, _, _ = self.http.stream_with_fake(reply, {"respond_to": "user"})
        self.assertEqual(status, 200)
        messages = self.application.store.chat(self.chat)["messages"]
        self.assertEqual([message["role"] for message in messages], ["user", "assistant"])
        self.assertEqual(messages[-1]["content"], "Answer")
        self.assertEqual(self.http.stream_with_fake(reply, {"respond_to": "user"})[0], 409)
        self.assertEqual(len(self.application.store.chat(self.chat)["messages"]), 2)

    def test_stale_respond_to_and_job_retry_do_not_modify_history(self):
        self.assertEqual(self.http.stream_with_fake(test_app.FakeConnection(b""), {"respond_to": "other"})[0], 409)
        self.application.store.save_message(self.chat, {
            "id": "agent", "role": "assistant", "content": "Done", "state": "complete",
            "created": time.time(), "job_id": "job", "job_kind": "agent",
        })
        self.assertEqual(self.http.stream_with_fake(test_app.FakeConnection(b""), {"retry": True})[0], 400)
        self.assertEqual(len(self.application.store.chat(self.chat)["messages"]), 2)


class AgentImprovementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="offline-ai-agent-improvements-")
        self.root = Path(self.temp.name)
        self.store = app.Store(self.root / "data")
        self.workspace = Workspace(self.root / "workspace", self.root / "backups")
        self.workspace.root.mkdir()
        self.context = test_features.Context()
        self.settings = {**app.DEFAULTS, "agent_workspace": str(self.workspace.root)}
        self.chat = self.store.create_chat()["id"]
        self.store.projects.save(self.chat, {"workspace": str(self.workspace.root)})

    def tearDown(self):
        self.temp.cleanup()

    def tool(self, name, **arguments):
        return self.workspace.execute(self.context, name, arguments)

    def call(self, name, **arguments):
        return {"tool_calls": [{"id": app.identifier(), "function": {
            "name": name, "arguments": json.dumps(arguments)}}]}

    def test_read_ranges_are_explicit_and_do_not_mutate_files(self):
        target = self.workspace.root / "long.txt"
        target.write_text("".join(f"line {number}\n" for number in range(1, 451)))
        result = self.tool("read_file", path="long.txt", start_line=201, line_count=100)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["next_line"], 301)
        self.assertEqual(result["total_lines"], 450)
        self.assertTrue(result["content"].startswith("line 201\n"))
        self.assertEqual(len(result["content"].splitlines()), 100)
        for start, count in ((0, 100), (1, True), (True, 10), (1, 401)):
            with self.assertRaises(FeatureError):
                self.tool("read_file", path="long.txt", start_line=start, line_count=count)

    def test_targeted_edit_requires_a_read_and_keeps_backup_and_diff(self):
        target = self.workspace.root / "code.py"
        target.write_text("before\nvalue = 1\nafter\n")
        with self.assertRaisesRegex(FeatureError, "Read"):
            self.tool("edit_file", path="code.py", old_text="value = 1", new_text="value = 2")
        self.tool("read_file", path="code.py")
        result = self.tool("edit_file", path="code.py", old_text="value = 1", new_text="value = 2")
        self.assertEqual(target.read_text(), "before\nvalue = 2\nafter\n")
        self.assertTrue(result["backup_saved"])
        self.assertIn("value = 1", next((self.root / "backups").iterdir()).read_text())
        self.assertEqual(self.context.values["changes"][0]["added"], 1)
        self.assertEqual(self.context.values["changes"][0]["removed"], 1)
        self.assertIn("-value = 1", self.context.events[0]["detail"])

    def test_stale_read_cannot_overwrite_external_changes(self):
        target = self.workspace.root / "code.py"
        target.write_text("original")
        self.tool("read_file", path="code.py")
        target.write_text("user edit")
        for tool in ("edit_file", "write_file"):
            with self.assertRaisesRegex(FeatureError, "changed"):
                self.tool(tool, path="code.py", old_text="original", new_text="agent", content="agent")
        self.assertEqual(target.read_text(), "user edit")

    def test_ambiguous_edit_requires_explicit_replace_all(self):
        target = self.workspace.root / "code.py"
        target.write_text("same\nsame\n")
        self.tool("read_file", path="code.py")
        with self.assertRaisesRegex(FeatureError, "exactly once"):
            self.tool("edit_file", path="code.py", old_text="same", new_text="new")
        self.tool("edit_file", path="code.py", old_text="same", new_text="new", replace_all=True)
        self.assertEqual(target.read_text(), "new\nnew\n")

    def test_task_list_is_bounded_and_has_one_current_task(self):
        tasks = [{"text": "Read", "status": "complete"}, {"text": "Edit", "status": "in_progress"}]
        self.tool("update_plan", tasks=tasks)
        self.assertEqual(self.context.values["tasks"], tasks)
        for invalid in ([], tasks * 5, [{"text": "One", "status": "in_progress"}] * 2,
                        [{"text": "Bad", "status": "unknown"}], [{"text": " ", "status": "pending"}]):
            with self.assertRaises(FeatureError):
                self.tool("update_plan", tasks=invalid)

    def test_agent_recovers_from_tool_error_and_verifies_targeted_edit(self):
        target = self.workspace.root / "code.py"
        target.write_text("value = 1\n")
        replies = [
            self.call("read_file", path="code.py"), {"content": "Plan: update value."},
            self.call("edit_file", path="code.py", old_text="missing", new_text="value = 2"),
            self.call("edit_file", path="code.py", old_text="value = 1", new_text="value = 2"),
            {"content": "Updated"}, {"content": "Verified"},
        ]
        with patch("local_agent.model_turn", side_effect=replies):
            result = run_agent(self.context, None, self.store, self.settings, self.chat,
                               [{"role": "user", "content": "Update value"}])
        self.assertEqual(result["content"], "Verified")
        self.assertEqual(target.read_text(), "value = 2\n")
        self.assertTrue(self.context.values["changes"][0]["verified"])
        self.assertEqual(self.context.values["verified_files"], ["code.py"])
        self.assertEqual(self.context.values["phase"], "Review")
        self.assertEqual(self.context.values["tool_count"], 3)
        self.assertTrue(any(event["title"] == "edit_file failed" for event in self.context.events))

    def test_checklist_alone_cannot_finish_work(self):
        replies = [{"content": "Plan"}, self.call("update_plan", tasks=[{"text": "Write", "status": "complete"}]),
                   {"content": "Done"}, {"content": "Done"}]
        with patch("local_agent.model_turn", side_effect=replies), self.assertRaisesRegex(FeatureError, "required tool"):
            run_agent(self.context, None, self.store, self.settings, self.chat, [])

    def test_missing_work_tool_gets_one_corrective_turn_within_budget(self):
        replies = [{"content": "Plan"}, {"content": "Already checked"},
                   self.call("list_files", path="."), {"content": "Checked"}, {"content": "Reviewed"}]
        with patch("local_agent.model_turn", side_effect=replies) as turn:
            result = run_agent(self.context, None, self.store, self.settings, self.chat, [])
        self.assertEqual(result["content"], "Reviewed")
        self.assertEqual(turn.call_count, 5)
        self.assertEqual(self.context.values["turn"], 5)
        self.assertEqual(self.context.values["tool_count"], 1)
        self.assertEqual(sum(event["title"] == "Correcting missing tool call" for event in self.context.events), 1)

    def test_recording_plan_advances_to_work_without_checklist_loop(self):
        replies = [self.call("update_plan", tasks=[{"text": "Inspect files", "status": "pending"}]),
                   self.call("list_files", path="."), {"content": "Checked"}, {"content": "Reviewed"}]
        with patch("local_agent.model_turn", side_effect=replies) as turn:
            result = run_agent(self.context, None, self.store, self.settings, self.chat, [])
        self.assertEqual(result["content"], "Reviewed")
        self.assertEqual(turn.call_count, 4)
        work_tools = {tool["function"]["name"] for tool in turn.call_args_list[1].args[4]}
        self.assertNotIn("update_plan", work_tools)
        self.assertEqual([event["title"] for event in self.context.events
                          if event["title"] in ("Plan", "Work", "Review")], ["Plan", "Work", "Review"])

    def test_recovery_has_a_fixed_limit(self):
        replies = [{"content": "Plan"}] + [
            self.call("edit_file", path=f"missing-{index}.txt", old_text="x", new_text="y") for index in range(4)]
        with patch("local_agent.model_turn", side_effect=replies), self.assertRaisesRegex(FeatureError, "repeated tool errors"):
            run_agent(self.context, None, self.store, self.settings, self.chat, [])

    def test_prior_execution_record_includes_partial_changes_without_replaying(self):
        self.store.save_message(self.chat, {
            "id": "previous", "role": "assistant", "created": time.time(), "state": "stopped",
            "content": "", "job_kind": "agent", "task": "Create result.txt",
            "changes": [{"path": "result.txt", "verified": False}], "workspace": str(self.workspace.root),
        })
        replies = [{"content": "Plan"}, self.call("list_files", path="."), {"content": "Work"}, {"content": "Review"}]
        with patch("local_agent.model_turn", side_effect=replies) as turn:
            run_agent(self.context, None, self.store, self.settings, self.chat,
                      [{"role": "user", "content": "Continue the previous task"}])
        system = turn.call_args.args[2][0]["content"]
        self.assertIn("Prior run record", system)
        self.assertIn("result.txt", system)
        self.assertFalse((self.workspace.root / "result.txt").exists())

    def test_job_message_preserves_structured_progress_after_restart(self):
        jobs = Jobs(self.store)
        try:
            job = jobs.submit("agent", "Fixture", lambda context: {
                "content": "Done", "phase": "Review", "turn": 4, "turn_limit": 12,
                "tasks": [{"text": "Read", "status": "complete"}],
                "changes": [{"path": "a.txt", "verified": True}], "tool_count": 2,
            }, self.chat, "reply")
            deadline = time.monotonic() + 3
            while jobs.get(job["id"])["state"] not in ("complete", "error", "cancelled") and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(jobs.get(job["id"])["state"], "complete")
            saved = self.store.chat(self.chat)["messages"][0]
            self.assertEqual(saved["job_kind"], "agent")
            self.assertEqual(saved["phase"], "Review")
            self.assertTrue(saved["changes"][0]["verified"])
            self.assertEqual(saved["tasks"][0]["status"], "complete")
            self.assertEqual(Jobs(self.store).get(job["id"])["tool_count"], 2)
        finally:
            jobs.close()


if __name__ == "__main__":
    unittest.main()
