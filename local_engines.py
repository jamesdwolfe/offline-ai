"""Opt-in local engine setup, lifecycle, and browser dictation."""
import base64
import binascii
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
import zipfile

from local_jobs import FeatureError
from local_media import Comfy, ComfyUnavailable, local_address
from model_library import download_asset, repository_files
from app_paths import windows_bundle
from platform_support import child_environment, executable_name, process_options, read_log_tail, stop_process_tree

MEDIA_ASSETS = {
    "image": [("stabilityai/stable-diffusion-xl-base-1.0", "sd_xl_base_1.0.safetensors",
               "checkpoints", "image_checkpoint")],
    "video": [
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
         "diffusion_models", "video_model"),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/text_encoders/umt5_xxl_fp16.safetensors",
         "text_encoders", "video_clip"),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/vae/wan_2.1_vae.safetensors", "vae", "video_vae")],
}


def binary(name):
    bundled = windows_bundle()
    if bundled and name == "whisper-cli":
        path = bundled / "runtime" / "whisper" / "whisper-cli.exe"
        if path.is_file():
            return str(path)
    roots = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/homebrew/opt/python@3.12/bin", "/usr/local/opt/python@3.12/bin")
    filename = executable_name(name)
    return shutil.which(filename) or next((str(Path(root) / filename) for root in roots
                                          if (Path(root) / filename).is_file()), None)


def external_python():
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        for version in ("312", "313", "314"):
            candidate = local / "Programs" / "Python" / ("Python" + version) / "python.exe"
            if candidate.is_file():
                return str(candidate)
        return None
    return binary("python3.12")


def unpack_engine(raw, destination):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > 15000 or sum(item.file_size for item in entries) > 512 * 1024 ** 2:
            raise FeatureError("Engine archive exceeds its extraction limits.")
        for item in entries:
            path = PurePosixPath(item.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in item.filename or ":" in item.filename
                    or (item.external_attr >> 16) & 0o170000 == 0o120000):
                raise FeatureError("The engine archive contains an unsafe path.")
            parts = path.parts[1:]
            if not parts:
                continue
            target = destination.joinpath(*parts)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)


