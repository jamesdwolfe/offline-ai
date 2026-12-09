"""ComfyUI startup and request coordination without downloads or a GPU."""
import os
import sys
from unittest.mock import MagicMock, Mock, patch

import app
from local_engines import Engines
from local_jobs import Cancelled, FeatureError
from local_media import Comfy, ComfyUnavailable, build_graph
from test_features import Context, LocalTest, schema


class MediaStartupTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.engine = Engines(self.store, self.jobs)
        self.context = Context()
        socket_probe = patch("local_engines.socket.create_connection", side_effect=ConnectionRefusedError)
        socket_probe.start()
        self.addCleanup(socket_probe.stop)

    def test_reuses_reachable_external_engine_without_starting_process(self):
        with patch.object(Comfy, "schema", return_value=schema()), patch.object(self.engine, "start") as start:
            self.engine.ensure_ready(self.context, app.DEFAULTS)
        start.assert_not_called()

    def test_offline_engine_starts_once_and_waits_for_catalog(self):
        process = Mock()
        process.poll.return_value = None
        responses = [ComfyUnavailable("offline", 503), ComfyUnavailable("loading", 503), schema()]
        with patch.object(Comfy, "schema", side_effect=responses), \
                patch.object(self.engine, "start", return_value=(process, True)) as start:
            self.engine.ensure_ready(self.context, app.DEFAULTS)
        start.assert_called_once()
        self.assertEqual(self.context.values["stage"], "ComfyUI connected")

    def test_busy_external_service_is_awaited_without_spawning_duplicate(self):
        responses = [ComfyUnavailable("busy", 503), ComfyUnavailable("busy", 503), schema()]
        with patch("local_engines.socket.create_connection", return_value=MagicMock()), \
                patch.object(Comfy, "schema", side_effect=responses), \
                patch.object(self.engine, "start") as start:
            self.engine.ensure_ready(self.context, app.DEFAULTS)
        start.assert_not_called()
        self.assertEqual(self.context.values["stage"], "ComfyUI connected")

    def test_busy_external_service_timeout_does_not_stop_it(self):
        with patch("local_engines.socket.create_connection", return_value=MagicMock()), \
                patch.object(Comfy, "schema", side_effect=ComfyUnavailable("busy", 503)), \
                patch.object(self.engine, "start") as start, \
                patch("local_engines.stop_process_tree") as stop, \
                self.assertRaisesRegex(FeatureError, "local service"):
            self.engine.ensure_ready(self.context, app.DEFAULTS, timeout=0)
        start.assert_not_called()
        stop.assert_not_called()

    def test_invalid_service_does_not_trigger_launch(self):
        with patch.object(Comfy, "schema", side_effect=FeatureError("Not ComfyUI")), \
                patch.object(self.engine, "start") as start, self.assertRaisesRegex(FeatureError, "Not ComfyUI"):
            self.engine.ensure_ready(self.context, app.DEFAULTS)
        start.assert_not_called()

    def test_startup_timeout_cleans_up_only_owned_new_process(self):
        for started in (True, False):
            process = Mock()
            process.poll.return_value = None
            self.engine.process = process
            with patch.object(Comfy, "schema", side_effect=ComfyUnavailable("offline", 503)), \
                    patch.object(self.engine, "start", return_value=(process, started)), \
                    patch("local_engines.stop_process_tree") as stop, self.assertRaisesRegex(FeatureError, "ready"):
                self.engine.ensure_ready(self.context, app.DEFAULTS, timeout=0)
            self.assertEqual(stop.call_count, int(started))

    def test_cancellation_during_startup_stops_new_process(self):
        process = Mock()
        process.poll.return_value = None
        def start(_):
            self.engine.process = process
            self.context.cancelled.set()
            return process, True
        with patch.object(Comfy, "schema", side_effect=ComfyUnavailable("offline", 503)), \
                patch.object(self.engine, "start", side_effect=start), \
                patch("local_engines.stop_process_tree") as stop, self.assertRaises(Cancelled):
            self.engine.ensure_ready(self.context, app.DEFAULTS)
        stop.assert_called_once()

    def test_startup_exit_includes_dependency_diagnostic(self):
        (self.store.directory / "media-engine.log").write_text("ModuleNotFoundError: torch")
        process = Mock()
        process.poll.return_value = 1
        with patch.object(Comfy, "schema", side_effect=ComfyUnavailable("offline", 503)), \
                patch.object(self.engine, "start", return_value=(process, False)), \
                self.assertRaisesRegex(FeatureError, "ModuleNotFoundError: torch"):
            self.engine.ensure_ready(self.context, app.DEFAULTS)

    def test_missing_installation_never_spawns_or_downloads(self):
        with patch("local_engines.subprocess.Popen") as spawn, self.assertRaisesRegex(FeatureError, "Install"):
            self.engine.start(app.DEFAULTS)
        spawn.assert_not_called()

    def test_managed_installation_is_discovered_and_concurrent_starts_reuse_process(self):
        root = self.engine.directory / "ComfyUI"
        root.mkdir(parents=True)
        (root / "main.py").write_text("# fixture")
        executable = self.engine.directory / "comfy-venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        executable.parent.mkdir(parents=True)
        executable.symlink_to(sys.executable)
        process = Mock()
        process.poll.return_value = None
        with patch("local_engines.subprocess.Popen", return_value=process) as spawn:
            self.assertEqual(self.engine.start(app.DEFAULTS), (process, True))
            self.assertEqual(self.engine.start(app.DEFAULTS), (process, False))
            with self.assertRaisesRegex(FeatureError, "different address"):
                self.engine.start({**app.DEFAULTS, "comfy_url": "http://127.0.0.1:9999"})
        spawn.assert_called_once()

    def test_single_checkpoint_is_selected_but_missing_or_ambiguous_models_are_not(self):
        graph, _ = build_graph("image", "Test", {}, app.DEFAULTS, schema())
        self.assertEqual(graph["1"]["inputs"]["ckpt_name"], "image.safetensors")
        for names in ([], ["one.safetensors", "two.safetensors"]):
            nodes = schema()
            nodes["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"] = [names]
            with self.assertRaises(FeatureError):
                build_graph("image", "Test", {}, app.DEFAULTS, nodes)
        with self.assertRaises(FeatureError):
            build_graph("image", "Test", {}, {**app.DEFAULTS, "image_checkpoint": "missing"}, schema())

    def test_image_job_connects_before_unloading_chat_and_preserves_failure(self):
        application = app.Application(self.root / "application")
        events = []
        prepared = (Mock(), {}, 42)
        def prepare(*_):
            events.append("prepare")
            if events.count("prepare") == 1:
                raise ComfyUnavailable("offline", 503)
            return prepared
        try:
            with patch.object(application.media, "prepare", side_effect=prepare), \
                    patch.object(application.engines, "ensure_ready", side_effect=lambda *_: events.append("ready")), \
                    patch.object(application.runtime, "stop", side_effect=lambda: events.append("unload")), \
                    patch.object(application.media, "generate", return_value={"content": "fixture"}) as generate:
                job = application.start_job(application.store.create_chat()["id"], {"kind": "image", "content": "Test"})
                worker = application.jobs.threads.get(job["id"])
                if worker:
                    worker.join(3)
                self.assertEqual(application.jobs.public(job["id"])["state"], "complete")
                self.assertEqual(events, ["prepare", "ready", "prepare", "unload"])
                self.assertEqual(generate.call_args.args[-1], prepared)
            with patch.object(application.media, "prepare", side_effect=ComfyUnavailable("offline", 503)), \
                    patch.object(application.engines, "ensure_ready", side_effect=FeatureError("Missing resources")), \
                    patch.object(application.runtime, "stop") as stop:
                job = application.start_job(application.store.create_chat()["id"], {"kind": "image", "content": "Test"})
                worker = application.jobs.threads.get(job["id"])
                if worker:
                    worker.join(3)
                self.assertEqual(application.jobs.public(job["id"])["state"], "error")
                stop.assert_not_called()
                self.assertFalse(application.generation_lock.locked())
        finally:
            application.closing = True
            application.jobs.close()
