"""Real subprocess evidence in isolated workspaces; never runs user files."""
import json
import os
import sys
import threading
import time
from unittest.mock import patch

import app
from local_agent import Workspace, run_agent
from local_jobs import Jobs
from test_features import LocalTest


class CommandEvidenceTests(LocalTest):
    def submit_command(self, argv, **options):
        chat = self.store.create_chat()["id"]
        job = self.jobs.submit("agent", "Command", lambda context: {
            "result": context.process(argv, cwd=self.root, record_command=True, **options)
        }, chat, "reply")
        return job, chat

    def test_python_file_executes_and_evidence_survives_reopen(self):
        script = self.root / "hello.py"
        script.write_text("from pathlib import Path\nPath('executed.txt').write_text('ran')\nprint('Hello, World!')\n")
        workspace = Workspace(self.root, self.root / "backups")
        chat = self.store.create_chat()["id"]
        argv = [sys.executable, "hello.py"]
        job = self.jobs.submit("agent", "Python", lambda context: {
            "result": workspace.execute(context, "run_command", {"argv": argv}, commands=True)
        }, chat, "reply")
        result = self.wait(job)
        self.assertEqual(result["state"], "complete")
        record = result["commands"][0]
        self.assertEqual(record, result["result"])
        self.assertEqual(record["argv"], argv)
        self.assertEqual(record["cwd"], str(self.root.resolve()))
        self.assertEqual(record["state"], "complete")
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["output"], "Hello, World!\n")
        self.assertGreater(record["pid"], 0)
        self.assertGreaterEqual(record["seconds"], 0)
        self.assertGreaterEqual(record["finished"], record["started"])
        self.assertEqual((self.root / "executed.txt").read_text(), "ran")
        self.jobs.close()
        reopened = app.Store(self.store.directory)
        self.assertEqual(reopened.chat(chat)["messages"][-1]["commands"], [record])
        self.assertEqual(Jobs(reopened).get(job["id"])["commands"], [record])
        self.assertNotIn("commands", self.jobs.list(summaries=True)[0])

    def test_nonzero_exit_is_not_success_despite_success_text(self):
        job, chat = self.submit_command([
            sys.executable, "-c", "import sys; print('success'); print('problem', file=sys.stderr); sys.exit(7)"
        ])
        result = self.wait(job)
        self.assertEqual(result["state"], "error")
        record = result["commands"][0]
        self.assertEqual(record["state"], "error")
        self.assertEqual(record["exit_code"], 7)
        self.assertIn("success", record["output"])
        self.assertIn("problem", record["output"])
        self.assertIn("exited with 7", record["error"])
        self.assertEqual(self.store.chat(chat)["messages"][-1]["commands"], [record])

    def test_missing_executable_has_no_pid_or_invented_exit_code(self):
        job, _ = self.submit_command([str(self.root / "missing-python")])
        result = self.wait(job)
        self.assertEqual(result["state"], "error")
        record = result["commands"][0]
        self.assertEqual(record["state"], "error")
        self.assertIsNone(record["pid"])
        self.assertIsNone(record["exit_code"])
        self.assertEqual(record["output"], "")
        self.assertTrue(record["error"])

    def test_timeout_keeps_output_and_actual_termination_code(self):
        job, _ = self.submit_command([
            sys.executable, "-u", "-c", "import time; print('started'); time.sleep(20)"
        ], timeout=0.3)
        result = self.wait(job)
        self.assertEqual(result["state"], "error")
        record = result["commands"][0]
        self.assertEqual(record["state"], "error")
        self.assertIn("time limit", record["error"])
        self.assertIn("started", record["output"])
        self.assertIsInstance(record["exit_code"], int)
        self.assertNotEqual(record["exit_code"], 0)
        if os.name != "nt":
            with self.assertRaises(ProcessLookupError):
                os.kill(record["pid"], 0)

    def test_cancel_keeps_captured_output_and_process_evidence(self):
        output_ready = threading.Event()
        update = self.jobs.update

        def observe(*args, **kwargs):
            result = update(*args, **kwargs)
            if kwargs.get("log", "").strip() == "started":
                output_ready.set()
            return result

        with patch.object(self.jobs, "update", side_effect=observe):
            job, chat = self.submit_command([
                sys.executable, "-u", "-c", "import time; print('started'); time.sleep(20)"
            ])
            self.assertTrue(output_ready.wait(3))
            self.jobs.cancel(job["id"])
            result = self.wait(job)
        self.assertEqual(result["state"], "cancelled")
        record = result["commands"][0]
        self.assertEqual(record["state"], "cancelled")
        self.assertIn("started", record["output"])
        self.assertIsInstance(record["exit_code"], int)
        self.assertEqual(self.store.chat(chat)["messages"][-1]["commands"], [record])

    def test_output_tail_is_bounded_and_marked(self):
        job, _ = self.submit_command([sys.executable, "-c", "print('x' * 50000); print('END')"])
        record = self.wait(job)["commands"][0]
        self.assertEqual(record["exit_code"], 0)
        self.assertTrue(record["output"].startswith("[Earlier output omitted]"))
        self.assertTrue(record["output"].endswith("END\n"))
        self.assertLess(len(record["output"]), 24100)

    def test_excessive_output_fails_even_for_fast_exit(self):
        job, _ = self.submit_command([sys.executable, "-c", "import sys; sys.stdout.write('x' * (33 * 1024 * 1024))"])
        result = self.wait(job)
        self.assertEqual(result["state"], "error")
        self.assertEqual(result["commands"][0]["state"], "error")
        self.assertIn("too much output", result["commands"][0]["error"])
        self.assertLess(len(result["commands"][0]["output"]), 24100)

    def test_no_output_success_and_noninteractive_stdin(self):
        job, _ = self.submit_command([sys.executable, "-c", "import sys; assert sys.stdin.read() == ''"])
        record = self.wait(job)["commands"][0]
        self.assertEqual(record["state"], "complete")
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["output"], "")

    def test_continue_uses_prior_command_not_current_job_placeholder(self):
        chat = self.store.create_chat()["id"]
        self.store.save_message(chat, {
            "id": "previous", "job_id": "previous-job", "job_kind": "agent", "role": "assistant",
            "created": time.time(), "content": "Old answer", "state": "complete",
            "commands": [{"argv": ["python3", "old.py"], "cwd": str(self.root), "state": "complete",
                          "exit_code": 0, "output": "PRIOR-OUTPUT\n"}],
        })
        systems = []
        replies = iter([
            {"content": "Inspect first."},
            {"tool_calls": [{"id": "read", "function": {
                "name": "list_files", "arguments": json.dumps({"path": "."})}}]},
            {"content": "Work checked."}, {"content": "Review checked."},
        ])

        def model(*args, **kwargs):
            systems.append(args[2][0]["content"])
            return next(replies)

        settings = {**app.DEFAULTS, "agent_workspace": str(self.root), "agent_commands": True}
        with patch("local_agent.model_turn", side_effect=model):
            job = self.jobs.submit("agent", "Continue", lambda context:
                run_agent(context, None, self.store, settings, chat,
                          [{"role": "user", "content": "Inspect previous results, do not repeat actions."}]),
                chat, "current-reply")
            result = self.wait(job)
        self.assertEqual(result["state"], "complete", result.get("error"))
        self.assertIn("PRIOR-OUTPUT", systems[0])
        self.assertIn('"exit_code": 0', systems[0])
        self.assertEqual(result["commands"], [])

    def test_interrupted_command_remains_unknown_after_restart(self):
        chat = self.store.create_chat()["id"]
        record = {"id": "command", "argv": ["python3", "hello.py"], "state": "running",
                  "pid": 123, "exit_code": None, "output": "partial"}
        self.store.save_message(chat, {
            "id": "reply", "role": "assistant", "created": time.time(), "content": "",
            "state": "streaming", "job_kind": "agent", "commands": [record],
        })
        reopened = app.Store(self.store.directory)
        message = reopened.chat(chat)["messages"][-1]
        self.assertEqual(message["state"], "interrupted")
        self.assertEqual(message["commands"], [record])
