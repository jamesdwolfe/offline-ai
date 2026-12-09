"""Local browser fixture server. No model, network requests, or normal app data."""
import argparse
import io
import json
from pathlib import Path
import signal
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class Response(io.BytesIO):
    status = 200

    def readline(self, *args):
        time.sleep(getattr(self, "delay", 0.08))
        return super().readline(*args)


class Connection:
    sock = None

    def request(self, method, path, body, headers):
        self.body = json.loads(body)

    def getresponse(self):
        messages = self.body["messages"]
        latest = max(index for index, message in enumerate(messages) if message["role"] == "user")
        task = str(messages[latest]["content"])
        if "CHAT-FILE-NO-WRITE" in task:
            message = {"content": "The file has been created."}
            if not self.body.get("stream"):
                return Response(json.dumps({"choices": [{"message": message}]}).encode())
            packet = {"choices": [{"delta": message, "finish_reason": "stop"}]}
            return Response(("data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n").encode())
        if any(marker in task for marker in ("CHAT-FILE-CREATE", "CHAT-FILE-EDIT", "CHAT-FILE-QUEUE")):
            results = [message for message in messages[latest + 1:] if message["role"] == "tool"]
            editing = "CHAT-FILE-EDIT" in task
            path = "outputs/queued-result.txt" if "CHAT-FILE-QUEUE" in task else "documents/chat-result.txt"
            if not results:
                name, arguments = ("read_file", {"path": path}) if editing else (
                    "write_file", {"path": path, "content": "CHAT-FILE-CREATED\n"})
            elif editing and len(results) == 1:
                name, arguments = "edit_file", {"path": path, "old_text": "CHAT-FILE-CREATED", "new_text": "CHAT-FILE-EDITED"}
            else:
                name, arguments = None, None
            message = {"content": "" if name else "Saved the actual project file."}
            if name:
                message["tool_calls"] = [{"id": "browser-file-call", "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(arguments)}}]
            if not self.body.get("stream"):
                return Response(json.dumps({"choices": [{"message": message}]}).encode())
            delta = dict(message)
            if name:
                delta["tool_calls"][0]["index"] = 0
            packet = {"choices": [{"delta": delta, "finish_reason": "tool_calls" if name else "stop"}]}
            return Response(("data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n").encode())
        if not self.body.get("stream", False):
            return Response(json.dumps({"choices": [{"message": {"content": "Queued fixture answer."}}]}).encode())
        holding = "Hold this fixture" in str(self.body["messages"][-1])
        frames = [json.dumps({"choices": [{"delta": {"content": word}}]})
                  for word in ("Fixture ", "answer. ", "This ", "is ", "a ", "local ", "test. ") * (20 if holding else 4)]
        response = Response(("".join("data: " + frame + "\n\n" for frame in frames) + "data: [DONE]\n\n").encode())
        if holding:
            response.delay = 0.12
        return response

    def close(self):
        pass


class Runtime:
    loaded = None
    def status(self, settings):
        return {"state": "ready", "vision": True, "loaded_context": 32768, "runtime_available": True,
                "model_available": True, "loaded_model": "Fixture.gguf", "restart_required": False}

    def connection(self, *args, **kwargs):
        return Connection()

    def headers(self):
        return {}


def fixture_agent(context, runtime, store, settings, chat_id, messages):
    context.update(workspace=str(store.directory / "workspaces" / chat_id),
                   task="Fixture task", tasks=[], changes=[], commands=[], turn_limit=12, turn=1, tool_count=0)
    tasks = [{"text": "Inspect input", "status": "in_progress"}, {"text": "Update result", "status": "pending"}]
    command = {"id": "browser-fixture-command", "argv": ["python3", "hello.py"],
               "cwd": str(store.directory / "workspaces" / chat_id), "pid": 123,
               "state": "running", "exit_code": None, "output": "Hello, World!\n"}
    for index, phase in enumerate(("Plan", "Work", "Review"), 1):
        context.trace(phase, "Explicit browser fixture")
        context.update(phase=phase, turn=index, tasks=tasks, tool_count=index)
        if phase == "Work":
            context.update(commands=[command])
        for _ in range(10):
            context.check()
            context.cancelled.wait(0.12)
        if phase == "Work":
            context.trace("Write result.txt", "-before\n+after\n", state="complete")
            context.update(commands=[{**command, "state": "complete", "exit_code": 0, "seconds": 0.1}],
                           changes=[{"path": "result.txt", "action": "modified", "added": 1, "removed": 1, "verified": False}])
            tasks = [{"text": "Inspect input", "status": "complete"}, {"text": "Update result", "status": "in_progress"}]
    context.update(tasks=[{"text": task["text"], "status": "complete"} for task in tasks],
                   changes=[{"path": "result.txt", "action": "modified", "added": 1, "removed": 1, "verified": True}])
    return {"content": "Fixture task complete."}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--code-snippets", action="store_true")
    args = parser.parse_args()
    application = app.Application(args.data_dir)
    application.runtime = Runtime()
    app.run_agent = fixture_agent
    chat = application.store.create_chat()["id"]
    attachment = app.parse_upload({"name": "notes.custom", "data": "QVRUQUNIRUQtUkVGRVJFTkNF"})
    application.store.add_upload(chat, attachment)
    for index in range(16):
        for role in ("user", "assistant"):
            application.store.save_message(chat, {
                "id": f"{role}-{index}", "role": role, "content": (
                    f"Question {index}: explain local workflows." if role == "user" else
                    f"Answer {index}.\n\nLocal tools operate on workspace files. " + "Readable context. " * 35
                    + "\n\n```python\nprint('local')\n```"),
                "created": time.time(), "state": "complete",
                "attachment_ids": [attachment["id"]] if role == "user" and index == 0 else [],
            })
    if args.code_snippets:
        application.store.save_message(chat, {
            "id": "code-demo", "role": "assistant", "state": "complete", "created": time.time(),
            "content": (
                "Run these explicit browser test fixtures.\n\n"
                "```python\nfrom pathlib import Path\nPath('python-block.txt').write_text('created')\nprint('PYTHON-BROWSER')\n```\n\n"
                "```bash\nprintf 'BASH-BROWSER\\n' | tr A-Z a-z\nprintf created > bash-block.txt\n```\n\n"
                "```python\nprint('failure output', flush=True)\nraise SystemExit(7)\n```\n\n"
                "```bash\necho waiting\nsleep 30\n```\n\n"
                "```javascript\nthrow new Error('must not run')\n```"
            ),
        })
    server = app.ThreadingHTTPServer(("127.0.0.1", args.port), app.Handler)
    server.app = application
    print(json.dumps({"chat": chat}), flush=True)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    try:
        server.serve_forever()
    finally:
        application.cancel()
        application.jobs.close()
        server.server_close()


if __name__ == "__main__":
    main()
