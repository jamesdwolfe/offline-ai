import base64
import codecs
import http.client
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import app


def upload(name, content):
    return app.parse_upload({"name": name, "data": base64.b64encode(content).decode()})


class UploadTests(unittest.TestCase):
    def test_arbitrary_text_extensions_and_extensionless(self):
        for name in ["notes.txt", "code.py", "README", ".env", "query.sql", "data.weird", "page.html"]:
            with self.subTest(name=name):
                result = upload(name, b'<script>alert("not executed")</script>\n')
                self.assertEqual(result["kind"], "text")
                self.assertIn("<script>", result["content"])

    def test_unicode_encodings(self):
        for encoding in ["utf-8", "utf-8-sig", "utf-16", "utf-32"]:
            text = "Hello, \u4e16\u754c \U0001f600"
            self.assertEqual(upload("notes", text.encode(encoding))["content"], text)

    def test_bomless_utf16_and_windows_text(self):
        for encoding in ["utf-16-le", "utf-16-be", "cp1252"]:
            self.assertEqual(upload("notes", "Caf\u00e9 notes".encode(encoding))["content"], "Caf\u00e9 notes")

    def test_reject_binary_and_empty_files(self):
        for raw in [b"", b"%PDF-1.7 text", b"PK\x03\x04abcd", b"\x00\xff\x00\x01", b"\x1f\x8bxx"]:
            with self.subTest(raw=raw), self.assertRaises(app.AppError):
                upload("fake.txt", raw)

    def test_svg_is_text_not_an_executable_image(self):
        result = upload("image.svg", b"<svg><script>alert(1)</script></svg>")
        self.assertEqual(result["kind"], "text")

    def test_image_signature_overrides_filename(self):
        result = upload("not-really.txt", b"\x89PNG\r\n\x1a\npayload")
        self.assertEqual(result["kind"], "image")
        self.assertTrue(result["content"].startswith("data:image/png;base64,"))

    def test_traversal_filename_is_just_a_basename(self):
        self.assertEqual(upload("../../private/name.txt", b"hello")["name"], "name.txt")
        self.assertEqual(upload("C:\\private\\name.txt", b"hello")["name"], "name.txt")

    def test_invalid_base64(self):
        with self.assertRaises(app.AppError):
            app.parse_upload({"name": "file", "data": "!@"})

    def test_large_files_are_accepted_without_truncation(self):
        text = b"a" * (app.MAX_TEXT + 1)
        self.assertEqual(upload("large.txt", text)["content"], text.decode())
        image = b"\x89PNG\r\n\x1a\n" + b"a" * (8 * 1024 * 1024)
        result = upload("large.png", image)
        self.assertEqual(base64.b64decode(result["content"].split(",")[1]), image)


