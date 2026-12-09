"""Resource discovery shared by source runs and the relocatable macOS bundle."""
import os
from pathlib import Path
import sys


def data_directory():
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Offline AI"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Offline AI"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "offline-ai"


def windows_bundle():
    if sys.platform == "win32":
        root = os.environ.get("OFFLINE_AI_BUNDLE_ROOT")
        if root and (Path(root) / "build-manifest.json").is_file():
            return Path(root).resolve()
    return None


def bundle_contents():
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        # Contents/Helpers/OfflineAIServer.app/Contents/MacOS/offline-ai-server
        return Path(sys.executable).resolve().parents[4]
    return None


def model_directory():
    windows = windows_bundle()
    if windows:
        return windows / "models"
    contents = bundle_contents()
    return (contents / "Resources" if contents else Path(__file__).resolve().parent) / "models"


def default_model_path(filename):
    # Future model downloads belong here, never inside a signed app bundle.
    managed = data_directory() / "models" / filename
    return managed if managed.is_file() else model_directory() / filename


def bundled_runtime():
    windows = windows_bundle()
    if windows:
        return windows / "runtime" / "llama-server.exe"
    contents = bundle_contents()
    return contents / "Helpers" / "llama" / "llama-server" if contents else None


def inference_environment(binary):
    env = dict(os.environ)
    # Keep inherited llama.cpp settings from enabling tools, downloads, or tunnels.
    for name in list(env):
        if name.startswith("LLAMA_ARG_") or name in ("LLAMA_API_KEY", "GGML_BACKEND_PATH"):
            env.pop(name)
    return env


def inference_directory(binary):
    bundled = bundled_runtime()
    if bundled and Path(binary).resolve() == bundled.resolve():
        return str(bundled.parent)
    return None
