"""Conflict-aware, per-file undo of recorded text-tool writes."""
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from local_jobs import FeatureError


class ChangeHistory:
    def __init__(self, projects):
        self.projects, self.store = projects, projects.store
        with self.store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS file_undos (
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                message_id TEXT NOT NULL, path TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(chat_id, message_id, path))""")

    def receipt(self, chat_id, message_id, path):
        with self.store.connection() as db:
            row = db.execute("SELECT data FROM file_undos WHERE chat_id=? AND message_id=? AND path=?",
                             (chat_id, message_id, path)).fetchone()
        return json.loads(row["data"]) if row else None

    def save_receipt(self, chat_id, message_id, path, data):
        with self.store.connection() as db:
            db.execute("INSERT OR REPLACE INTO file_undos VALUES (?, ?, ?, ?)",
                       (chat_id, message_id, path, json.dumps(data)))

    def list(self, chat_id):
        root = self.projects.get(chat_id)["workspace"]
        results = []
        for message in reversed(self.store.chat(chat_id)["messages"]):
            if message.get("workspace") != root:
                continue
            for change in message.get("changes", []):
                receipt = self.receipt(chat_id, message["id"], change["path"])
                results.append({**change, "message_id": message["id"], "created": message["created"],
                                "undoable": "backup_key" in change and message["state"] != "streaming",
                                "undo_state": receipt["state"] if receipt else None})
                if len(results) >= 60:
                    return results
        return results

    def get(self, chat_id, body):
        if not isinstance(body.get("message_id"), str) or not isinstance(body.get("path"), str):
            raise FeatureError("Choose a saved file change.")
        entry = next((item for item in self.list(chat_id)
                      if item["message_id"] == body["message_id"] and item["path"] == body["path"]), None)
        if not entry or not entry["undoable"]:
            raise FeatureError("This change has no restorable file record.", 409)
        return entry

    @staticmethod
    def backup(workspace, change):
        key = change.get("backup_key")
        if key is None and change["action"] == "created":
            return None
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise FeatureError("The original file backup is unavailable.", 409)
        try:
            text = (workspace.backups / (key + ".txt")).read_bytes()
        except OSError:
            raise FeatureError("The original file backup is unavailable.", 409)
        if hashlib.sha256(text).hexdigest() != change.get("before_sha256"):
            raise FeatureError("The original file backup failed its integrity check.", 409)
        return text

    @staticmethod
    def current(workspace, target):
        if not target.exists():
            return None
        workspace.read(target)
        raw = target.read_bytes()
        return raw

    def preview(self, chat_id, body):
        change = self.get(chat_id, body)
        workspace = self.projects.workspace(chat_id)
        before = self.backup(workspace, change)
        target = workspace.path(change["path"])
        now = self.current(workspace, target)
        diff = "".join(difflib.unified_diff((before or b"").decode("utf-8").splitlines(True),
                                          (now or b"").decode("utf-8").splitlines(True),
                                          fromfile=change["path"] + " (before)",
                                          tofile=change["path"] + " (current)"))
        return {"diff": diff[:24000], "limited": len(diff) > 24000,
                "conflict": now is None or hashlib.sha256(now).hexdigest() != change.get("raw_sha256", change["sha256"]),
                "undo_state": change["undo_state"]}

    def undo(self, chat_id, body):
        change = self.get(chat_id, body)
        workspace = self.projects.workspace(chat_id)
        path = change["path"]
        before = self.backup(workspace, change)
        receipt = self.receipt(chat_id, change["message_id"], path)
        if receipt and receipt["state"] == "complete":
            return {"ok": True, "already_undone": True}
        target = workspace.path(path)
        now = self.current(workspace, target)
        # A prepared receipt makes interruption recovery explicit and idempotent.
        if receipt and receipt["state"] == "prepared" and now == before:
            receipt.update(state="complete", finished=time.time())
            self.save_receipt(chat_id, change["message_id"], path, receipt)
            return {"ok": True, "recovered": True}
        if now is None or hashlib.sha256(now).hexdigest() != change.get("raw_sha256", change["sha256"]):
            raise FeatureError("This file changed after that response. Undo stopped without replacing your edits.", 409)
        recovery_key = hashlib.sha256(("undo:" + chat_id + change["message_id"] + path).encode() + now).hexdigest()
        workspace.backups.mkdir(parents=True, exist_ok=True)
        (workspace.backups / (recovery_key + ".txt")).write_bytes(now)
        receipt = {"state": "prepared", "recovery_key": recovery_key, "created": time.time()}
        self.save_receipt(chat_id, change["message_id"], path, receipt)
        temporary = None
        try:
            if before is not None:
                with tempfile.NamedTemporaryFile(mode="wb", dir=target.parent, delete=False) as output:
                    temporary = Path(output.name)
                    output.write(before)
                temporary.chmod(target.stat().st_mode & 0o777)
            if workspace.path(path) != target or self.current(workspace, target) != now:
                raise FeatureError("The file changed during undo. Nothing was replaced.", 409)
            if before is None:
                target.unlink()
            else:
                os.replace(temporary, target)
            receipt.update(state="complete", finished=time.time())
            self.save_receipt(chat_id, change["message_id"], path, receipt)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return {"ok": True, "path": path, "removed_created_file": before is None}