class SettingsTests(unittest.TestCase):
    def test_defaults_have_no_system_instructions(self):
        self.assertEqual(app.DEFAULTS["system_prompt"], "")
        self.assertTrue(app.DEFAULTS["thinking"])
        self.assertTrue(app.DEFAULTS["agent_commands"])

    def test_validation_rejects_invalid_numeric_values(self):
        for key, value in [("temperature", float("nan")), ("temperature", True),
                           ("temperature", 3), ("max_tokens", 1), ("context_size", 8192.5)]:
            with self.subTest(key=key, value=value), self.assertRaises(app.AppError):
                app.validate_settings({key: value}, app.DEFAULTS)

    def test_output_must_fit_context(self):
        with self.assertRaises(app.AppError):
            app.validate_settings({"context_size": 4096, "max_tokens": 4096}, app.DEFAULTS)

    def test_agent_turn_budget_supports_long_and_unlimited_runs(self):
        self.assertEqual(app.DEFAULTS["agent_steps"], 256)
        for value in (0, 3, 256, 10000, 9007199254740991):
            self.assertEqual(app.validate_settings({"agent_steps": value}, app.DEFAULTS)["agent_steps"], value)
        for value in (-1, 1, 2, 3.5, True, "0", float("nan"), float("inf"), 9007199254740992):
            with self.subTest(value=value), self.assertRaises(app.AppError):
                app.validate_settings({"agent_steps": value}, app.DEFAULTS)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="offline-ai-test-")
        self.store = app.Store(Path(self.temp.name))
        self.chat = self.store.create_chat()["id"]

    def tearDown(self):
        self.temp.cleanup()

    def test_single_instance_lock_releases_on_close(self):
        with app.acquire_instance_lock(Path(self.temp.name)):
            with self.assertRaises(app.AppError):
                app.acquire_instance_lock(Path(self.temp.name))
        with app.acquire_instance_lock(Path(self.temp.name)):
            pass

    def message(self, role="user", state="complete", **extra):
        result = {"id": app.identifier(), "role": role, "content": "hello",
                  "created": time.time(), "state": state, **extra}
        self.store.save_message(self.chat, result)
        return result

    def test_history_and_settings_survive_reopen(self):
        self.message()
        self.store.save_settings({**app.DEFAULTS, "temperature": 0.2})
        reopened = app.Store(Path(self.temp.name))
        self.assertEqual(reopened.chat(self.chat)["messages"][0]["content"], "hello")
        self.assertEqual(reopened.settings()["temperature"], 0.2)

    def test_new_defaults_fill_missing_settings_without_overriding_saved_opt_outs(self):
        self.assertTrue(self.store.settings()["thinking"])
        self.assertTrue(self.store.settings()["agent_commands"])
        self.store.save_settings({"temperature": 0.2})
        self.assertTrue(self.store.settings()["thinking"])
        self.assertTrue(self.store.settings()["agent_commands"])
        self.store.save_settings({"thinking": False, "agent_commands": False})
        reopened = app.Store(Path(self.temp.name))
        self.assertFalse(reopened.settings()["thinking"])
        self.assertFalse(reopened.settings()["agent_commands"])

    def test_interrupted_generation_is_marked_on_reopen(self):
        self.message("assistant", "streaming")
        reopened = app.Store(Path(self.temp.name))
        self.assertEqual(reopened.chat(self.chat)["messages"][0]["state"], "interrupted")

    def test_attachment_scope_and_cascade_delete(self):
        attachment = upload("notes.txt", b"Local fact: violet 742.")
        self.store.add_upload(self.chat, attachment)
        other = self.store.create_chat()["id"]
        with self.assertRaises(app.AppError):
            self.store.attachment(other, attachment["id"])
        self.store.delete_chat(self.chat)
        with self.assertRaises(app.AppError):
            self.store.attachment(self.chat, attachment["id"])

    def test_saved_attachment_cannot_be_removed_independently(self):
        attachment = upload("file", b"hello")
        self.store.add_upload(self.chat, attachment)
        self.message(attachment_ids=[attachment["id"]])
        with self.assertRaises(app.AppError):
            self.store.remove_upload(self.chat, attachment["id"])

    def test_model_context_preserves_text_and_image_payloads(self):
        text = upload("notes", b"Important untruncated content")
        image = upload("picture", b"\xff\xd8\xffexample")
        for attachment in (text, image):
            self.store.add_upload(self.chat, attachment)
        self.message(attachment_ids=[text["id"], image["id"]])
        self.message("assistant", "error", content="bad response")
        messages = app.model_messages(self.store, self.chat, app.DEFAULTS)
        self.assertEqual(len(messages), 1)
        self.assertIn("Important untruncated content", messages[0]["content"][1]["text"])
        self.assertEqual(messages[0]["content"][2]["type"], "image_url")


