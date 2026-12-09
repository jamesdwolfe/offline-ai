"""Per-conversation workspaces, bounded references, checks, and durable records."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time
import uuid

from local_jobs import FeatureError
from local_toolkit import digest, validate_rule

EXCLUDED = {"node_modules", "venv", "__pycache__", "dist", "build"}
LAYOUT = {"src": "Code", "documents": "Notes and documents", "outputs": "Generated results"}
REFERENCE = re.compile(r'(?<![\w@])@(?:"([^"\n]+)"|([^\s`<>"@]+))')


def inventory(root):
    """Hash bounded project inputs; an incomplete inventory cannot prove freshness."""
    files, total, directories = {}, 0, 0
    for directory, dirs, names in os.walk(root, followlinks=False):
        directories += 1
        if directories > 1000 or len(Path(directory).relative_to(root).parts) > 20:
            return {"files": files, "complete": False, "sha256": None}
        dirs[:] = sorted(name for name in dirs if not name.startswith(".") and name not in EXCLUDED
                         and not (Path(directory) / name).is_symlink()
                         and not getattr(Path(directory) / name, "is_junction", lambda: False)())
        for name in sorted(names):
            path = Path(directory) / name
            if name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
            total += size
            if len(files) >= 1000 or total > 32 * 1024 * 1024:
                return {"files": files, "complete": False, "sha256": None}
            files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"files": files, "complete": True,
            "sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}


class Projects:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        with store.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS projects (
                    chat_id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS checkpoints (
                    id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    created REAL NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS followups (
                    id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    created REAL NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS project_memory (
                    workspace TEXT PRIMARY KEY, content TEXT NOT NULL, updated REAL NOT NULL);
            """)
            # Never replay queued work or an uncertain dispatch after a restart.
            db.execute("UPDATE followups SET state='paused' WHERE state='queued'")
            db.execute("UPDATE followups SET state='interrupted' WHERE state IN ('starting', 'running')")
        from local_changes import ChangeHistory
        self.changes = ChangeHistory(self)

    def get(self, chat_id):
        with self.lock:
            chat = self.store.chat(chat_id)
            with self.store.connection() as db:
                row = db.execute("SELECT data FROM projects WHERE chat_id=?", (chat_id,)).fetchone()
                if row:
                    data = json.loads(row["data"])
                    data.setdefault("artifacts", [])
                    return data
                previous = next((m.get("workspace") for m in reversed(chat["messages"])
                                 if m.get("job_kind") == "agent" and m.get("job_id") and m.get("workspace")), "")
                configured = previous or self.store.settings().get("agent_workspace", "")
                root = Path(configured).expanduser() if configured else self.store.directory / "workspaces" / chat_id
                data = {"workspace": str(root.resolve()), "instructions": "", "checks": [],
                        "auto_checks": True, "artifacts": []}
                db.execute("INSERT INTO projects VALUES (?, ?)", (chat_id, json.dumps(data)))
                return data

    def save(self, chat_id, body):
        with self.lock:
            project = self.get(chat_id)
            if "workspace" in body:
                value = body["workspace"]
                if not isinstance(value, str) or len(value) > 4096 or "\0" in value:
                    raise FeatureError("Choose a valid project folder.")
                root = Path(value).expanduser() if value.strip() else self.store.directory / "workspaces" / chat_id
                if value.strip() and not root.is_dir():
                    raise FeatureError("The project folder must already exist.")
                project["workspace"] = str(root.resolve())
            if "instructions" in body:
                value = body["instructions"]
                if not isinstance(value, str) or len(value) > 8000:
                    raise FeatureError("Project instructions are limited to 8,000 characters.")
                project["instructions"] = value
            if "auto_checks" in body:
                if type(body["auto_checks"]) is not bool:
                    raise FeatureError("Automatic checks must be on or off.")
                project["auto_checks"] = body["auto_checks"]
            if "checks" in body:
                checks = body["checks"]
                if not isinstance(checks, list) or len(checks) > 4:
                    raise FeatureError("Configure at most four check commands.")
                for check in checks:
                    if (not isinstance(check, dict) or not isinstance(check.get("name"), str)
                            or not 1 <= len(check["name"].strip()) <= 80
                            or not isinstance(check.get("argv"), list) or not 1 <= len(check["argv"]) <= 32
                            or any(not isinstance(arg, str) or len(arg) > 4096 or "\0" in arg for arg in check["argv"])
                            or not check["argv"][0]):
                        raise FeatureError("Each check needs a name and a nonempty argv array.")
                project["checks"] = [{"name": c["name"].strip(), "argv": c["argv"]} for c in checks]
            if "artifacts" in body:
                from local_agent import Workspace
                artifacts = body["artifacts"]
                if not isinstance(artifacts, list) or len(artifacts) > 8:
                    raise FeatureError("Configure at most eight expected outputs.")
                workspace = Workspace(Path(project["workspace"]), self.store.directory / "agent-backups")
                for rule in artifacts:
                    validate_rule(rule)
                    workspace.path(rule["path"])
                project["artifacts"] = artifacts
            with self.store.connection() as db:
                db.execute("UPDATE projects SET data=? WHERE chat_id=?", (json.dumps(project), chat_id))
            return project

    def memory(self, chat_id):
        root = self.get(chat_id)["workspace"]
        with self.store.connection() as db:
            row = db.execute("SELECT content, updated FROM project_memory WHERE workspace=?", (root,)).fetchone()
        text = row["content"] if row else ""
        # Repointing a chat must invalidate an editor even when both folders have empty memory.
        return {"content": text, "sha256": digest(root + "\0" + text), "updated": row["updated"] if row else None}

    def save_memory(self, chat_id, body):
        text = body.get("content")
        if not isinstance(text, str) or len(text) > 4000 or "\0" in text:
            raise FeatureError("Project memory is limited to 4,000 characters.")
        with self.lock:
            current = self.memory(chat_id)
            if body.get("sha256") != current["sha256"]:
                raise FeatureError("Project memory changed. Reopen Project before saving.", 409)
            with self.store.connection() as db:
                db.execute("INSERT OR REPLACE INTO project_memory VALUES (?, ?, ?)",
                           (self.get(chat_id)["workspace"], text, time.time()))
            return self.memory(chat_id)

    def output_status(self, chat_id):
        project = self.get(chat_id)
        message = next((m for m in reversed(self.store.chat(chat_id)["messages"])
                        if m.get("workspace") == project["workspace"] and m.get("artifact_checks")), None)
        if not message:
            return [{"path": rule["path"], "kind": rule["kind"], "state": "not_run",
                     "error": "This expected-output requirement has not been evaluated."} for rule in project["artifacts"]]
        results = message["artifact_checks"]
        try:
            workspace = self.workspace(chat_id)
            for result in results:
                try:
                    current = digest(workspace.read(workspace.path(result["path"])))
                except (FeatureError, OSError):
                    current = None
                if current != result.get("sha256"):
                    result.update(state="stale", error="File changed since this output check.")
            for rule in project["artifacts"]:
                match = next((r for r in results if r["path"] == rule["path"] and r["kind"] == rule["kind"]
                              and r.get("rule_sha256") == digest(json.dumps(rule, sort_keys=True))), None)
                if match is None:
                    for old in results:
                        if old["path"] == rule["path"] and old["kind"] == rule["kind"]:
                            old.update(state="stale", error="The configured output requirement changed.")
                    results.append({"path": rule["path"], "kind": rule["kind"], "state": "not_run",
                                    "error": "This expected-output requirement has not been evaluated."})
        except FeatureError:
            for result in results:
                result.update(state="stale", error="Project folder unavailable.")
        return results

    def workspace(self, chat_id):
        from local_agent import Workspace
        root = Path(self.get(chat_id)["workspace"])
        default = (self.store.directory / "workspaces" / chat_id).resolve()
        if root == default:
            root.mkdir(parents=True, exist_ok=True)
        if not root.is_dir():
            raise FeatureError("The project folder is unavailable. Choose it again in Project.")
        return Workspace(root, self.store.directory / "agent-backups")

    def files(self, chat_id, path="."):
        workspace = self.workspace(chat_id)
        directory = workspace.path(path)
        if not directory.is_dir():
            raise FeatureError("Choose a project directory.")
        files = []
        for child in sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold())):
            if child.name.startswith(".") or child.name in EXCLUDED or child.is_symlink():
                continue
            try:
                workspace.path(child.relative_to(workspace.root).as_posix())
            except FeatureError:
                continue
            files.append({"path": child.relative_to(workspace.root).as_posix(), "directory": child.is_dir(),
                          "size": child.stat().st_size if child.is_file() else 0})
            if len(files) == 200:
                break
        return {"path": directory.relative_to(workspace.root).as_posix(), "files": files,
                "limited": len(files) == 200}

    def prepare(self, chat_id):
        """Initialize only app-owned project folders; never rearrange custom workspaces."""
        workspace = self.workspace(chat_id)
        if workspace.root == (self.store.directory / "workspaces" / chat_id).resolve():
            for name in LAYOUT:
                target = workspace.root / name
                if not target.exists() and not target.is_symlink():
                    target.mkdir(exist_ok=True)
        return workspace

    def describe(self, chat_id):
        workspace = self.workspace(chat_id)
        tree, pending, limited = [], ["."], False
        while pending and len(tree) < 80:
            directory = pending.pop(0)
            try:
                listing = self.files(chat_id, directory)
            except (FeatureError, OSError):
                limited = True
                continue
            limited |= listing["limited"]
            for item in listing["files"]:
                if len(tree) == 80:
                    limited = True
                    break
                tree.append(item["path"] + ("/" if item["directory"] else ""))
                if item["directory"] and len(Path(item["path"]).parts) < 3:
                    pending.append(item["path"])
                elif item["directory"]:
                    limited = True
        recent = []
        for message in reversed(self.store.chat(chat_id)["messages"]):
            if message.get("workspace") == str(workspace.root):
                for change in message.get("changes", []):
                    if change["path"] not in recent:
                        recent.append(change["path"])
                    if len(recent) == 12:
                        break
            if len(recent) == 12:
                break
        return {"workspace": str(workspace.root), "tree": tree, "limited": limited or bool(pending),
                "recent_files": recent,
                "undone_files": [c["path"] for c in self.changes.list(chat_id) if c["undo_state"] == "complete"][:12],
                "layout": LAYOUT if workspace.root == (self.store.directory / "workspaces" / chat_id).resolve() else {}}

    def reference(self, chat_id, path, start=1, end=None):
        workspace = self.workspace(chat_id)
        if type(start) is not int or start < 1 or end is not None and (type(end) is not int or end < start):
            raise FeatureError("Use a valid file line range.")
        text = workspace.read(workspace.path(path))
        lines = text.splitlines()
        end = len(lines) if end is None else end
        if start > max(1, len(lines)) or end > len(lines) or end - start + 1 > 400:
            raise FeatureError("Reference up to 400 existing lines, for example @file.py:1-100.")
        excerpt = "\n".join(lines[start - 1:end])
        if len(excerpt) > 24000:
            raise FeatureError("This reference is too large. Choose fewer lines.")
        return {"path": path, "start_line": start, "end_line": end, "content": excerpt,
                "sha256": hashlib.sha256(text.encode()).hexdigest(), "workspace": str(workspace.root)}

    def references(self, chat_id, content):
        references, seen = [], set()
        for match in REFERENCE.finditer(content):
            value = match.group(1) or match.group(2)
            if not match.group(1):
                value = value.rstrip(",;).?!")
            parsed = re.fullmatch(r"(.+?)(?::(\d+)(?:-(\d+))?)?", value)
            if not parsed:
                raise FeatureError("Choose a project file after @.")
            path, start, end = parsed.groups()
            key = (path, start, end)
            if key in seen:
                continue
            seen.add(key)
            if len(seen) > 8:
                raise FeatureError("Reference at most eight project files per message.")
            references.append(self.reference(chat_id, path, int(start or 1), int(end or start) if start else None))
        return references

    def run_checks(self, context, chat_id, enabled):
        from local_agent import Workspace
        project = self.get(chat_id)
        workspace = self.workspace(chat_id)
        results = []
        context.checks = results
        for check in project["checks"]:
            context.check()
            before = inventory(workspace.root)
            result = {"name": check["name"], "argv": check["argv"], "state": "not_run",
                      "input_sha256": before["sha256"], "exit_code": None}
            if not enabled:
                result["error"] = "Enable commands in Settings > Agent to run checks."
            else:
                try:
                    record = Workspace.execute(workspace, context, "run_command", {"argv": check["argv"]}, True)
                    result.update(command_id=record["id"], exit_code=record["exit_code"], output=record["output"],
                                  state="passed")
                    if (any(name in check["argv"] for name in ("unittest", "pytest"))
                            and re.search(r"\bRan 0 tests?\b|\bno tests ran\b", record["output"], re.IGNORECASE)):
                        result.update(state="unresolved", error="The configured runner reported that no tests ran.")
                except (FeatureError, OSError) as error:
                    record = context.commands[-1] if context.commands else {}
                    result.update(state="failed", error=str(error), exit_code=record.get("exit_code"),
                                  command_id=record.get("id"), output=record.get("output", ""))
                after = inventory(workspace.root)
                result["input_changed"] = before["sha256"] != after["sha256"] or not after["complete"]
                if result["state"] == "passed" and (not before["complete"] or result["input_changed"]):
                    result.update(state="unresolved", error="Project inputs changed during the check or exceeded the hash limit.")
            results.append(result)
            context.update(checks=results)
        return {"checks": results, "passed": bool(results) and all(c["state"] == "passed" for c in results)}

    def suggest_checks(self, chat_id):
        workspace = self.workspace(chat_id)
        checks = []
        package = workspace.path("package.json")
        if package.is_file():
            try:
                scripts = json.loads(workspace.read(package)).get("scripts", {})
                if isinstance(scripts, dict):
                    checks.extend({"name": name.capitalize(), "argv":
                                   (["cmd.exe", "/d", "/c"] if os.name == "nt" else []) + ["npm", "run", name]}
                                  for name in ("test", "lint", "build") if isinstance(scripts.get(name), str))
            except (ValueError, AttributeError):
                pass
        tests = workspace.path("tests")
        if tests.is_dir() and any(path.name.startswith("test") and path.suffix == ".py" for path in tests.iterdir()):
            python = sys.executable if not getattr(sys, "frozen", False) else shutil.which("python3") or "python3"
            checks.append({"name": "Python tests", "argv": [python, "-m", "unittest", "discover", "-s", "tests"]})
        return checks[:4]

    def checkpoint(self, context, chat_id, phase, pending=None):
        job = context.manager.get(context.id)
        workspace = self.workspace(chat_id)
        version = inventory(workspace.root)
        if pending:
            arguments = pending.get("arguments", {})
            pending = {"tool": pending["tool"], "arguments": {key: arguments[key] for key in ("path", "argv") if key in arguments},
                       "arguments_sha256": hashlib.sha256(json.dumps(arguments, sort_keys=True).encode()).hexdigest()}
        data = {"id": uuid.uuid4().hex, "job_id": context.id, "created": time.time(), "phase": phase,
                "workspace": str(workspace.root), "task": job.get("task", ""),
                "tasks": job.get("tasks", []), "changes": job.get("changes", []),
                "checks": job.get("checks", []), "commands": job.get("commands", [])[-8:],
                "artifact_checks": job.get("artifact_checks", []), "context_usage": job.get("context_usage"),
                "files": version["files"], "complete_inventory": version["complete"],
                "pending": pending, "state": "action_pending" if pending else "saved"}
        for command in data["commands"]:
            command["output"] = command.get("output", "")[-2000:]
        with self.store.connection() as db:
            db.execute("INSERT INTO checkpoints VALUES (?, ?, ?, ?)",
                       (data["id"], chat_id, data["created"], json.dumps(data)))
            db.execute("DELETE FROM checkpoints WHERE chat_id=? AND id NOT IN "
                       "(SELECT id FROM checkpoints WHERE chat_id=? ORDER BY created DESC LIMIT 30)", (chat_id, chat_id))
        context.update(checkpoint_id=data["id"])
        return data

    def checkpoints(self, chat_id):
        self.store.chat(chat_id)
        with self.store.connection() as db:
            rows = db.execute("SELECT data FROM checkpoints WHERE chat_id=? ORDER BY created DESC", (chat_id,))
            return [{key: value for key, value in json.loads(row["data"]).items() if key not in ("files", "commands")}
                    for row in rows]

    def resume_context(self, chat_id, checkpoint_id):
        if not isinstance(checkpoint_id, str):
            raise FeatureError("Choose a valid checkpoint.")
        with self.store.connection() as db:
            row = db.execute("SELECT data FROM checkpoints WHERE id=? AND chat_id=?", (checkpoint_id, chat_id)).fetchone()
        if not row:
            raise FeatureError("Checkpoint not found in this conversation.", 404)
        data = json.loads(row["data"])
        workspace = self.workspace(chat_id)
        if data["workspace"] != str(workspace.root):
            raise FeatureError("Restore this checkpoint's project folder before continuing.")
        current = inventory(workspace.root)
        old = data.pop("files")
        data["changed_since_checkpoint"] = sorted(path for path in set(old) | set(current["files"])
                                                 if old.get(path) != current["files"].get(path))
        data["current_inventory_complete"] = current["complete"]
        return data

    def queue(self, chat_id=None):
        with self.store.connection() as db:
            rows = db.execute("SELECT * FROM followups " + ("WHERE chat_id=? " if chat_id else "")
                              + "ORDER BY created, rowid", (chat_id,) if chat_id else ())
            return [{**json.loads(row["data"]), "id": row["id"], "chat_id": row["chat_id"],
                     "state": row["state"], "created": row["created"]} for row in rows]

    def enqueue(self, chat_id, body):
        self.store.chat(chat_id)
        content, kind = body.get("content"), body.get("kind")
        if not isinstance(content, str) or not content.strip() or len(content) > 100000 or kind not in ("chat", "agent"):
            raise FeatureError("Queue a Chat or Agent message under 100,000 characters.")
        key = body.get("request_id") or uuid.uuid4().hex
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key):
            raise FeatureError("Invalid queue request ID.")
        with self.lock, self.store.connection() as db:
            existing = db.execute("SELECT chat_id, data FROM followups WHERE id=?", (key,)).fetchone()
            if existing:
                saved = json.loads(existing["data"])
                if existing["chat_id"] != chat_id or saved["content"] != content.strip() or saved["kind"] != kind:
                    raise FeatureError("This queue request ID was already used for a different message.", 409)
                return key
            count = db.execute("SELECT count(*) FROM followups WHERE state IN ('queued','paused','starting','running')").fetchone()[0]
            if count >= 20:
                raise FeatureError("The follow-up queue is full (20 messages).")
            data = {"content": content.strip(), "kind": kind, "error": ""}
            db.execute("INSERT INTO followups VALUES (?, ?, ?, 'queued', ?)",
                       (key, chat_id, time.time(), json.dumps(data)))
        return key

    def queue_action(self, chat_id, key, action, content=None):
        if not isinstance(action, str):
            raise FeatureError("Choose a valid queue action.")
        with self.lock, self.store.connection() as db:
            row = db.execute("SELECT * FROM followups WHERE id=? AND chat_id=?", (key, chat_id)).fetchone()
            if not row:
                raise FeatureError("Queued message not found.", 404)
            if row["state"] not in ("queued", "paused"):
                raise FeatureError("This item has already started. Inspect its saved result instead.", 409)
            data = json.loads(row["data"])
            if action == "edit":
                if not isinstance(content, str) or not content.strip() or len(content) > 100000:
                    raise FeatureError("Enter a message under 100,000 characters.")
                data["content"] = content.strip()
            states = {"cancel": "cancelled", "pause": "paused", "resume": "queued", "edit": row["state"]}
            if action not in states:
                raise FeatureError("Unknown queue action.")
            db.execute("UPDATE followups SET state=?, data=? WHERE id=?", (states[action], json.dumps(data), key))

    def claim(self):
        with self.lock, self.store.connection() as db:
            row = db.execute("SELECT * FROM followups WHERE state='queued' ORDER BY created, rowid LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE followups SET state='starting' WHERE id=?", (row["id"],))
            return {**json.loads(row["data"]), "id": row["id"], "chat_id": row["chat_id"]}

    def queue_result(self, key, state, **values):
        with self.lock, self.store.connection() as db:
            row = db.execute("SELECT data FROM followups WHERE id=?", (key,)).fetchone()
            if row:
                data = {**json.loads(row["data"]), **values}
                db.execute("UPDATE followups SET state=?, data=? WHERE id=?", (state, json.dumps(data), key))

    def pause_queue(self):
        with self.lock, self.store.connection() as db:
            db.execute("UPDATE followups SET state='paused' WHERE state='queued'")
