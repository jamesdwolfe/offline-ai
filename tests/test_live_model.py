"""Opt-in real-model tests: RUN_LIVE_MODEL_TESTS=1 python3 -m unittest discover -s tests -v."""
import base64
import http.client
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib

import app


def red_png():
    """A deterministic vision fixture, generated in memory without dependencies."""
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)
    width, height = 192, 192
    pixels = (b"\x00" + b"\xf5\x12\x12" * width) * height
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


@unittest.skipUnless(os.environ.get("RUN_LIVE_MODEL_TESTS") == "1", "Opt-in: requires downloaded model and llama.cpp")
class LiveModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="offline-ai-live-")
        cls.application = app.Application(Path(cls.temp.name))
        # Most fixtures use tiny answer budgets; thinking has its own live case.
        cls.application.store.save_settings({**app.DEFAULTS, "temperature": 0, "max_tokens": 256,
                                             "thinking": False, "agent_commands": False})
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.server.app = cls.application
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        try:
            cls.application.runtime.start(cls.application.store.settings())
            deadline = time.monotonic() + 120
            while True:
                status = cls.application.runtime.status(cls.application.store.settings())
                if status["state"] == "ready":
                    break
                if status["state"] == "error" or time.monotonic() > deadline:
                    raise RuntimeError(cls.application.runtime.log_tail())
                threading.Event().wait(0.25)
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.application.cancel()
        cls.application.jobs.close()
        cls.application.engines.stop()
        cls.application.runtime.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.temp.cleanup()

    def request(self, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=120)
        connection.request("GET" if body is None else "POST", path,
                           None if body is None else json.dumps(body),
                           {"X-Local-Token": self.application.token, "Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        self.assertLess(response.status, 400, raw.decode())
        return json.loads(raw)

    def chat(self):
        return self.request("/api/chats", {})["id"]

    def upload(self, chat, name, data):
        return self.request(f"/api/chats/{chat}/uploads", {
            "name": name, "data": base64.b64encode(data).decode()})["id"]

    def generate(self, chat, body, cancel_after_delta=False):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=120)
        connection.request("POST", f"/api/chats/{chat}/stream", json.dumps(body),
                           {"X-Local-Token": self.application.token, "Content-Type": "application/json"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        final = None
        cancelled = False
        for line in response:
            if not line.startswith(b"data: "):
                continue
            packet = json.loads(line[6:])
            if cancel_after_delta and packet["type"] == "delta" and not cancelled:
                self.request("/api/cancel", {})
                cancelled = True
            if packet["type"] == "done":
                final = packet["message"]
        connection.close()
        self.assertIsNotNone(final)
        print(f"\nLIVE {self._testMethodName}: {final['state']}, "
              f"{final['metrics']}, answer={final['content'][:200]!r}, error={final['error']!r}", flush=True)
        return final

    def test_text_and_multiturn_memory(self):
        chat = self.chat()
        first = self.generate(chat, {"content": "Remember this exact project code: CEDAR-742. Reply with only OK."})
        self.assertEqual(first["state"], "complete")
        second = self.generate(chat, {"content": "What exact project code did I tell you? Reply with only the code."})
        self.assertEqual(second["state"], "complete")
        self.assertIn("CEDAR-742", second["content"])
        self.assertEqual(len(self.request(f"/api/chats/{chat}")["messages"]), 4)

    def test_default_thinking_produces_reasoning_and_a_chat_answer(self):
        chat = self.chat()
        self.assertTrue(app.DEFAULTS["thinking"])
        self.request("/api/settings", {"thinking": app.DEFAULTS["thinking"], "max_tokens": 1024})
        try:
            reply = self.generate(chat, {"content": "What is 17 multiplied by 19? Give only the number in your final answer."})
            self.assertEqual(reply["state"], "complete", reply)
            self.assertIn("323", reply["content"])
            self.assertTrue(reply["reasoning"].strip(), "Thinking should stream separately from the final answer.")
        finally:
            self.request("/api/settings", {"thinking": False, "max_tokens": 256})

    def test_default_agent_runs_python_without_confirmation(self):
        chat = self.chat()
        workspace = self.application.store.projects.prepare(chat)
        (workspace.root / "default.py").write_text("print('DEFAULT-PYTHON')\n")
        self.request("/api/settings", {"thinking": app.DEFAULTS["thinking"],
                                      "agent_commands": app.DEFAULTS["agent_commands"], "max_tokens": 2048})
        try:
            job = self.agent_job(chat, "Run default.py using run_python. Do not modify the script. Report the exit code.")
            self.assertEqual(job["commands"][0]["exit_code"], 0)
            self.assertEqual(job["commands"][0]["output"], "DEFAULT-PYTHON\n")
            self.assertIsNone(job["approval"])
            self.assertTrue(any(step["title"] == "run_python completed" for step in job["steps"]))
        finally:
            self.request("/api/settings", {"thinking": False, "agent_commands": False, "max_tokens": 256})

    def test_text_file_understanding(self):
        chat = self.chat()
        attachment = self.upload(chat, "notes.custom-extension", b"Inventory report\nThe unique warehouse key is AZURE-918.\n")
        reply = self.generate(chat, {"content": "What is the unique warehouse key in the file? Only give the key.",
                                     "attachment_ids": [attachment]})
        self.assertEqual(reply["state"], "complete")
        self.assertIn("AZURE-918", reply["content"])

    def test_vision_understanding(self):
        chat = self.chat()
        attachment = self.upload(chat, "test-image.png", red_png())
        reply = self.generate(chat, {"content": "What is the predominant color in this image? Reply in one word.",
                                     "attachment_ids": [attachment]})
        self.assertEqual(reply["state"], "complete")
        self.assertIn("red", reply["content"].lower())

    def test_cancel_and_regenerate(self):
        chat = self.chat()
        reply = self.generate(chat, {"content": "List the numbers from 1 to 10000, one per line. Do not summarize."},
                              cancel_after_delta=True)
        self.assertEqual(reply["state"], "stopped")
        retry = self.generate(chat, {"retry": True})
        self.assertEqual(retry["state"], "complete")
        self.assertEqual(len(self.request(f"/api/chats/{chat}")["messages"]), 2)

    def test_context_overflow_is_explicit(self):
        chat = self.chat()
        attachment = self.upload(chat, "too-many-tokens.txt", b"x " * 49500)
        reply = self.generate(chat, {"content": "Summarize the attached file.", "attachment_ids": [attachment]})
        self.assertEqual(reply["state"], "error")
        self.assertTrue(any(word in reply["error"].lower() for word in ("context", "token", "too large")), reply["error"])

    def agent_job(self, chat, prompt):
        job = self.request(f"/api/chats/{chat}/jobs", {"kind": "agent", "content": prompt})
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            job = self.request(f"/api/jobs/{job['id']}")
            self.assertNotEqual(job["state"], "approval", "Agent must not wait for action approval")
            if job["state"] in ("complete", "error", "cancelled", "interrupted"):
                print(f"\nLIVE agent: {job['state']}, content={job.get('content')!r}, error={job['error']!r}", flush=True)
                self.assertEqual(job["state"], "complete", job)
                self.assertEqual([step["title"] for step in job["steps"]
                                  if step["title"] in ("Plan", "Work", "Review")], ["Plan", "Work", "Review"])
                return job
            threading.Event().wait(0.1)
        self.fail("Agent job timed out")

    def test_agent_reads_workspace_using_real_tool_call(self):
        chat = self.chat()
        workspace = self.application.store.directory / "workspaces" / chat
        workspace.mkdir(parents=True)
        (workspace / "note.txt").write_text("The reference code is PINE-863.")
        job = self.agent_job(chat, "Use the read_file tool to read note.txt. What exact reference code is inside? Return only that code.")
        self.assertIn("PINE-863", job["content"])
        self.assertTrue(any(step["title"] == "read_file completed" for step in job["steps"]))

    def test_agent_write_and_review_complete_without_approval(self):
        chat = self.chat()
        target = self.application.store.directory / "workspaces" / chat / "result.txt"
        job = self.agent_job(chat, "Create result.txt containing exactly LOCAL-AUTOMATIC. Verify its contents after writing it.")
        self.assertEqual(target.read_text().strip(), "LOCAL-AUTOMATIC")
        self.assertTrue(any(step["title"] == "write_file completed" for step in job["steps"]))
        self.assertIn("result.txt", job["verified_files"])

    def test_agent_executes_python_and_saves_real_output(self):
        chat = self.chat()
        workspace = self.application.store.directory / "workspaces" / chat
        workspace.mkdir(parents=True)
        (workspace / "hello.py").write_text(
            "from pathlib import Path\nPath('executed.txt').write_text('LIVE-PYTHON')\nprint('Hello, World!')\n")
        argv = [sys.executable, "hello.py"]
        self.application.store.projects.save(chat, {"checks": [{"name": "Marker", "argv": [
            sys.executable, "-c", "from pathlib import Path; assert Path('executed.txt').read_text() == 'LIVE-PYTHON'"]}]})
        self.request("/api/settings", {"agent_commands": True, "max_tokens": 512})
        try:
            job = self.agent_job(chat, "Run the existing hello.py using run_command with exactly this argv: "
                                 + json.dumps(argv) + ". Do not rewrite the script. Report its actual output and exit code.")
        finally:
            self.request("/api/settings", {"agent_commands": False, "max_tokens": 256})
        record = next(item for item in job["commands"] if item["argv"] == argv)
        self.assertEqual(record["state"], "complete")
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["output"], "Hello, World!\n")
        self.assertEqual(record["cwd"], str(workspace.resolve()))
        self.assertGreater(record["pid"], 0)
        self.assertEqual((workspace / "executed.txt").read_text(), "LIVE-PYTHON")
        self.assertEqual(self.request(f"/api/chats/{chat}")["messages"][-1]["commands"], job["commands"])
        self.assertEqual(job["checks"][0]["state"], "passed")
        self.assertTrue(self.application.store.projects.checkpoints(chat))

    def test_project_reference_reaches_real_model(self):
        chat = self.chat()
        workspace = self.application.store.projects.workspace(chat)
        (workspace.root / "reference.txt").write_text("The reference key is PROJECT-628.")
        reply = self.generate(chat, {"content": "What exact reference key is in @reference.txt? Reply only with that key."})
        self.assertEqual(reply["state"], "complete")
        self.assertIn("PROJECT-628", reply["content"])

    def test_chat_creates_edits_and_shares_project_with_agent(self):
        chat = self.chat()
        self.request("/api/settings", {"max_tokens": 768})
        try:
            first = self.generate(chat, {"content":
                "Create the real project file documents/plan.txt containing exactly CHAT-CREATED. "
                "Use write_file, not a code block. Do not create any other files."})
            target = self.application.store.projects.workspace(chat).root / "documents/plan.txt"
            self.assertEqual(first["state"], "complete", first)
            self.assertEqual(target.read_text().strip(), "CHAT-CREATED")
            self.assertTrue(first["changes"][0]["verified"])
            second = self.generate(chat, {"content":
                "Read documents/plan.txt, then use edit_file to replace CHAT-CREATED with CHAT-EDITED. "
                "Change the actual file, not just your answer."})
            self.assertEqual(second["state"], "complete", second)
            self.assertEqual(target.read_text().strip(), "CHAT-EDITED")
            self.assertEqual(second["changes"][0]["action"], "modified")
            agent = self.agent_job(chat,
                "Read documents/plan.txt and replace CHAT-EDITED with AGENT-EDITED using edit_file. Verify the actual file.")
            self.assertEqual(target.read_text().strip(), "AGENT-EDITED")
            self.assertEqual(agent["workspace"], first["workspace"])
            self.assertEqual(agent["changes"][0]["path"], "documents/plan.txt")
        finally:
            self.request("/api/settings", {"max_tokens": 256})

    @unittest.skipUnless(importlib.util.find_spec("pypdfium2"), "Install requirements.txt")
    def test_pdf_text_and_scan_understanding(self):
        from test_projects import pdf_fixture
        for filename, data, prompt, expected in [
            ("document.pdf", pdf_fixture(), "What is the reference code on page 1? Reply only with the code.", "PDF-384"),
            ("scanned.pdf", pdf_fixture(scanned=True, scan_text="SCAN742"),
             "Read the printed code on this scanned page. Reply with only its seven letters and digits.", "SCAN742"),
        ]:
            chat = self.chat()
            attachment = self.upload(chat, filename, data)
            reply = self.generate(chat, {"content": prompt, "attachment_ids": [attachment]})
            self.assertEqual(reply["state"], "complete")
            self.assertIn(expected, reply["content"].replace(" ", "").upper())

    def test_agent_targeted_edit_and_task_progress(self):
        chat = self.chat()
        workspace = self.application.store.directory / "workspaces" / chat
        workspace.mkdir(parents=True)
        target = workspace / "config.py"
        original = "# Keep this comment\nTIMEOUT = 5\nMODE = 'local'\n"
        target.write_text(original)
        job = self.agent_job(chat, "Track this task with update_plan. Read config.py, then use edit_file "
                             "to change only TIMEOUT = 5 to TIMEOUT = 10. Keep every other line unchanged. "
                             "Verify the result and mark the task complete.")
        self.assertEqual(target.read_text(), original.replace("TIMEOUT = 5", "TIMEOUT = 10"))
        self.assertTrue(any(step["title"] == "edit_file completed" for step in job["steps"]))
        self.assertTrue(any(step["title"] == "update_plan completed" for step in job["steps"]))
        self.assertTrue(job["tasks"])
        self.assertTrue(all(task["status"] == "complete" for task in job["tasks"]))
        self.assertEqual(job["changes"][0]["path"], "config.py")
        self.assertTrue(job["changes"][0]["verified"])
        self.assertIn("config.py", job["verified_files"])

    def test_agent_dedicated_python_tool_checks_generated_json(self):
        chat = self.chat()
        workspace = self.application.store.projects.prepare(chat)
        (workspace.root / "src/task.py").write_text(
            "import json\nfrom pathlib import Path\n"
            "Path('outputs/result.json').write_text(json.dumps({'code':'RUNPY-593'}))\n"
            "print('RUNPY-593')\n")
        self.application.store.projects.save(chat, {
            "artifacts": [{"path": "outputs/result.json", "kind": "json", "keys": ["code"], "contains": ["RUNPY-593"]}]})
        self.request("/api/settings", {"agent_commands": True, "max_tokens": 768})
        try:
            job = self.agent_job(chat, "Run src/task.py using the run_python tool. Do not rewrite it. "
                                 "Report the actual output and exit code.")
        finally:
            self.request("/api/settings", {"agent_commands": False, "max_tokens": 256})
        self.assertTrue(any(step["title"] == "run_python completed" for step in job["steps"]))
        self.assertEqual(job["commands"][0]["output"], "RUNPY-593\n")
        self.assertEqual(job["commands"][0]["exit_code"], 0)
        self.assertEqual(job["artifact_checks"][0]["state"], "passed")
        self.assertEqual(json.loads((workspace.root / "outputs/result.json").read_text())["code"], "RUNPY-593")

    def test_chat_discovers_local_data_tools(self):
        chat = self.chat()
        workspace = self.application.store.projects.prepare(chat)
        (workspace.root / "documents/values.csv").write_text("name,value\none,1\ntwo,2\nthree,3\n")
        self.request("/api/settings", {"max_tokens": 512})
        try:
            reply = self.generate(chat, {"content": "Use discover_tools with category data, then use inspect_data "
                "on documents/values.csv. How many data rows are there, excluding the header? Reply with the count."})
        finally:
            self.request("/api/settings", {"max_tokens": 256})
        self.assertEqual(reply["state"], "complete", reply)
        self.assertTrue(any(step["title"] == "inspect_data completed" for step in reply["steps"]))
        self.assertIn("3", reply["content"])

    def test_long_history_compacts_and_preserves_project_memory(self):
        chat = self.chat()
        memory = self.application.store.projects.memory(chat)
        self.application.store.projects.save_memory(chat, {"content": "The exact project key is MEMORY-864.",
                                                           "sha256": memory["sha256"]})
        for index in range(20):
            for role in ("user", "assistant"):
                self.application.store.save_message(chat, {
                    "id": app.identifier(), "role": role, "state": "complete", "created": time.time(),
                    "content": f"Old discussion {index}. " + "Historical placeholder discussion. " * 180})
        reply = self.generate(chat, {"content": "What is the exact project key in the user-maintained project memory? "
                                     "Return only the key."})
        self.assertEqual(reply["state"], "complete", reply)
        self.assertIn("MEMORY-864", reply["content"])
        self.assertGreater(reply["context_usage"]["compacted_messages"], 0)


if __name__ == "__main__":
    unittest.main()
