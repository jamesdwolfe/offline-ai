"""Regression scenarios found while preparing the cross-platform release."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import threading
import unittest
from unittest.mock import Mock, patch
import wave

import app
import app_paths
from download_model import ASSETS
from local_agent import Workspace
from local_engines import Engines
from local_jobs import Cancelled, FeatureError
from local_media import Comfy, Media
from model_library import ModelLibrary, download_asset, repository_files
from native.package_windows import pe_machine
from platform_support import child_environment, read_log_tail
from test_features import Context, LocalTest, schema


class ReleaseRecoveryTests(LocalTest):
    def test_fast_process_output_is_complete_and_utf8(self):
        job = self.jobs.submit("command", "UTF8", lambda ctx: {
            "content": ctx.process([sys.executable, "-c", "print('\\u4f60\\u597d')"])})
        result = self.wait(job)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["content"].strip(), "\u4f60\u597d")

    def test_process_timeout_ends_the_job_and_releases_owner(self):
        released = threading.Event()
        job = self.jobs.submit("command", "Timeout", lambda ctx: {
            "content": ctx.process([sys.executable, "-c", "import time; time.sleep(20)"], timeout=0.05)},
            finalizer=released.set)
        result = self.wait(job)
        self.assertEqual(result["state"], "error")
        self.assertIn("time limit", result["error"])
        self.assertTrue(released.wait(2))

    def test_cancel_running_process_is_not_reported_as_complete(self):
        ready = threading.Event()
        def task(context):
            ready.set()
            return {"content": context.process([sys.executable, "-c", "import time; time.sleep(20)"])}
        job = self.jobs.submit("command", "Cancel", task)
        self.assertTrue(ready.wait(2))
        self.jobs.cancel(job["id"])
        self.assertEqual(self.wait(job)["state"], "cancelled")

    def test_logs_use_independent_reader_and_mark_truncation(self):
        path = self.root / "log"
        path.write_bytes(b"0123456789")
        self.assertEqual(read_log_tail(path, 4), "[Earlier output omitted]\n6789")

    def test_explicit_child_environment_does_not_reinherit_credentials(self):
        with patch.dict(os.environ, {"PRIVATE_TEST_TOKEN": "do-not-inherit"}):
            result = child_environment({"PATH": "/usr/bin", "PYTHONPATH": "/wrong",
                                        "_PYI_APPLICATION_HOME_DIR": "/old", "OFFLINE_AI_BUNDLE_ROOT": "/bundle"})
        self.assertNotIn("PRIVATE_TEST_TOKEN", result)
        self.assertNotIn("PYTHONPATH", result)
        self.assertNotIn("_PYI_APPLICATION_HOME_DIR", result)
        self.assertNotIn("OFFLINE_AI_BUNDLE_ROOT", result)
        self.assertEqual(result["PYTHONUTF8"], "1")

    def test_long_history_summary_keeps_old_active_job_and_omits_large_trace(self):
        pending = self.jobs.submit("agent", "Pending", lambda ctx: ctx.approve("Wait", "details"))
        self.wait(pending, "approval")
        with self.store.connection() as db:
            for index in range(110):
                item = {"id": str(index), "created": index, "state": "complete", "kind": "agent",
                        "steps": [{"detail": "x" * 20000}], "content": "x" * 20000}
                db.execute("INSERT INTO jobs VALUES (?, ?)", (str(index), json.dumps(item)))
        summaries = self.jobs.list(summaries=True)
        self.assertTrue(any(item["id"] == pending["id"] for item in summaries))
        self.assertLess(len(json.dumps(summaries)), 50000)
        self.assertTrue(all("steps" not in item for item in summaries))
        self.jobs.cancel(pending["id"])
        self.wait(pending)

    def test_switching_away_preserves_bundled_vision_association(self):
        models = self.root / "models"
        models.mkdir()
        original = models / ASSETS[0][0]
        projector = models / ASSETS[1][0]
        original.write_bytes(b"GGUF")
        projector.write_bytes(b"GGUF")
        other = self.root / "other.gguf"
        other.write_bytes(b"GGUF")
        self.store.save_settings({**app.DEFAULTS, "model_path": str(other), "projector_path": ""})
        with patch("model_library.model_directory", return_value=models):
            entry = next(item for item in ModelLibrary(self.store, self.jobs).list() if item["path"] == str(original))
        self.assertEqual(entry["projector"], str(projector))

    def test_selected_model_respects_explicit_text_only_setting(self):
        models = self.root / "models"
        models.mkdir()
        original = models / ASSETS[0][0]
        original.write_bytes(b"GGUF")
        (models / ASSETS[1][0]).write_bytes(b"GGUF")
        self.store.save_settings({**app.DEFAULTS, "model_path": str(original), "projector_path": ""})
        with patch("model_library.model_directory", return_value=models):
            entry = ModelLibrary(self.store, self.jobs).list()[0]
        self.assertEqual(entry["projector"], "")

    def test_corrupt_download_can_be_retried_without_manual_cleanup(self):
        good = b"GGUF-good"
        asset = {"filename": "model.gguf", "size": len(good), "sha256": hashlib.sha256(good).hexdigest()}
        bad = io.BytesIO(b"GGUF-wrong"[:len(good)])
        bad.status, bad.headers = 200, {}
        with patch("model_library.hf_open", return_value=bad), self.assertRaises(FeatureError):
            download_asset(Context(), "owner/model", "a" * 40, asset, self.root)
        self.assertFalse((self.root / "model.gguf.partial").exists())
        self.assertTrue(list(self.root.glob("*.invalid-*")))
        fresh = io.BytesIO(good)
        fresh.status, fresh.headers = 200, {}
        with patch("model_library.hf_open", return_value=fresh):
            path = download_asset(Context(), "owner/model", "a" * 40, asset, self.root)
        self.assertEqual(path.read_bytes(), good)

    def test_oversized_partial_is_quarantined_before_retry(self):
        content = b"GGUF"
        asset = {"filename": "small.gguf", "size": 4, "sha256": hashlib.sha256(content).hexdigest()}
        (self.root / "small.gguf.partial").write_bytes(b"old corrupt data")
        response = io.BytesIO(content)
        response.status, response.headers = 200, {}
        with patch("model_library.hf_open", return_value=response):
            self.assertEqual(download_asset(Context(), "owner/model", "a" * 40, asset, self.root).read_bytes(), content)

    def test_windows_drive_and_device_paths_are_rejected_on_every_host(self):
        workspace = Workspace(self.root, self.root / "backups")
        for path in ("C:/outside.txt", "C:outside.txt", "file.txt:stream", "NUL", "CON.txt", "\\\\server\\share\\file"):
            with self.subTest(path=path), self.assertRaises(FeatureError):
                workspace.path(path)

    def test_model_metadata_cannot_write_a_windows_drive_path(self):
        data = {"sha": "a" * 40, "siblings": [
            {"rfilename": "C:/escape.gguf", "lfs": {"sha256": "b" * 64, "size": 10}},
            {"rfilename": "safe.gguf", "lfs": {"sha256": "b" * 64, "size": 10}}]}
        response = io.BytesIO(json.dumps(data).encode())
        with patch("model_library.hf_open", return_value=response):
            files = repository_files("owner/model")["files"]
        self.assertEqual([item["filename"] for item in files], ["safe.gguf"])

    def test_truncated_wav_is_rejected_before_whisper_launch(self):
        memory = io.BytesIO()
        with wave.open(memory, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b"\0\0" * 3200)
        truncated = base64.b64encode(memory.getvalue()[:64]).decode()
        with self.assertRaisesRegex(FeatureError, "truncated"):
            Engines(self.store, self.jobs).transcribe(Context(), truncated, app.DEFAULTS)

    def test_media_cleanup_failure_does_not_hide_original_error(self):
        settings = {**app.DEFAULTS, "image_checkpoint": "image.safetensors"}
        responses = [schema(), {"prompt_id": "test"},
                     {"test": {"status": {"status_str": "error", "messages": ["original render failure"]}}},
                     FeatureError("cleanup disconnected")]
        with patch.object(Comfy, "request", side_effect=responses), self.assertRaisesRegex(FeatureError, "original render failure"):
            Media(self.store).generate(Context(), "image", "test", {}, settings, self.store.create_chat()["id"])

    def test_media_cancel_remains_cancelled_if_engine_is_unreachable(self):
        settings = {**app.DEFAULTS, "image_checkpoint": "image.safetensors"}
        context = Context()
        def request(client, path, body=None, **kwargs):
            if path == "/object_info":
                return schema()
            if path == "/prompt":
                return {"prompt_id": "test"}
            if path.startswith("/history/"):
                context.cancelled.set()
                return {}
            raise FeatureError("engine unavailable")
        with patch.object(Comfy, "request", request), self.assertRaises(Cancelled):
            Media(self.store).generate(context, "image", "test", {}, settings, self.store.create_chat()["id"])

    def test_comfy_accepts_empty_control_acknowledgements_only(self):
        connection = Mock()
        connection.getresponse.return_value.status = 200
        connection.getresponse.return_value.read.return_value = b""
        with patch("local_media.http.client.HTTPConnection", return_value=connection):
            client = Comfy(app.DEFAULTS["comfy_url"])
            self.assertEqual(client.request("/queue", {"delete": ["own-job"]}), {})
            self.assertEqual(client.request("/interrupt", {"prompt_id": "own-job"}), {})
            for path, body in (("/queue", None), ("/object_info", None), ("/prompt", {"prompt": {}})):
                with self.subTest(path=path), self.assertRaises(FeatureError):
                    client.request(path, body)

    def test_media_cancellation_targets_only_its_own_prompt(self):
        context, actions = Context(), []
        settings = {**app.DEFAULTS, "image_checkpoint": "image.safetensors"}
        def request(client, path, body=None, **kwargs):
            if path == "/object_info":
                return schema()
            if path == "/prompt":
                return {"prompt_id": "own-job"}
            if path.startswith("/history/"):
                context.cancelled.set()
                return {}
            actions.append((path, body))
            return {"queue_running": [[1, "own-job"]]} if body is None else {}
        with patch.object(Comfy, "request", request), self.assertRaises(Cancelled):
            Media(self.store).generate(context, "image", "test", {}, settings, self.store.create_chat()["id"])
        self.assertEqual(actions, [("/queue", {"delete": ["own-job"]}), ("/queue", None),
                                   ("/interrupt", {"prompt_id": "own-job"})])

    def test_windows_bundle_paths_are_relative_to_distribution(self):
        bundle = self.root.resolve() / "Windows App"
        bundle.mkdir()
        (bundle / "build-manifest.json").write_text("{}")
        with patch.object(app_paths.sys, "platform", "win32"), patch.dict(os.environ, {
                "OFFLINE_AI_BUNDLE_ROOT": str(bundle), "LOCALAPPDATA": str(self.root / "local")}):
            self.assertEqual(app_paths.model_directory(), bundle / "models")
            self.assertEqual(app_paths.bundled_runtime(), bundle / "runtime" / "llama-server.exe")
            self.assertEqual(app_paths.data_directory(), self.root / "local" / "Offline AI")

    def test_pe_validator_checks_real_header_not_filename(self):
        data = bytearray(128)
        data[:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, 64)
        data[64:68] = b"PE\0\0"
        struct.pack_into("<H", data, 68, 0x8664)
        path = self.root / "fixture.exe"
        path.write_bytes(data)
        self.assertEqual(pe_machine(path), 0x8664)
        path.write_bytes(b"not an executable")
        with self.assertRaises(RuntimeError):
            pe_machine(path)


if __name__ == "__main__":
    unittest.main()
