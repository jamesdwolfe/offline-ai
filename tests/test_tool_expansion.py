"""Real local tools and subprocesses, with explicit model fixtures for orchestration."""
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

import app
from local_agent import ChatTools, Workspace, available_tools, executed_python, run_agent
from local_jobs import FeatureError
from local_toolkit import EXTRA_TOOLS, GROUPS, digest, output_checks, python_executable
from test_features import Context, LocalTest


def call(tool_name, **arguments):
    return {"tool_calls": [{"id": app.identifier(), "function": {
        "name": tool_name, "arguments": json.dumps(arguments)}}]}


class ExpandedToolsTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.chat = self.store.create_chat()["id"]
        self.workspace = self.store.projects.prepare(self.chat)
        self.context = Context()

    def write(self, path, text):
        target = self.workspace.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def tool(self, tool_name, **arguments):
        return self.workspace.execute(self.context, tool_name, arguments)

    def test_discovery_loads_tools_but_never_enables_commands_or_writes_in_plan(self):
        before = {t["function"]["name"] for t in available_tools(self.workspace)}
        self.assertNotIn("retrieve_context", before)
        self.tool("discover_tools", category="project")
        after = {t["function"]["name"] for t in available_tools(self.workspace)}
        self.assertTrue(GROUPS["project"] <= after)
        self.assertNotIn("run_python", after)
        read = {t["function"]["name"] for t in available_tools(self.workspace, True, True)}
        self.assertNotIn("copy_file", read)
        self.assertNotIn("run_command", read)
        self.assertNotIn("run_python", read)

    def test_glob_and_retrieval_exclude_hidden_dependencies_and_escaping_links(self):
        self.write("src/billing.py", "def calculate_invoice():\n    return 42\n")
        self.write("readme.txt", "ordinary notes")
        self.write("node_modules/hidden.py", "calculate_invoice")
        self.write(".private/hidden.py", "calculate_invoice")
        (self.workspace.root / "escape").symlink_to(self.root, target_is_directory=True)
        files = self.tool("find_files", pattern="**/*.py")
        self.assertEqual(files["files"], ["src/billing.py"])
        result = self.tool("retrieve_context", query="calculate_invoice")
        self.assertEqual(result["matches"][0]["path"], "src/billing.py")
        self.assertEqual(result["matches"][0]["snippets"][0]["line"], 1)
        self.assertEqual(len(result["matches"][0]["sha256"]), 64)

    def test_python_symbols_are_parsed_without_execution(self):
        self.write("src/symbols.py", "import os\nraise RuntimeError('must not execute')\n"
                   "class Example:\n    def method(self):\n        return 1\n")
        result = self.tool("list_symbols", path="src/symbols.py")
        self.assertEqual([s["name"] for s in result["symbols"]], ["Example", "method"])
        self.assertEqual(result["imports"][0]["names"], ["os"])

    def test_multiple_reads_diff_copy_and_metadata(self):
        self.write("src/a.txt", "before\n")
        self.write("src/b.txt", "after\n")
        result = self.tool("read_files", paths=["src/a.txt", "src/b.txt"])
        self.assertEqual(len(result["files"]), 2)
        self.assertIn("-before", self.tool("diff_files", left="src/a.txt", right="src/b.txt")["diff"])
        self.tool("make_directory", path="outputs/copies")
        self.tool("copy_file", source="src/a.txt", destination="outputs/copies/a.txt")
        self.assertEqual(self.tool("file_info", path="outputs/copies/a.txt")["sha256"], digest("before\n"))
        self.assertIn("outputs/copies/a.txt", self.workspace.changes)
        with self.assertRaisesRegex(FeatureError, "already exists"):
            self.tool("copy_file", source="src/b.txt", destination="outputs/copies/a.txt")

    def test_csv_and_json_inspection_and_explicit_output_requirements(self):
        self.write("outputs/data.csv", "name,value\nA,2\nB,3\n")
        self.write("outputs/data.json", '{"items":[1,2],"count":2}')
        self.assertEqual(self.tool("inspect_data", path="outputs/data.csv")["data"]["rows"], 2)
        self.assertEqual(self.tool("inspect_data", path="outputs/data.json")["data"]["keys"], ["items", "count"])
        good = self.tool("validate_artifact", path="outputs/data.csv", kind="csv", columns=["name", "value"])
        self.assertEqual(good["state"], "passed")
        self.assertEqual(good["data_rows"], 2)
        self.assertEqual(good["total_rows"], 3)
        self.assertFalse(good["rows_include_header"])
        bad = self.tool("validate_artifact", path="outputs/data.json", kind="json", keys=["missing"])
        self.assertEqual(bad["state"], "failed")
        self.assertIn("missing", bad["error"])

    def test_csv_counts_explicitly_exclude_header_and_count_records_not_lines(self):
        cases = [
            ("name,value\none,1\ntwo,2\nthree,3\n", 3, 1),
            ('name,value\n"two\nlines",1\n', 1, 1),
            ("name,value\n", 0, 1),
            ("", 0, 0),
        ]
        for text, data_rows, header_rows in cases:
            with self.subTest(text=text):
                self.write("count.csv", text)
                data = self.tool("inspect_data", path="count.csv")["data"]
                self.assertEqual(data["rows"], data_rows)
                self.assertEqual(data["data_rows"], data_rows)
                self.assertEqual(data["header_rows"], header_rows)
                self.assertEqual(data["total_rows"], data_rows + header_rows)
                self.assertFalse(data["rows_include_header"])

    def test_malformed_formats_fail_without_executing_code(self):
        for name, content, kind in (("bad.py", "def broken(:\n", "python"),
                                    ("bad.json", "{bad", "json"), ("bad.csv", "a,b\none\n", "csv")):
            self.write(name, content)
            self.assertEqual(self.tool("validate_artifact", path=name, kind=kind)["state"], "failed")

    def test_new_tools_reject_traversal_and_path_types(self):
        for name, args in (("file_info", {"path": "../outside"}),
                           ("list_symbols", {"path": "/tmp/outside.py"}),
                           ("copy_file", {"source": "../outside", "destination": "x"}),
                           ("make_directory", {"path": ".hidden"}),
                           ("read_files", {"paths": "bad"}),
                           ("inspect_data", {"path": None})):
            with self.subTest(tool=name), self.assertRaises(FeatureError):
                self.tool(name, **args)

    def test_workflow_recipes_are_guidance_only(self):
        result = self.tool("load_workflow", name="fix_tests")
        self.assertFalse(result["executed"])
        self.assertGreater(len(result["steps"]), 2)
        self.assertEqual(self.workspace.changes, {})

    def test_python_runs_real_file_with_arguments_output_and_exit_evidence(self):
        target = self.write("src/hello world.py", "import sys\nprint('PYTHON-RAN:' + sys.argv[1])\n")
        job = self.jobs.submit("agent", "Python", lambda ctx: {
            "result": self.workspace.execute(ctx, "run_python", {"path": "src/hello world.py", "args": ["literal ; value"]}, True)})
        result = self.wait(job)
        self.assertEqual(result["state"], "complete", result)
        command = result["commands"][0]
        self.assertEqual(command["argv"][3], str(target))
        self.assertEqual(command["output"], "PYTHON-RAN:literal ; value\n")
        self.assertEqual(command["exit_code"], 0)
        self.assertEqual(command["cwd"], str(self.workspace.root))
        self.assertTrue(command["pid"])

    def test_python_permission_failure_exit_and_timeout_are_explicit(self):
        self.write("fail.py", "print('BEFORE-FAIL', flush=True)\nraise SystemExit(7)\n")
        with self.assertRaisesRegex(FeatureError, "Enable commands"):
            self.tool("run_python", path="fail.py")
        job = self.jobs.submit("agent", "failure", lambda ctx: self.workspace.execute(ctx, "run_python", {"path": "fail.py"}, True))
        result = self.wait(job)
        self.assertEqual(result["state"], "error")
        self.assertEqual(result["commands"][0]["exit_code"], 7)
        self.assertIn("BEFORE-FAIL", result["commands"][0]["output"])
        self.write("wait.py", "import time\ntime.sleep(20)\n")
        job = self.jobs.submit("agent", "timeout", lambda ctx: self.workspace.execute(ctx, "run_python", {"path": "wait.py", "timeout": 1}, True))
        result = self.wait(job)
        self.assertEqual(result["state"], "error")
        self.assertIn("time limit", result["error"])

    def test_python_cancellation_stops_child_and_keeps_evidence(self):
        self.write("wait.py", "import time\nprint('STARTED', flush=True)\ntime.sleep(20)\n")
        job = self.jobs.submit("agent", "cancel", lambda ctx: self.workspace.execute(ctx, "run_python", {"path": "wait.py"}, True))
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            current = self.jobs.get(job["id"])
            if current.get("commands", [{}])[0].get("pid"):
                break
            time.sleep(0.02)
        self.jobs.cancel(job["id"])
        result = self.wait(job)
        self.assertEqual(result["state"], "cancelled")
        self.assertIsNotNone(result["commands"][0]["exit_code"])

    def test_frozen_backend_never_masquerades_as_python(self):
        with patch.object(sys, "frozen", True, create=True), patch("local_toolkit.shutil.which", return_value=None):
            with self.assertRaisesRegex(FeatureError, "No Python"):
                python_executable()
        with self.assertRaisesRegex(FeatureError, "unavailable"):
            python_executable(str(self.root / "missing"))

    def test_commands_validate_timeout_and_working_directory(self):
        for args in ({"argv": ["never"], "timeout": True}, {"argv": ["never"], "timeout": 601},
                     {"argv": ["never"], "cwd": "../outside"}):
            with self.assertRaises(FeatureError):
                self.workspace.execute(self.context, "run_command", args, True)

    def test_chat_repairs_invalid_json_before_completing(self):
        session = ChatTools(self.context, self.store, self.chat, [{"role": "user", "content": "Create result.json"}])
        session.apply(call("write_file", path="result.json", content="{bad")["tool_calls"])
        self.assertFalse(session.finish("Done"))
        self.assertEqual(self.context.values["artifact_checks"][0]["state"], "failed")
        session.apply(call("edit_file", path="result.json", old_text="{bad", new_text='{"ok":true}')["tool_calls"])
        self.assertTrue(session.finish("Saved valid JSON"))
        self.assertEqual(self.context.values["artifact_checks"][0]["state"], "passed")

    def test_ordinary_questions_do_not_trigger_unrequested_output_repairs(self):
        self.store.projects.save(self.chat, {"artifacts": [{"path": "missing.json", "kind": "json"}]})
        messages = [{"role": "user", "content": "What is JSON?"}]
        session = ChatTools(self.context, self.store, self.chat, messages)
        self.assertTrue(session.finish("JSON is a data format."))
        self.assertEqual(self.context.values["artifact_checks"], [])
        replies = [{"content": "Plan"}, call("list_files", path="."),
                   {"content": "Inspected"}, {"content": "Explained"}]
        with patch("local_agent.model_turn", side_effect=replies):
            run_agent(self.context, None, self.store, app.DEFAULTS, self.chat, messages)
        self.assertEqual(self.context.values["artifact_checks"], [])
        self.assertFalse((self.workspace.root / "missing.json").exists())

    def test_agent_cannot_finish_requested_write_after_only_reading(self):
        replies = [{"content": "Plan"}, call("list_files", path="."), {"content": "Saved it"},
                   call("list_files", path="."), {"content": "Saved it"},
                   call("list_files", path="documents"), {"content": "Saved it"}]
        with patch("local_agent.model_turn", side_effect=replies), self.assertRaisesRegex(FeatureError, "outputs"):
            run_agent(self.context, None, self.store, app.DEFAULTS, self.chat,
                      [{"role": "user", "content": "Create requested.txt"}])

    def test_read_only_negative_findings_count_as_real_inspection(self):
        self.write("invalid.json", "{invalid")
        cases = [
            [call("read_file", path="missing.txt")],
            [call("get_environment")],
            [call("discover_tools", category="data"), call("validate_artifact", path="invalid.json", kind="json")],
        ]
        for tools in cases:
            with self.subTest(tools=tools):
                replies = [{"content": "Plan"}] + tools + [{"content": "Observed result"}, {"content": "Reported the observation"}]
                with patch("local_agent.model_turn", side_effect=replies):
                    result = run_agent(self.context, None, self.store, app.DEFAULTS, self.chat,
                                       [{"role": "user", "content": "Inspect and report, without changing files."}])
                self.assertEqual(result["content"], "Reported the observation")
                self.assertEqual(self.context.values["changes"], [])

    def test_agent_discovery_and_artifact_repair_keep_stages_and_permissions(self):
        self.store.projects.save(self.chat, {"artifacts": [{"path": "outputs/result.json", "kind": "json", "keys": ["ok"]}]})
        replies = [{"content": "Plan"}, call("discover_tools", category="data"),
                   call("write_file", path="outputs/result.json", content="{}"), {"content": "Done"},
                   call("edit_file", path="outputs/result.json", old_text="{}", new_text='{"ok":true}'),
                   {"content": "Done"}, {"content": "Reviewed"}]
        with patch("local_agent.model_turn", side_effect=replies):
            run_agent(self.context, None, self.store, app.DEFAULTS, self.chat,
                      [{"role": "user", "content": "Create outputs/result.json with an ok key."}])
        self.assertEqual(self.context.values["artifact_checks"][0]["state"], "passed")
        self.assertTrue(self.context.values["changes"][0]["verified"])

    def test_tool_names_are_unique_and_have_closed_schemas(self):
        names = [t["function"]["name"] for t in EXTRA_TOOLS]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(t["function"]["parameters"]["additionalProperties"] is False for t in EXTRA_TOOLS))

    def test_new_file_creation_refuses_a_destination_that_appears_during_write(self):
        target = self.workspace.root / "race.txt"
        import os
        original = os.link
        def concurrent(source, destination):
            target.write_text("external")
            return original(source, destination)
        with patch("local_agent.os.link", side_effect=concurrent), self.assertRaises(FileExistsError):
            self.tool("write_file", path="race.txt", content="model")
        self.assertEqual(target.read_text(), "external")
        self.assertEqual(self.workspace.changes, {})

    def test_copy_checks_create_only_at_write_entry(self):
        self.write("file.txt", "external")
        with self.assertRaisesRegex(FeatureError, "already exists"):
            self.tool("write_file", path="file.txt", content="replacement", _create_only=True)
        self.assertEqual((self.workspace.root / "file.txt").read_text(), "external")

    def test_explicit_python_request_cannot_pass_after_only_inspecting(self):
        self.write("hello.py", "print('hello')\n")
        replies = [{"content": "Plan"}, call("list_files", path="."), {"content": "Ran it"},
                   call("list_files", path="src"), {"content": "Ran it"},
                   call("list_files", path="documents"), {"content": "Ran it"}]
        with patch("local_agent.model_turn", side_effect=replies), self.assertRaisesRegex(FeatureError, "outputs"):
            run_agent(self.context, None, self.store, {**app.DEFAULTS, "agent_commands": True}, self.chat,
                      [{"role": "user", "content": "Run hello.py"}])

    def test_execution_evidence_requires_python_script_invocation_not_echo(self):
        target = self.write("src/hello.py", "print('hello')")
        record = {"state": "complete", "exit_code": 0, "cwd": str(self.workspace.root)}
        for argv in (["echo", "src/hello.py"], [sys.executable, "-c", "print('src/hello.py')"],
                     [sys.executable, "-m", "src/hello.py"], [sys.executable, "other.py", "src/hello.py"]):
            self.assertFalse(executed_python({**record, "argv": argv}, target), argv)
        self.assertTrue(executed_python({**record, "argv": [sys.executable, "-B", "-u", "src/hello.py"]}, target))

    def test_history_search_is_confined_to_saved_conversation(self):
        self.store.save_message(self.chat, {"id": "old-fact", "role": "user", "content": "Fact: HISTORY-742",
                                           "state": "complete", "created": time.time()})
        session = ChatTools(self.context, self.store, self.chat, [{"role": "user", "content": "Find the old fact"}])
        session.apply(call("discover_tools", category="project")["tool_calls"])
        session.apply(call("search_history", query="HISTORY-742")["tool_calls"])
        matches = json.loads(session.messages[-1]["content"])["matches"]
        self.assertEqual(matches[0]["id"], "old-fact")


class MemoryAndUndoTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.chat = self.store.create_chat()["id"]
        self.workspace = self.store.projects.prepare(self.chat)
        self.context = Context()

    write = ExpandedToolsTests.write
    tool = ExpandedToolsTests.tool

    def saved_write(self, path, text, message_id=None, workspace=None):
        workspace = workspace or self.workspace
        context = Context()
        context.id = message_id or app.identifier()
        workspace.execute(context, "write_file", {"path": path, "content": text})
        message = {"id": context.id, "role": "assistant", "content": "Saved", "state": "complete",
                   "created": time.time(), "workspace": str(workspace.root), "changes": list(workspace.changes.values())}
        self.store.save_message(self.chat, message)
        return {"message_id": message["id"], "path": path}

    def test_undo_modified_file_uses_first_backup_across_multiple_writes(self):
        target = self.write("file.txt", "original")
        body = self.saved_write("file.txt", "first", "response")
        self.saved_write("file.txt", "second", "response")
        preview = self.store.projects.changes.preview(self.chat, body)
        self.assertIn("-original", preview["diff"])
        self.store.projects.changes.undo(self.chat, body)
        self.assertEqual(target.read_text(), "original")
        self.assertTrue(self.store.projects.changes.undo(self.chat, body)["already_undone"])

    def test_undo_created_file_preserves_recovery_copy(self):
        body = self.saved_write("outputs/new.txt", "saved")
        result = self.store.projects.changes.undo(self.chat, body)
        self.assertTrue(result["removed_created_file"])
        self.assertFalse((self.workspace.root / "outputs/new.txt").exists())
        self.assertTrue(any(p.read_text() == "saved" for p in self.workspace.backups.glob("*.txt")))

    def test_undo_refuses_external_edits_and_corrupt_backups(self):
        target = self.write("file.txt", "original")
        body = self.saved_write("file.txt", "changed")
        target.write_text("user edit")
        with self.assertRaisesRegex(FeatureError, "changed"):
            self.store.projects.changes.undo(self.chat, body)
        self.assertEqual(target.read_text(), "user edit")
        target.write_text("changed")
        backup = self.workspace.backups / (self.workspace.changes["file.txt"]["backup_key"] + ".txt")
        backup.write_text("corrupt")
        with self.assertRaisesRegex(FeatureError, "integrity"):
            self.store.projects.changes.undo(self.chat, body)
        self.assertEqual(target.read_text(), "changed")

    def test_undo_cannot_cross_workspace_or_chat_boundary(self):
        body = self.saved_write("file.txt", "new")
        other = self.store.create_chat()["id"]
        with self.assertRaises(FeatureError):
            self.store.projects.changes.undo(other, body)
        custom = self.root / "other-project"
        custom.mkdir()
        self.store.projects.save(self.chat, {"workspace": str(custom)})
        with self.assertRaises(FeatureError):
            self.store.projects.changes.undo(self.chat, body)

    def test_interrupted_undo_can_reconcile_restored_bytes(self):
        target = self.write("file.txt", "original")
        body = self.saved_write("file.txt", "changed")
        changes = self.store.projects.changes
        changes.save_receipt(self.chat, body["message_id"], body["path"], {"state": "prepared"})
        target.write_text("original")
        self.assertTrue(changes.undo(self.chat, body)["recovered"])

    def test_memory_is_shared_by_folder_and_uses_optimistic_updates(self):
        projects = self.store.projects
        original = projects.memory(self.chat)
        memory = projects.save_memory(self.chat, {"content": "Project fact: MAPLE-742", "sha256": original["sha256"]})
        other = self.store.create_chat()["id"]
        projects.save(other, {"workspace": str(self.workspace.root)})
        self.assertEqual(projects.memory(other), memory)
        self.assertIn("MAPLE-742", app.model_messages(self.store, other, app.DEFAULTS)[0]["content"])
        with self.assertRaisesRegex(FeatureError, "changed"):
            projects.save_memory(self.chat, {"content": "stale", "sha256": original["sha256"]})
        self.assertEqual(projects.memory(self.chat)["content"], "Project fact: MAPLE-742")

    def test_repointed_project_invalidates_even_empty_memory_editor(self):
        version = self.store.projects.memory(self.chat)["sha256"]
        folder = self.root / "different-folder"
        folder.mkdir()
        self.store.projects.save(self.chat, {"workspace": str(folder)})
        with self.assertRaisesRegex(FeatureError, "changed"):
            self.store.projects.save_memory(self.chat, {"content": "Wrong project facts", "sha256": version})
        self.assertEqual(self.store.projects.memory(self.chat)["content"], "")

    def test_output_rules_are_validated_and_not_weakened_by_tool_calls(self):
        for rule in ({"path": "../escape", "kind": "json"}, {"path": "ok", "kind": "shell"},
                     {"path": "ok", "kind": "text", "columns": ["wrong-kind"]}):
            with self.assertRaises(FeatureError):
                self.store.projects.save(self.chat, {"artifacts": [rule]})
        rules = [{"path": "result.json", "kind": "json", "keys": ["required"]}]
        self.store.projects.save(self.chat, {"artifacts": rules})
        self.write("result.json", "{}")
        self.assertEqual(self.tool("validate_artifact", path="result.json", kind="json")["state"], "passed")
        self.assertEqual(output_checks(self.workspace, self.store.projects.get(self.chat)["artifacts"])[0]["state"], "failed")

    def test_undo_restores_exact_line_endings_and_detects_line_ending_edits(self):
        path = self.write("file.txt", "")
        path.write_bytes(b"original\r\n")
        body = self.saved_write("file.txt", "changed\n")
        path.write_bytes(b"changed\r\n")
        with self.assertRaisesRegex(FeatureError, "changed"):
            self.store.projects.changes.undo(self.chat, body)
        path.write_bytes(b"changed\n")
        self.store.projects.changes.undo(self.chat, body)
        self.assertEqual(path.read_bytes(), b"original\r\n")

    def test_output_status_invalidates_file_or_rule_changes(self):
        self.write("data.json", '{"ok":true}')
        rule = {"path": "data.json", "kind": "json", "keys": ["ok"]}
        self.store.projects.save(self.chat, {"artifacts": [rule]})
        self.store.save_message(self.chat, {"id": "checked", "role": "assistant", "content": "Checked",
            "state": "complete", "created": time.time(), "workspace": str(self.workspace.root),
            "artifact_checks": output_checks(self.workspace, [rule])})
        self.assertEqual(self.store.projects.output_status(self.chat)[0]["state"], "passed")
        self.write("data.json", '{"ok":false}')
        self.assertEqual(self.store.projects.output_status(self.chat)[0]["state"], "stale")
        self.write("data.json", '{"ok":true}')
        self.store.projects.save(self.chat, {"artifacts": [{**rule, "keys": ["other"]}]})
        states = [item["state"] for item in self.store.projects.output_status(self.chat)]
        self.assertEqual(states, ["stale", "not_run"])
