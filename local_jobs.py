"""Persistent, cancellable local work without another service or task queue."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid
from platform_support import child_environment, process_options, read_log_tail, stop_process_tree


class FeatureError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class Cancelled(Exception):
    pass


TERMINAL = {"complete", "error", "cancelled", "interrupted"}


class JobContext:
    def __init__(self, manager, job_id):
        self.manager, self.id = manager, job_id
        self.cancelled = threading.Event()
        self.answer = threading.Event()
        self.decision = None
        self.commands = []

    def check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def update(self, **values):
        self.check()
        return self.manager.update(self.id, **values)

    def warning(self, message):
        self.manager.update(self.id, warning=message)

    def trace(self, title, detail="", **extra):
        job = self.manager.get(self.id)
        entries = job["steps"] + [{"title": title, "detail": str(detail)[:16000],
                                  "time": time.time(), **extra}]
        self.update(steps=entries[-80:], stage=title)

    def approve(self, title, detail, diff=""):
        self.answer.clear()
        self.decision = None
        approval = {"id": uuid.uuid4().hex, "title": title, "detail": detail, "diff": diff}
        self.update(state="approval", approval=approval, stage="Waiting for approval")
        deadline = time.monotonic() + 600
        while not self.answer.wait(0.2):
            self.check()
            if time.monotonic() > deadline:
                raise FeatureError("Approval expired. Nothing was applied.")
        self.check()
        self.update(state="running", approval=None)
        if self.decision is not True:
            raise FeatureError("The action was declined. Nothing was applied.")

    def process(self, arguments, cwd=None, timeout=600, env=None, record_command=False):
        self.check()
        record = None
        started = time.monotonic()
        if record_command:
            record = {"id": uuid.uuid4().hex, "argv": list(arguments),
                      "cwd": str(Path(cwd or os.getcwd()).resolve()), "state": "starting",
                      "started": time.time(), "pid": None, "exit_code": None, "output": ""}
            self.commands.append(record)
            self.manager.update(self.id, commands=self.commands)
        with tempfile.TemporaryDirectory(prefix="offline-ai-process-") as directory:
            log_path = Path(directory) / "output.log"
            process = None
            text = ""
            try:
                self.check()
                with log_path.open("wb") as log:
                    process = subprocess.Popen(arguments, cwd=cwd, env=child_environment(env), stdin=subprocess.DEVNULL,
                                               stdout=log, stderr=subprocess.STDOUT, **process_options())
                last = 0
                try:
                    if record is not None:
                        record.update(state="running", pid=process.pid)
                        self.manager.update(self.id, commands=self.commands)
                    while process.poll() is None:
                        self.check()
                        if time.monotonic() - started > timeout:
                            raise FeatureError("The local process exceeded its time limit.")
                        if log_path.stat().st_size > 32 * 1024 * 1024:
                            raise FeatureError("The local process produced too much output.")
                        if time.monotonic() - last > 1:
                            text = read_log_tail(log_path, 12000)
                            if record is not None:
                                record["output"] = text
                                self.update(log=text, commands=self.commands)
                            else:
                                self.update(log=text)
                            last = time.monotonic()
                        self.cancelled.wait(0.15)
                finally:
                    stop_process_tree(process)
                self.check()
                if log_path.stat().st_size > 32 * 1024 * 1024:
                    raise FeatureError("The local process produced too much output.")
                text = read_log_tail(log_path, 24000)
                if process.returncode:
                    raise FeatureError(f"Local process exited with {process.returncode}:\n{text}")
                if record is not None:
                    record["state"] = "complete"
            except BaseException as error:
                if record is not None:
                    record.update(state="cancelled" if self.cancelled.is_set() else "error",
                                  error="" if self.cancelled.is_set() else str(error))
                raise
            finally:
                if record is not None:
                    try:
                        output = read_log_tail(log_path, 24000) if log_path.exists() else text
                    except OSError:
                        output = text
                    record.update(exit_code=process.returncode if process is not None else None,
                                  output=output,
                                  finished=time.time(), seconds=round(time.monotonic() - started, 3))
                    # Final evidence must survive cancellation as well as success.
                    self.manager.update(self.id, commands=self.commands)
            return dict(record) if record is not None else text


class Jobs:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.contexts, self.threads = {}, {}
        self.closing = False
        with store.connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
            for row in db.execute("SELECT id, data FROM jobs").fetchall():
                data = json.loads(row["data"])
                if data["state"] not in TERMINAL:
                    data.update(state="interrupted", stage="Interrupted by app restart", approval=None)
                    db.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(data), row["id"]))

    def get(self, job_id):
        with self.lock, self.store.connection() as db:
            row = db.execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise FeatureError("Job not found.", 404)
        return json.loads(row["data"])

    def public(self, job_id):
        with self.lock:
            job = self.get(job_id)
            if job["state"] in TERMINAL and job_id in self.contexts:
                job.update(state="running", stage="Finishing")
            return job

    def list(self, summaries=False):
        with self.lock, self.store.connection() as db:
            rows = [json.loads(row["data"]) for row in db.execute("SELECT data FROM jobs ORDER BY rowid DESC LIMIT 100")]
            known = {item["id"] for item in rows}
            for job_id in self.contexts:
                if job_id not in known:
                    row = db.execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
                    if row:
                        rows.append(json.loads(row["data"]))
            finishing = set(self.contexts)
        rows.sort(key=lambda item: (item["state"] not in TERMINAL, item["created"]), reverse=True)
        if summaries:
            for item in rows:
                if item["id"] in finishing and item["state"] in TERMINAL:
                    item.update(state="running", stage="Finishing")
            fields = {"id", "kind", "label", "created", "updated", "state", "stage", "progress", "error", "warning", "chat_id",
                      "download_phase", "file_name", "file_index", "file_count", "received", "total", "speed", "eta"}
            rows = [{**{key: value for key, value in item.items() if key in fields},
                     "log": item.get("log", "")[-2000:],
                     "content": item.get("content", "") if item.get("kind") == "voice" else ""} for item in rows]
        return rows

    def update(self, job_id, **values):
        with self.lock:
            job = self.get(job_id)
            job.update(copy.deepcopy(values), updated=time.time())
            with self.store.connection() as db:
                db.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(job), job_id))
            if job["message_id"]:
                reply = {"id": job["message_id"], "role": "assistant", "created": job["created"],
                         "content": job.get("content", ""), "reasoning": "",
                         "metrics": {"seconds": round(job["updated"] - job["created"], 1)},
                         "state": "streaming" if job["state"] not in TERMINAL else
                                  "stopped" if job["state"] == "cancelled" else job["state"],
                         "error": job.get("error") or job.get("warning", ""), "job_id": job_id,
                         "steps": job["steps"], "assets": job.get("assets", []), "job_kind": job["kind"],
                         **{key: job[key] for key in ("phase", "turn", "turn_limit", "tool_count", "tasks",
                                                     "changes", "workspace", "task", "verified_files", "commands",
                                                     "checks", "artifact_checks", "context_usage",
                                                     "checkpoint_id", "request_id") if key in job}}
                self.store.save_message(job["chat_id"], reply)
            return job

    def submit(self, kind, label, task, chat_id="", message_id="", finalizer=None):
        job_id = uuid.uuid4().hex
        job = {"id": job_id, "kind": kind, "label": label[:100], "created": time.time(),
               "state": "queued", "stage": "Queued", "steps": [], "approval": None,
               "progress": None, "error": "", "chat_id": chat_id, "message_id": message_id}
        context = JobContext(self, job_id)
        with self.lock, self.store.connection() as db:
            if self.closing:
                raise FeatureError("The app is shutting down.", 409)
            db.execute("INSERT INTO jobs VALUES (?, ?)", (job_id, json.dumps(job)))
            self.contexts[job_id] = context

        def execute():
            try:
                context.update(state="running", stage="Starting")
                result = task(context) or {}
                context.check()
                self.update(job_id, state="complete", stage="Complete", progress=1, approval=None, **result)
            except Cancelled:
                self.update(job_id, state="cancelled", stage="Cancelled", approval=None)
            except Exception as error:
                cancelled = context.cancelled.is_set()
                self.update(job_id, state="cancelled" if cancelled else "error",
                            stage="Cancelled" if cancelled else "Failed",
                            error="" if cancelled else str(error), approval=None)
            finally:
                try:
                    if finalizer:
                        finalizer()
                finally:
                    with self.lock:
                        self.contexts.pop(job_id, None)
                        self.threads.pop(job_id, None)

        thread = threading.Thread(target=execute, daemon=True, name=f"offline-ai-{kind}")
        with self.lock:
            if self.closing:
                self.contexts.pop(job_id, None)
                self.update(job_id, state="cancelled", stage="App shutting down")
                raise FeatureError("The app is shutting down.", 409)
            self.threads[job_id] = thread
            thread.start()
        return self.public(job_id)

    def decide(self, job_id, approval_id, approved):
        with self.lock:
            job = self.get(job_id)
            context = self.contexts.get(job_id)
            if (not context or job["state"] != "approval" or
                    job["approval"]["id"] != approval_id or context.answer.is_set()):
                raise FeatureError("This approval is no longer pending.", 409)
            if not isinstance(approved, bool):
                raise FeatureError("Approval must be true or false.")
            context.decision = approved
            context.answer.set()

    def cancel(self, job_id):
        with self.lock:
            self.get(job_id)
            context = self.contexts.get(job_id)
            if context:
                context.cancelled.set()
                context.answer.set()

    def delete_chat(self, chat_id):
        with self.lock, self.store.connection() as db:
            ids = [(row["id"],) for row in db.execute("SELECT id, data FROM jobs")
                   if json.loads(row["data"]).get("chat_id") == chat_id]
            if any(job_id in self.contexts for (job_id,) in ids):
                raise FeatureError("Stop this conversation's jobs before deleting it.", 409)
            db.executemany("DELETE FROM jobs WHERE id=?", ids)

    def close(self):
        with self.lock:
            self.closing = True
            for context in list(self.contexts.values()):
                context.cancelled.set()
                context.answer.set()
            threads = list(self.threads.values())
        for thread in threads:
            thread.join(timeout=5)