class Engines:
    def __init__(self, store, jobs):
        self.store, self.jobs = store, jobs
        self.directory = store.directory / "engines"
        self.install_lock = threading.Lock()
        self.process = None
        self.process_address = None
        self.process_lock = threading.Lock()

    def install(self, kind):
        if kind not in ("comfy", "image", "video", "voice"):
            raise FeatureError("Unknown local component.")
        if not self.install_lock.acquire(blocking=False):
            raise FeatureError("Another local component is being installed.", 409)

        def task(context):
            self.directory.mkdir(parents=True, exist_ok=True)
            if kind == "comfy":
                self.install_comfy(context)
            elif kind == "voice":
                brew = binary("brew")
                if not binary("whisper-cli"):
                    if not brew:
                        raise FeatureError("Set whisper-cli in settings. The Windows portable release includes it; "
                                           "on Mac it can be installed with Homebrew.")
                    context.trace("Installing whisper.cpp", "Homebrew packages are installed only after this explicit setup action.")
                    context.process([brew, "install", "whisper-cpp"], timeout=1800,
                                    env={**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1"})
                listing = repository_files("ggerganov/whisper.cpp", (".bin",))
                asset = next((item for item in listing["files"] if item["filename"] == "ggml-base.en.bin"), None)
                if not asset:
                    raise FeatureError("The verified Whisper base.en model was not found.")
                voice = self.directory / "voice"
                voice.mkdir(exist_ok=True)
                path = download_asset(context, listing["repository"], listing["revision"], asset, voice)
                self.store.save_settings({**self.store.settings(), "whisper_path": binary("whisper-cli"),
                                          "whisper_model_path": str(path)})
            else:
                settings = self.store.settings()
                root = Path(settings["comfy_directory"]).expanduser()
                if not (root / "main.py").is_file():
                    raise FeatureError("Set up ComfyUI before downloading media models.")
                changes = {}
                assets = MEDIA_ASSETS[kind]
                for index, (repository, filename, folder, setting) in enumerate(assets, 1):
                    context.update(stage="Reading model metadata", download_phase="preparing",
                                   file_name=Path(filename).name, file_index=index, file_count=len(assets),
                                   received=0, total=None, progress=None, speed=None, eta=None)
                    listing = repository_files(repository, (".safetensors",))
                    asset = next((item for item in listing["files"] if item["filename"] == filename), None)
                    if not asset:
                        raise FeatureError(f"The verified asset {filename} is unavailable. Check the model repository.")
                    target = root / "models" / folder
                    target.mkdir(parents=True, exist_ok=True)
                    path = download_asset(context, repository, listing["revision"], asset, target, Path(filename).name,
                                          file_index=index, file_count=len(assets))
                    changes[setting] = path.name
                self.store.save_settings({**self.store.settings(), **changes})
            return {"content": "Local component installed. Media models may require restarting ComfyUI."}
        try:
            label = {"comfy": "Media engine", "voice": "Whisper", "image": "SDXL", "video": "Wan 2.1"}[kind]
            return self.jobs.submit("setup", label, task, finalizer=self.install_lock.release)
        except Exception:
            self.install_lock.release()
            raise

    def install_comfy(self, context):
        python = external_python()
        if not python:
            if sys.platform == "win32":
                raise FeatureError("Install Python 3.12+ from python.org for the optional media engine, "
                                   "or configure an existing ComfyUI installation. Bundled chat needs no Python install.")
            brew = binary("brew")
            if not brew:
                raise FeatureError("Install Homebrew first, or configure an existing ComfyUI and Python in settings.")
            context.trace("Installing Python 3.12", "Using Homebrew for the optional media engine only.")
            context.process([brew, "install", "python@3.12"], timeout=1800,
                            env={**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1"})
            python = binary("python3.12")
        if not python:
            raise FeatureError("Python 3.12 was not found after installation.")
        root = self.directory / "ComfyUI"
        environment = self.directory / "comfy-venv"
        if not (root / "main.py").is_file():
            context.trace("Downloading ComfyUI", "Official Comfy-Org repository; revision recorded locally.")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open("https://api.github.com/repos/Comfy-Org/ComfyUI/commits/master", timeout=30) as response:
                metadata = json.loads(response.read(1024 * 1024))
            revision = metadata.get("sha", "")
            if not re.fullmatch(r"[a-f0-9]{40}", revision):
                raise FeatureError("Could not resolve the official ComfyUI revision.")
            with opener.open(f"https://codeload.github.com/Comfy-Org/ComfyUI/zip/{revision}", timeout=60) as response:
                raw = response.read(128 * 1024 ** 2 + 1)
            if len(raw) > 128 * 1024 ** 2:
                raise FeatureError("The engine archive is too large.")
            with tempfile.TemporaryDirectory(prefix="offline-ai-comfy-source-") as temporary:
                staged = Path(temporary) / "ComfyUI"
                staged.mkdir()
                unpack_engine(raw, staged)
                (staged / "offline-ai-revision.txt").write_text(revision + "\n")
                if root.exists():
                    raise FeatureError("A partial ComfyUI folder already exists; configure or move it before reinstalling.")
                shutil.move(str(staged), root)
        context.trace("Installing local media dependencies", "Packages are isolated in the app's own environment.")
        context.process([python, "-m", "venv", str(environment)], timeout=120)
        executable = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        context.process([str(executable), "-m", "pip", "install", "--disable-pip-version-check",
                         "-r", str(root / "requirements.txt")], timeout=2400)
        context.process([str(executable), "-c", "import torch; print(torch.__version__)"], timeout=60)
        self.store.save_settings({**self.store.settings(), "comfy_directory": str(root),
                                  "comfy_python": str(executable)})

    def start(self, settings):
        with self.process_lock:
            host, port = local_address(settings["comfy_url"])
            if self.process and self.process.poll() is None:
                if self.process_address != (host, port):
                    raise FeatureError("The managed ComfyUI is running at a different address. Stop it before changing the URL.")
                return self.process, False
            root = Path(settings["comfy_directory"] or self.directory / "ComfyUI").expanduser().resolve()
            executable = Path(settings["comfy_python"] or self.directory / "comfy-venv" /
                              ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")).expanduser().absolute()
            if not (root / "main.py").is_file() or not executable.is_file() or not os.access(executable, os.X_OK):
                raise FeatureError("Install the media engine or configure its folder and Python executable.")
            with (self.store.directory / "media-engine.log").open("wb") as log:
                self.process = subprocess.Popen(
                    [str(executable), str(root / "main.py"), "--listen", host, "--port", str(port)],
                    cwd=root, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **process_options(),
                    env=child_environment({**os.environ, "PYTORCH_ENABLE_MPS_FALLBACK": "1"}))
            self.process_address = (host, port)
            return self.process, True

    def startup_error(self):
        log = self.store.directory / "media-engine.log"
        tail = read_log_tail(log, 6000) if log.is_file() else ""
        return "ComfyUI exited during startup. Check its Python dependencies and Media settings.\n" + tail

    def ensure_ready(self, context, settings, timeout=120):
        context.check()
        client = Comfy(settings["comfy_url"], timeout=2)
        try:
            client.schema()
            return
        except ComfyUnavailable:
            pass
        context.check()
        try:
            with socket.create_connection((client.host, client.port), timeout=0.5):
                occupied = True
        except OSError:
            occupied = False
        context.update(stage="Connecting to ComfyUI" if occupied else "Starting ComfyUI", progress=None)
        process, started = (None, False) if occupied else self.start(settings)
        deadline = time.monotonic() + timeout
        try:
            while True:
                context.check()
                if process is not None and process.poll() is not None:
                    raise FeatureError(self.startup_error(), 503)
                try:
                    client.schema()
                    context.check()
                    context.update(stage="ComfyUI connected")
                    return
                except ComfyUnavailable:
                    if time.monotonic() >= deadline:
                        detail = ("The local service did not become a ready ComfyUI. Check its logs and Media settings."
                                  if occupied else "ComfyUI did not become ready within two minutes. Check media-engine.log and Media settings.")
                        raise FeatureError(detail, 503)
                    context.cancelled.wait(0.25)
        except Exception:
            # Do not terminate a service that was already running before this request.
            if started:
                with self.process_lock:
                    if self.process is process:
                        stop_process_tree(process, timeout=8)
                        self.process = None
                        self.process_address = None
            raise

    def stop(self):
        with self.process_lock:
            if self.process:
                stop_process_tree(self.process, timeout=8)
            self.process = None
            self.process_address = None

    def transcribe(self, context, data, settings):
        try:
            raw = base64.b64decode(data, validate=True)
            if len(raw) > 8 * 1024 ** 2:
                raise ValueError("Audio is too large.")
            with wave.open(io.BytesIO(raw), "rb") as audio:
                if (audio.getnchannels() != 1 or audio.getsampwidth() != 2 or audio.getframerate() != 16000
                        or audio.getnframes() > 16000 * 120 or audio.getnframes() < 1600):
                    raise ValueError("Use 0.1-120 seconds of 16 kHz mono PCM audio.")
                if len(audio.readframes(audio.getnframes())) != audio.getnframes() * 2:
                    raise ValueError("The microphone recording is truncated.")
        except (ValueError, TypeError, binascii.Error, wave.Error, EOFError) as error:
            raise FeatureError(f"Invalid microphone recording: {error}")
        executable = settings["whisper_path"] or binary("whisper-cli")
        model = Path(settings["whisper_model_path"]).expanduser()
        if not executable or not model.is_file():
            raise FeatureError("Install local browser dictation in settings, or use native Mac dictation.")
        with tempfile.TemporaryDirectory(prefix="offline-ai-voice-") as directory:
            root = Path(directory)
            (root / "input.wav").write_bytes(raw)
            context.update(stage="Transcribing on this device")
            context.process([executable, "-m", str(model), "-f", str(root / "input.wav"),
                             "-otxt", "-of", str(root / "transcript"), "-nt"], timeout=180)
            text = (root / "transcript.txt").read_text(encoding="utf-8").strip()
            if not text or text.lower() in ("[blank_audio]", "[silence]", "(silence)"):
                raise FeatureError("No speech was recognized. Check the microphone and try again.")
        return {"content": text}
