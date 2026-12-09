import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import app
import app_paths
from native import macos_bundle, package_macos, package_windows


class PackageDestinationTests(unittest.TestCase):
    def test_mac_defaults_to_dist_root(self):
        with patch.object(package_macos.sys, "argv", ["package_macos.py"]), \
                patch.object(package_macos, "build") as build:
            package_macos.main()
        args = build.call_args.args[0]
        self.assertEqual(args.output_dir, package_macos.ROOT / "dist")
        self.assertEqual(args.version, "1.8.2")

    def test_windows_defaults_to_dist_root(self):
        with patch.object(package_windows.sys, "argv", ["package_windows.py"]), \
                patch.object(package_windows, "build") as build:
            package_windows.main()
        args = build.call_args.args[0]
        self.assertEqual(args.output_dir, package_windows.ROOT / "dist")
        self.assertEqual(args.version, "1.8.2")


class BundlePathTests(unittest.TestCase):
    def test_frozen_paths_follow_the_executable(self):
        executable = "/Applications/Offline AI.app/Contents/Helpers/OfflineAIServer.app/Contents/MacOS/offline-ai-server"
        with patch.object(app_paths.sys, "frozen", True, create=True), \
                patch.object(app_paths.sys, "executable", executable):
            self.assertEqual(app_paths.model_directory(),
                             Path("/Applications/Offline AI.app/Contents/Resources/models"))
            self.assertEqual(app_paths.bundled_runtime(),
                             Path("/Applications/Offline AI.app/Contents/Helpers/llama/llama-server"))

    def test_source_paths_still_work(self):
        with patch.object(app_paths.sys, "frozen", False, create=True):
            self.assertIsNone(app_paths.bundled_runtime())
            self.assertEqual(app_paths.model_directory(), app.ROOT / "models")

    def test_managed_model_is_preferred_only_when_present(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            with patch.object(app_paths, "data_directory", return_value=data), \
                    patch.object(app_paths, "model_directory", return_value=Path("/bundle/models")):
                self.assertEqual(app_paths.default_model_path("model.gguf"), Path("/bundle/models/model.gguf"))
                (data / "models").mkdir()
                (data / "models" / "model.gguf").write_bytes(b"fixture")
                self.assertEqual(app_paths.default_model_path("model.gguf"), data / "models" / "model.gguf")

    def test_default_paths_are_not_persisted_as_machine_specific_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            store = app.Store(Path(directory))
            store.save_settings({**app.DEFAULTS, "temperature": 0.3})
            with patch.dict(app.DEFAULTS, {"model_path": "/new/location/model.gguf"}):
                self.assertEqual(store.settings()["model_path"], "/new/location/model.gguf")
                self.assertEqual(store.settings()["temperature"], 0.3)

    def test_explicit_external_model_path_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            store = app.Store(Path(directory))
            store.save_settings({**app.DEFAULTS, "model_path": "/external/custom.gguf"})
            with patch.dict(app.DEFAULTS, {"model_path": "/new/location/model.gguf"}):
                self.assertEqual(store.settings()["model_path"], "/external/custom.gguf")

    def test_packaged_runtime_does_not_fall_back_to_homebrew(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = app.Runtime(Path(directory))
            binary = Path(directory) / "llama-server"
            with patch.object(app, "bundled_runtime", return_value=binary), \
                    patch.object(app.shutil, "which", side_effect=AssertionError("Must not use PATH")):
                self.assertIsNone(runtime.binary(app.DEFAULTS))
                binary.write_text("fixture")
                binary.chmod(0o755)
                self.assertEqual(runtime.binary(app.DEFAULTS), str(binary))

    def test_bundled_plugins_are_used_without_inherited_agent_options(self):
        binary = Path("/bundle/Contents/Helpers/llama/llama-server")
        with patch.object(app_paths, "bundled_runtime", return_value=binary), patch.dict(
                os.environ, {"LLAMA_ARG_CONNECT": "1", "LLAMA_ARG_TOOLS": "all",
                             "GGML_BACKEND_PATH": "/opt/homebrew/libexec"}):
            env = app_paths.inference_environment(binary)
            self.assertNotIn("GGML_BACKEND_PATH", env)
            self.assertEqual(app_paths.inference_directory(binary), str(binary.parent))
            self.assertIsNone(app_paths.inference_directory("/external/llama-server"))
            self.assertNotIn("LLAMA_ARG_CONNECT", env)
            self.assertNotIn("LLAMA_ARG_TOOLS", env)


class MachOBundleTests(unittest.TestCase):
    def test_plugin_directory_relocation_preserves_binary_offsets(self):
        directory = Path("/opt/homebrew/Cellar/ggml/1.2.0/libexec")
        marker = str(directory).encode() + b"\0"
        original = b"header\0" + marker + b"tail\0" + str(directory).encode() + b"/source.cpp\0"
        relocated = macos_bundle.localize_plugin_directories(original, [directory])
        self.assertEqual(len(relocated), len(original))
        self.assertNotIn(marker, relocated)
        self.assertEqual(relocated[:len(b"header\0")], b"header\0")
        self.assertEqual(relocated[len(b"header\0"):len(b"header\0") + len(marker)],
                         b"." + b"/" * (len(marker) - 2) + b"\0")
        self.assertEqual(relocated.index(b"tail\0"), original.index(b"tail\0"))
        self.assertIn(str(directory).encode() + b"/source.cpp\0", relocated)

    def test_parse_macos_requirements_identity_and_rpath(self):
        info = macos_bundle.parse_load_commands("""
          cmd LC_BUILD_VERSION
        minos 26.0
          sdk 26.5
          cmd LC_RPATH
         path @loader_path/../lib (offset 12)
          cmd LC_ID_DYLIB
         name @rpath/libexample.dylib (offset 24)
        """)
        self.assertEqual(info["minimum"], "26.0")
        self.assertEqual(info["rpaths"], ["@loader_path/../lib"])
        self.assertEqual(info["id"], "@rpath/libexample.dylib")

    def test_version_comparison_is_numeric(self):
        self.assertGreater(macos_bundle.version_tuple("26.0"), macos_bundle.version_tuple("12.7.6"))
        self.assertEqual(macos_bundle.version_tuple("12.0"), macos_bundle.version_tuple("12.0.0"))

    def test_system_libraries_are_not_copied(self):
        self.assertIsNone(macos_bundle.resolve_dependency(
            "/usr/lib/libSystem.B.dylib", Path("/example"), Path("/example")))

    def test_rpath_resolution_uses_the_original_loader(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "bin").mkdir()
            (root / "lib").mkdir()
            library = root / "lib" / "test.dylib"
            library.write_bytes(b"fixture")
            executable = root / "bin" / "server"
            with patch.object(macos_bundle, "inspect_image", return_value={"rpaths": ["@loader_path/../lib"]}):
                self.assertEqual(macos_bundle.resolve_dependency("@rpath/test.dylib", executable, executable),
                                 library.resolve())

    def test_unresolved_library_is_a_build_error(self):
        with patch.object(macos_bundle, "inspect_image", return_value={"rpaths": []}):
            with self.assertRaises(RuntimeError):
                macos_bundle.resolve_dependency("@rpath/missing.dylib", Path("/example"), Path("/example"))

    def test_audit_rejects_external_dependencies_and_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory)
            executable = bundle / "server"
            executable.write_bytes(b"\xcf\xfa\xed\xfe")
            info = {"dependencies": ["/opt/homebrew/lib/example.dylib"], "rpaths": [], "minimum": "26.0"}
            with patch.object(macos_bundle, "inspect_image", return_value=info), \
                    patch.object(macos_bundle, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "Nonportable dependency"):
                    macos_bundle.audit_bundle(bundle)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], ["lipo", executable, "-verify_arch", "arm64"])
                info["dependencies"] = []
                (bundle / "escaping-link").symlink_to("/usr/bin/python3")
                with self.assertRaisesRegex(RuntimeError, "Symlink escapes"):
                    macos_bundle.audit_bundle(bundle)


