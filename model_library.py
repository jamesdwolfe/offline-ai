"""Local GGUF inventory and explicit, checksum-verified Hugging Face downloads."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import threading
import time
from urllib.parse import quote, urlsplit
import urllib.error
import urllib.request
import uuid

from app_paths import model_directory
from download_model import ASSETS, REPOSITORY
from local_jobs import FeatureError

RECOMMENDED = [
    {"name": "DeepSeek / Qwen3.5 9B Heretic", "repository": REPOSITORY, "note": "Included: chat and vision"},
    {"name": "Qwen3 4B", "repository": "Qwen/Qwen3-4B-GGUF", "note": "Smaller general-purpose model"},
    {"name": "Hermes 3 8B", "repository": "NousResearch/Hermes-3-Llama-3.1-8B-GGUF",
     "note": "Text and tool use"},
]


class ModelRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or not any(
                (parsed.hostname or "") == host or (parsed.hostname or "").endswith("." + host)
                for host in ("huggingface.co", "hf.co")):
            raise FeatureError("Model download redirected outside Hugging Face.")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def hf_open(url, headers=None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), ModelRedirect())
    return opener.open(urllib.request.Request(url, headers=headers or {}), timeout=30)


def repository_name(value):
    if not isinstance(value, str):
        raise FeatureError("Enter a Hugging Face owner/repository.")
    value = value.strip().removeprefix("https://huggingface.co/").strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value) or ".." in value:
        raise FeatureError("Use a Hugging Face owner/repository, not a file URL.")
    return value


def repository_files(value, extensions=(".gguf",)):
    repository = repository_name(value)
    try:
        with hf_open(f"https://huggingface.co/api/models/{repository}/revision/main?blobs=true") as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise FeatureError("This repository listing is too large.")
        data = json.loads(raw)
    except (urllib.error.URLError, ValueError) as error:
        raise FeatureError(f"Could not read the public model repository: {error}")
    revision = data.get("sha", "")
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise FeatureError("The repository did not provide an immutable revision.")
    files = []
    for item in data.get("siblings", []):
        filename = item.get("rfilename", "")
        parts = PurePosixPath(filename)
        lfs = item.get("lfs") or {}
        digest = lfs.get("sha256", lfs.get("oid", ""))
        size = lfs.get("size", item.get("size"))
        if (filename.lower().endswith(extensions) and not parts.is_absolute()
                and ".." not in parts.parts and "\\" not in filename and ":" not in filename
                and not PureWindowsPath(filename).is_reserved()
                and re.fullmatch(r"[a-f0-9]{64}", digest or "")
                and isinstance(size, int) and 0 < size <= 200 * 1024 ** 3):
            files.append({"filename": filename, "size": size, "sha256": digest,
                          "projector": "mmproj" in filename.lower()})
    return {"repository": repository, "revision": revision, "files": files,
            "license": (data.get("cardData") or {}).get("license", "See model card")}


def checksum(path, context=None):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
            if context:
                context.check()
            result.update(chunk)
    return result.hexdigest()


def download_asset(context, repository, revision, asset, directory, target_name=None, file_index=1, file_count=1):
    target = directory / (target_name or asset["filename"])
    target.parent.mkdir(parents=True, exist_ok=True)
    size, digest = asset["size"], asset["sha256"]
    context.update(stage=f"Preparing {target.name}", download_phase="preparing", file_name=target.name,
                   file_index=file_index, file_count=file_count, received=0, total=size,
                   speed=None, eta=None, progress=None)
    if target.is_file():
        context.update(stage=f"Verifying {target.name}", download_phase="verifying",
                       received=min(target.stat().st_size, size))
        if target.stat().st_size == size and checksum(target, context) == digest:
            context.update(stage=f"Ready: {target.name}", download_phase="ready", received=size, progress=1)
            return target
        raise FeatureError("An existing model failed verification; move it aside before downloading again.")
    partial = target.with_name(target.name + ".partial")
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > size:
        partial.rename(partial.with_name(partial.name + ".invalid-" + uuid.uuid4().hex))
        offset = 0
    if shutil.disk_usage(directory).free < size - offset + 128 * 1024 ** 2:
        raise FeatureError("Not enough free disk space for this model.")
    if offset < size:
        context.update(stage=f"Connecting: {target.name}", download_phase="connecting", received=offset)
        url = f"https://huggingface.co/{repository}/resolve/{revision}/{quote(asset['filename'], safe='/')}"
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        with hf_open(url, headers) as response:
            if offset and response.status != 206:
                offset = 0
            if offset and not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                raise FeatureError("The server returned an inconsistent download range.")
            started, last_update, resumed = time.monotonic(), None, offset
            context.update(stage=f"Downloading {target.name}", download_phase="downloading",
                           received=offset, progress=offset / size)
            with partial.open("ab" if offset else "wb") as output:
                while True:
                    context.check()
                    block = response.read(2 * 1024 * 1024)
                    if not block:
                        break
                    offset += len(block)
                    if offset > size:
                        raise FeatureError("The download exceeded its declared size.")
                    output.write(block)
                    now = time.monotonic()
                    if last_update is None or now - last_update >= 0.25 or offset == size:
                        elapsed = now - started
                        speed = (offset - resumed) / elapsed if elapsed >= 0.25 else None
                        context.update(progress=offset / size, received=offset, speed=speed,
                                       eta=(size - offset) / speed if speed else None)
                        last_update = now
    context.update(stage=f"Verifying {target.name}", download_phase="verifying",
                   progress=None, received=offset, speed=None, eta=None)
    if partial.stat().st_size != size:
        raise FeatureError("The download ended early. Retry to resume the partial file.")
    if checksum(partial, context) != digest:
        partial.rename(partial.with_name(partial.name + ".invalid-" + uuid.uuid4().hex))
        raise FeatureError("Model checksum did not match. The bad file was quarantined; retry starts a fresh download.")
    context.check()
    os.replace(partial, target)
    context.update(stage=f"Ready: {target.name}", download_phase="ready", received=size, progress=1)
    return target


class ModelLibrary:
    def __init__(self, store, jobs):
        self.store, self.jobs = store, jobs
        self.download_lock = threading.Lock()
        self.directory = store.directory / "models"
        with store.connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS model_library (id TEXT PRIMARY KEY, data TEXT NOT NULL)")

    def register(self, path, name="", projector=""):
        path = Path(path).expanduser().resolve()
        if not path.is_file() or path.suffix.lower() != ".gguf":
            raise FeatureError("Select an existing GGUF model.")
        with path.open("rb") as source:
            if source.read(4) != b"GGUF":
                raise FeatureError("This file is not a GGUF model.")
        if projector:
            projector = str(Path(projector).expanduser().resolve())
            if not Path(projector).is_file():
                raise FeatureError("The selected projector does not exist.")
        entry = {"id": hashlib.sha256(str(path).encode()).hexdigest()[:24],
                 "name": (name.strip() or path.stem)[:120], "path": str(path),
                 "projector": projector, "size": path.stat().st_size}
        with self.store.connection() as db:
            db.execute("INSERT OR REPLACE INTO model_library VALUES (?, ?)",
                       (entry["id"], json.dumps(entry)))
        return entry

    def list(self):
        with self.store.connection() as db:
            entries = [json.loads(row["data"]) for row in db.execute("SELECT data FROM model_library")]
        known = {item["path"] for item in entries}
        settings = self.store.settings()
        candidates = [Path(settings["model_path"])]
        candidates += [path for path in model_directory().glob("*.gguf") if "mmproj" not in path.name.lower()]
        for path in candidates:
            if str(path) not in known and path.is_file():
                projector = settings["projector_path"] if str(path) == settings["model_path"] else ""
                if path == model_directory() / ASSETS[0][0] and str(path) != settings["model_path"]:
                    matching = model_directory() / ASSETS[1][0]
                    if matching.is_file():
                        projector = str(matching)
                entries.append({"id": hashlib.sha256(str(path).encode()).hexdigest()[:24],
                                "name": path.stem, "path": str(path), "size": path.stat().st_size,
                                "projector": projector})
                known.add(str(path))
        for entry in entries:
            entry["available"] = Path(entry["path"]).is_file()
            entry["selected"] = entry["path"] == settings["model_path"]
        return entries

    def get(self, entry_id):
        entry = next((item for item in self.list() if item["id"] == entry_id), None)
        if not entry or not entry["available"]:
            raise FeatureError("This local model is no longer available.", 404)
        return entry

    def download(self, body):
        repository = repository_name(body.get("repository"))
        model, projector = body.get("filename"), body.get("projector", "")
        if not isinstance(model, str) or not isinstance(projector, str):
            raise FeatureError("Choose a model file and an optional vision projector.")
        if any(re.search(r"-\d{5}-of-\d{5}\.gguf$", name, re.I) for name in (model, projector)):
            raise FeatureError("Split GGUFs need every shard. Download them together and import the first shard locally.")
        if not self.download_lock.acquire(blocking=False):
            raise FeatureError("A model download is already running.", 409)

        def task(context):
            context.update(stage="Reading immutable model metadata")
            listing = repository_files(repository)
            selected = []
            for name in [model] + ([projector] if projector else []):
                asset = next((item for item in listing["files"] if item["filename"] == name), None)
                if not asset:
                    raise FeatureError("The selected file is missing or has no verified SHA-256 metadata.")
                selected.append(asset)
            root = self.directory / repository.replace("/", "--") / listing["revision"]
            root.mkdir(parents=True, exist_ok=True)
            paths = [download_asset(context, repository, listing["revision"], asset, root,
                                    file_index=index, file_count=len(selected))
                     for index, asset in enumerate(selected, 1)]
            entry = self.register(paths[0], projector=str(paths[1]) if len(paths) > 1 else "")
            return {"model": entry, "content": f"Downloaded and verified {entry['name']}."}

        try:
            return self.jobs.submit("download", model, task, finalizer=self.download_lock.release)
        except Exception:
            self.download_lock.release()
            raise