class FakeConnection:
    sock = None

    def __init__(self, raw, status=200):
        self.raw = raw
        self.status = status
        self.payload = None

    def request(self, method, path, body, headers):
        self.payload = json.loads(body)

    def getresponse(self):
        response = io.BytesIO(self.raw)
        response.status = self.status
        return response

    def close(self):
        pass


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="offline-ai-http-test-")
        self.application = app.Application(Path(self.temp.name))
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.server.app = self.application
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.chat = self.application.store.create_chat()["id"]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.application.closing = True
        self.application.jobs.close()
        self.temp.cleanup()

    def request(self, path, body=None, headers=None, method=None, auth=True):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        actual = {"Content-Type": "application/json"}
        if auth:
            actual["X-Local-Token"] = self.application.token
        actual.update(headers or {})
        connection.request(method or ("POST" if body is not None else "GET"), path,
                           json.dumps(body) if body is not None else None, actual)
        response = connection.getresponse()
        status, raw, response_headers = response.status, response.read(), response.headers
        connection.close()
        return status, raw, response_headers

    def test_auth_host_and_origin_guards(self):
        self.assertEqual(self.request("/api/chats", auth=False)[0], 403)
        self.assertEqual(self.request("/api/bootstrap", headers={"Host": "attacker.example"})[0], 403)
        self.assertEqual(self.request("/api/bootstrap", headers={"Origin": "https://attacker.example"})[0], 403)
        self.assertEqual(self.request("/api/bootstrap", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("/api/bootstrap", auth=False)[0], 200)

    def test_no_static_path_traversal_and_strict_csp(self):
        self.assertEqual(self.request("/../../app.py")[0], 404)
        status, raw, headers = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_empty_upload_and_bad_json_types(self):
        self.assertEqual(self.request(f"/api/chats/{self.chat}/uploads", {"name": "x", "data": ""})[0], 400)
        self.assertEqual(self.request("/api/settings", [1, 2])[0], 400)

    def test_large_uploads_and_project_imports_are_not_rejected_by_json_limit(self):
        original = b"Large local file\n" + b"a" * (10 * 1024 * 1024)
        payload = {"name": "large.txt", "data": base64.b64encode(original).decode()}
        self.assertGreater(len(json.dumps(payload)), app.MAX_BODY)
        status, raw, _ = self.request(f"/api/chats/{self.chat}/uploads", payload)
        self.assertEqual(status, 201, raw[:300])
        stored = self.application.store.attachment(self.chat, json.loads(raw)["id"])
        self.assertEqual(stored["content"].encode(), original)
        status, raw, _ = self.request(f"/api/chats/{self.chat}/project-file",
                                      {**payload, "path": "documents/large.txt"})
        self.assertEqual(status, 200, raw[:300])
        project = self.application.store.projects.workspace(self.chat)
        self.assertEqual((project.root / "documents/large.txt").read_bytes(), original)

    def test_non_file_requests_still_reject_oversized_json(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            connection.putrequest("POST", "/api/settings")
            connection.putheader("Content-Type", "application/json")
            connection.putheader("X-Local-Token", self.application.token)
            connection.putheader("Content-Length", str(app.MAX_BODY + 1))
            connection.endheaders()
            self.assertEqual(connection.getresponse().status, 413)
        finally:
            connection.close()

    def test_chat_rejects_unloaded_model_without_mutation(self):
        status = self.request(f"/api/chats/{self.chat}/stream", {"content": "Hello"})[0]
        self.assertEqual(status, 503)
        self.assertEqual(self.application.store.chat(self.chat)["messages"], [])

    def stream_with_fake(self, connection, body=None, vision=True):
        runtime = self.application.runtime
        with patch.object(runtime, "status", return_value={"state": "ready", "vision": vision}), \
                patch.object(runtime, "connection", return_value=connection):
            return self.request(f"/api/chats/{self.chat}/stream", body or {"content": "hello"})

    def test_real_stream_format_and_persistence(self):
        packet = {"choices": [{"delta": {"content": "Hello \u4e16\u754c"}, "finish_reason": None}]}
        connection = FakeConnection(("data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n").encode())
        status, raw, _ = self.stream_with_fake(connection)
        self.assertEqual(status, 200)
        frames = [json.loads(frame[6:]) for frame in raw.decode().split("\n\n") if frame]
        self.assertEqual(frames[-1]["message"]["state"], "complete")
        self.assertEqual(frames[-1]["message"]["content"], "Hello \u4e16\u754c")
        self.assertTrue(connection.payload["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(len(self.application.store.chat(self.chat)["messages"]), 2)

    def test_chat_respects_saved_thinking_opt_out(self):
        self.application.store.save_settings({"thinking": False})
        connection = FakeConnection(b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: [DONE]\n\n')
        self.assertEqual(self.stream_with_fake(connection)[0], 200)
        self.assertFalse(connection.payload["chat_template_kwargs"]["enable_thinking"])

    def test_upstream_error_is_saved_and_retry_reuses_user_message(self):
        error = FakeConnection(b'{"error":{"message":"context is too large"}}', 400)
        _, raw, _ = self.stream_with_fake(error)
        self.assertIn(b"context is too large", raw)
        self.assertEqual(self.application.store.chat(self.chat)["messages"][-1]["state"], "error")
        okay = FakeConnection(b'data: {"choices":[{"delta":{"content":"Retried"}}]}\n\ndata: [DONE]\n\n')
        self.stream_with_fake(okay, {"retry": True})
        messages = self.application.store.chat(self.chat)["messages"]
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[-1]["content"], "Retried")

    def test_premature_stream_end_is_not_success(self):
        self.stream_with_fake(FakeConnection(b'data: {"choices":[]}\n\n'))
        message = self.application.store.chat(self.chat)["messages"][-1]
        self.assertEqual(message["state"], "error")
        self.assertIn("before the reply finished", message["error"])

    def test_vision_error_does_not_destroy_history(self):
        attachment = upload("image.png", b"\x89PNG\r\n\x1a\nfake")
        store = self.application.store
        store.add_upload(self.chat, attachment)
        store.save_message(self.chat, {"id": app.identifier(), "role": "user", "content": "image",
                           "state": "complete", "created": time.time(), "attachment_ids": [attachment["id"]]})
        status, _, _ = self.stream_with_fake(FakeConnection(b""), vision=False)
        self.assertEqual(status, 400)
        self.assertEqual(len(store.chat(self.chat)["messages"]), 1)

    def test_generation_lock_blocks_concurrent_writes(self):
        self.application.generation_lock.acquire()
        try:
            self.assertEqual(self.request(f"/api/chats/{self.chat}/stream", {"content": "hello"})[0], 409)
            self.assertEqual(self.request(f"/api/chats/{self.chat}", method="DELETE")[0], 409)
            self.assertEqual(self.request(f"/api/chats/{self.chat}/project", {})[0], 409)
            self.assertEqual(self.request("/api/model/stop", {})[0], 409)
        finally:
            self.application.generation_lock.release()

    def test_project_save_response_allows_immediate_check_request(self):
        self.application.store.save_settings({**app.DEFAULTS, "agent_commands": True})
        entered, release, returned = threading.Event(), threading.Event(), threading.Event()
        respond = app.Handler.respond
        project_path = f"/api/chats/{self.chat}/project"

        def delayed_response(handler, data, status=200, **kwargs):
            respond(handler, data, status, **kwargs)
            if handler.path == project_path:
                entered.set()
                release.wait(5)
                returned.set()

        with patch.object(app.Handler, "respond", delayed_response):
            try:
                status, raw, _ = self.request(project_path, {
                    "checks": [{"name": "Python", "argv": [sys.executable, "-c", "print('checked')"]}]
                })
                self.assertEqual(status, 200, raw)
                self.assertTrue(entered.wait(1))
                status, raw, _ = self.request(f"/api/chats/{self.chat}/checks", {})
                self.assertEqual(status, 202, raw)
                job = json.loads(raw)
                deadline = time.monotonic() + 5
                while job["state"] == "running" or job["state"] == "queued":
                    self.assertLess(time.monotonic(), deadline)
                    threading.Event().wait(0.01)
                    job = self.application.jobs.public(job["id"])
                self.assertEqual(job["state"], "complete", job)
                self.assertEqual(job["checks"][0]["state"], "passed")
                self.assertIn("checked", job["checks"][0]["output"])
            finally:
                release.set()
                self.assertTrue(returned.wait(2))

    def test_project_file_responses_follow_lock_cleanup(self):
        observed = []
        respond = app.Handler.respond

        def inspect_response(handler, data, status=200, **kwargs):
            observed.append(self.application.generation_lock.locked())
            return respond(handler, data, status, **kwargs)

        with patch.object(app.Handler, "respond", inspect_response):
            for action, body in (("folder", {"path": "docs"}),
                                 ("project-file", {"path": "docs/note.txt", "content": "hello"})):
                with self.subTest(action=action):
                    status, raw, _ = self.request(f"/api/chats/{self.chat}/{action}", body)
                    self.assertEqual(status, 200, raw)
        self.assertEqual(observed, [False, False])

    def test_stream_done_is_emitted_after_execution_cleanup(self):
        observed = []
        event = app.Handler.event

        def inspect_event(handler, payload):
            if payload["type"] == "done":
                observed.append((self.application.generation_lock.locked(), self.application.active))
            return event(handler, payload)

        with patch.object(app.Handler, "event", inspect_event):
            status, _, _ = self.stream_with_fake(FakeConnection(b"data: [DONE]\n\n"))
        self.assertEqual(status, 200)
        self.assertEqual(observed, [(False, None)])


if __name__ == "__main__":
    unittest.main()