class DiskImageTests(unittest.TestCase):
    def test_disk_image_copy_checks_signature_before_compression(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source = work / "image"
            source.mkdir()
            destination = work / "Offline-AI.dmg"
            intermediate = work / "Offline-AI-uncompressed.dmg"
            intermediate.write_bytes(b"fixture")
            with patch.object(package_macos, "run") as run:
                package_macos.create_disk_image(source, destination)
            mountpoint = run.call_args_list[1].args[0][-1]
            self.assertEqual([call.args[0] for call in run.call_args_list], [
                ["hdiutil", "create", "-sectors", "262144", "-fs", "HFS+",
                 "-volname", "Offline AI", "-nospotlight", intermediate],
                ["hdiutil", "attach", intermediate, "-readwrite", "-nobrowse",
                 "-mountpoint", mountpoint],
                ["ditto", "--norsrc", "--noextattr", "--noqtn", source, mountpoint],
                ["codesign", "--verify", "--deep", "--strict", mountpoint / "Offline AI.app"],
                ["hdiutil", "detach", mountpoint],
                ["hdiutil", "convert", intermediate, "-format", "UDZO",
                 "-imagekey", "zlib-level=1", "-o", destination],
            ])
            self.assertFalse(intermediate.exists())
            self.assertFalse(mountpoint.exists())

    def test_bad_installer_signature_detaches_and_stops_the_build(self):
        def reject_signature(arguments):
            if arguments[0] == "codesign":
                raise subprocess.CalledProcessError(1, arguments)

        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            with patch.object(package_macos, "run", side_effect=reject_signature) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    package_macos.create_disk_image(work, work / "Offline-AI.dmg")
            self.assertEqual(run.call_args_list[-1].args[0][:2], ["hdiutil", "detach"])
            self.assertFalse(any(call.args[0][1] == "convert" for call in run.call_args_list))


if __name__ == "__main__":
    unittest.main()
