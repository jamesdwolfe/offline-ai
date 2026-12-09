"""ComfyUI protocol adapter and private, persistent generated media."""
import copy
import http.client
import json
from pathlib import Path
import secrets
import time
from urllib.parse import urlencode, urlsplit
import uuid

from local_jobs import Cancelled, FeatureError

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".mp4": "video/mp4", ".webm": "video/webm"}


def local_address(value):
    if not isinstance(value, str):
        raise FeatureError("Enter a local ComfyUI address.")
    try:
        address = urlsplit(value)
        port = address.port or 8188
    except ValueError:
        raise FeatureError("Invalid local engine address.")
    if (address.scheme != "http" or address.hostname not in ("127.0.0.1", "localhost", "::1")
            or address.username or address.password or address.query or address.fragment
            or address.path not in ("", "/") or not 1 <= port <= 65535):
        raise FeatureError("Media engines must use HTTP on localhost, with no path or credentials.")
    return "127.0.0.1" if address.hostname == "localhost" else address.hostname, port


class ComfyUnavailable(FeatureError):
    """The configured loopback service cannot currently be contacted."""


class Comfy:
    def __init__(self, address, timeout=20):
        self.host, self.port = local_address(address)
        self.timeout = timeout

    def request(self, path, body=None, binary=False, limit=16 * 1024 * 1024):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            connection.request("GET" if body is None else "POST", path,
                               None if body is None else json.dumps(body),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise FeatureError("The local engine returned too much data.")
            if response.status != 200:
                raise FeatureError(f"ComfyUI returned {response.status}: {raw[:1600].decode(errors='replace')}")
            # ComfyUI acknowledges these control actions with HTTP 200 and no JSON.
            if not raw and body is not None and path in ("/queue", "/interrupt") and not binary:
                return {}
            return raw if binary else json.loads(raw)
        except (OSError, http.client.HTTPException) as error:
            raise ComfyUnavailable(f"Cannot connect to ComfyUI at {self.host}:{self.port}: {error}.", 503)
        except ValueError:
            raise FeatureError("The local address did not return valid ComfyUI JSON. Check the URL in Media settings.")
        finally:
            connection.close()

    def schema(self):
        data = self.request("/object_info")
        if not isinstance(data, dict):
            raise FeatureError("The engine did not return a ComfyUI node catalog.")
        return data


def choices(schema, node, key):
    definition = schema.get(node, {}).get("input", {})
    value = (definition.get("required", {}).get(key) or definition.get("optional", {}).get(key) or [[]])[0]
    return value if isinstance(value, list) and all(isinstance(item, str) for item in value) else []


def number(body, name, default, low, high, multiple=1):
    value = body.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high or value % multiple:
        raise FeatureError(f"{name} must be a multiple of {multiple}, between {low} and {high}.")
    return value


def build_graph(kind, prompt, options, settings, schema):
    width = number(options, "width", 512, 256, 1536, 64)
    height = number(options, "height", 512 if kind == "image" else 320, 256, 1536, 64)
    steps = number(options, "steps", 20, 1, 60)
    seed = number(options, "seed", secrets.randbelow(2 ** 32), 0, 2 ** 53 - 1)
    negative = options.get("negative", "")
    if not isinstance(negative, str) or len(negative) > 8000:
        raise FeatureError("The negative prompt must be text under 8,000 characters.")
    custom = settings.get(f"{kind}_workflow", "").strip()
    if custom:
        try:
            graph = json.loads(custom)
        except ValueError:
            raise FeatureError("Custom workflows must be a ComfyUI API-format JSON object.")
        # Replace only explicit scalar placeholders, never interpolate executable code.
        replacements = {"{{prompt}}": prompt, "{{negative}}": negative, "{{seed}}": seed,
                        "{{width}}": width, "{{height}}": height, "{{steps}}": steps}

        def replace(value):
            if isinstance(value, str):
                return replacements.get(value, value)
            if isinstance(value, dict):
                return {key: replace(item) for key, item in value.items()}
            if isinstance(value, list):
                return [replace(item) for item in value]
            return value
        graph = replace(graph)
    elif kind == "image":
        checkpoint = options.get("checkpoint") or settings["image_checkpoint"]
        checkpoints = choices(schema, "CheckpointLoaderSimple", "ckpt_name")
        if not checkpoint and len(checkpoints) == 1:
            checkpoint = checkpoints[0]
        if checkpoint not in checkpoints:
            raise FeatureError("Choose an installed SD 1.x/SDXL checkpoint in media settings.")
        graph = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "5": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "positive": ["2", 0],
                  "negative": ["3", 0], "latent_image": ["4", 0], "seed": seed, "steps": steps,
                  "cfg": 7.0, "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0}},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "OfflineAI"}},
        }
    else:
        frames = number(options, "frames", 33, 9, 81)
        fps = number(options, "fps", 16, 8, 30)
        if frames % 4 != 1 or width > 832 or height > 832:
            raise FeatureError("Wan clips require 4n+1 frames and dimensions no larger than 832.")
        for setting, node, field in (("video_model", "UNETLoader", "unet_name"),
                                     ("video_clip", "CLIPLoader", "clip_name"), ("video_vae", "VAELoader", "vae_name")):
            if settings[setting] not in choices(schema, node, field):
                raise FeatureError("Select all three Wan 2.1 model, text encoder, and VAE files in settings.")
        if not {"CreateVideo", "SaveVideo"} <= schema.keys():
            raise FeatureError("This video workflow needs current ComfyUI CreateVideo and SaveVideo nodes.")
        graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": settings["video_model"], "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": settings["video_clip"], "type": "wan"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": settings["video_vae"]}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["2", 0]}},
            "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
            "7": {"class_type": "EmptyHunyuanLatentVideo", "inputs": {
                "width": width, "height": height, "length": frames, "batch_size": 1}},
            "8": {"class_type": "KSampler", "inputs": {"model": ["6", 0], "positive": ["4", 0],
                  "negative": ["5", 0], "latent_image": ["7", 0], "seed": seed, "steps": steps,
                  "cfg": 6.0, "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
            "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
            "10": {"class_type": "CreateVideo", "inputs": {"images": ["9", 0], "fps": fps}},
            "11": {"class_type": "SaveVideo", "inputs": {
                "video": ["10", 0], "filename_prefix": "OfflineAI", "format": "mp4", "codec": "h264"}},
        }
    if not isinstance(graph, dict) or not 1 <= len(graph) <= 300 or "nodes" in graph:
        raise FeatureError("Use an API-format workflow, not the editor's canvas JSON.")
    for node in graph.values():
        if not isinstance(node, dict) or node.get("class_type") not in schema or not isinstance(node.get("inputs"), dict):
            raise FeatureError("The workflow contains a missing node or invalid inputs.")
    return graph, seed


class Media:
    def __init__(self, store):
        self.store = store
        self.directory = store.directory / "media"
        with store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS media_assets (
                id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                data TEXT NOT NULL)""")

    def catalog(self, settings):
        client = Comfy(settings["comfy_url"], timeout=2)
        schema = client.schema()
        return {"ready": True,
                "checkpoints": choices(schema, "CheckpointLoaderSimple", "ckpt_name"),
                "video_models": choices(schema, "UNETLoader", "unet_name"),
                "text_encoders": choices(schema, "CLIPLoader", "clip_name"),
                "vaes": choices(schema, "VAELoader", "vae_name")}

    def asset(self, asset_id):
        with self.store.connection() as db:
            row = db.execute("SELECT data FROM media_assets WHERE id=?", (asset_id,)).fetchone()
        if not row:
            raise FeatureError("Generated file not found.", 404)
        asset = json.loads(row["data"])
        return asset, self.directory / asset["filename"]

    def remove_chat_files(self, chat_id):
        with self.store.connection() as db:
            rows = db.execute("SELECT data FROM media_assets WHERE chat_id=?", (chat_id,)).fetchall()
            retained = {json.loads(row["data"])["filename"] for row in db.execute(
                "SELECT data FROM media_assets WHERE chat_id!=?", (chat_id,))}
        for row in rows:
            filename = json.loads(row["data"])["filename"]
            if filename not in retained:
                (self.directory / filename).unlink(missing_ok=True)

    def prepare(self, kind, prompt, options, settings):
        client = Comfy(settings["comfy_url"], timeout=2)
        graph, seed = build_graph(kind, prompt, options, settings, client.schema())
        client.timeout = 20
        return client, graph, seed

    def generate(self, context, kind, prompt, options, settings, chat_id, prepared=None):
        context.update(stage="Checking local media models")
        client, graph, seed = prepared or self.prepare(kind, prompt, options, settings)
        tag = f"OfflineAI/{context.id}"
        for node in graph.values():
            if "filename_prefix" in node["inputs"]:
                node["inputs"]["filename_prefix"] = tag
        context.check()
        submitted = client.request("/prompt", {"prompt": graph, "client_id": context.id})
        prompt_id = submitted.get("prompt_id")
        if submitted.get("node_errors") or not isinstance(prompt_id, str):
            raise FeatureError(f"ComfyUI rejected the workflow: {str(submitted)[:2000]}")
        context.trace(f"Generating {kind}", f"Seed {seed}")
        context.update(engine_prompt_id=prompt_id)
        deadline = time.monotonic() + 1800
        try:
            while True:
                context.check()
                if time.monotonic() > deadline:
                    raise FeatureError("Media generation exceeded 30 minutes. Check ComfyUI.")
                history = client.request("/history/" + prompt_id).get(prompt_id)
                if history:
                    status = history.get("status", {})
                    if status.get("status_str") == "error":
                        raise FeatureError(f"Media engine failed: {str(status.get('messages', ''))[:2000]}")
                    if status.get("completed") is True or (not status and history.get("outputs")):
                        break
                context.cancelled.wait(1)
        except (Cancelled, FeatureError):
            try:
                client.request("/queue", {"delete": [prompt_id]})
                queue = client.request("/queue")
                if any(len(item) > 1 and item[1] == prompt_id for item in queue.get("queue_running", [])):
                    client.request("/interrupt", {"prompt_id": prompt_id})
            except (FeatureError, OSError):
                if hasattr(context, "warning"):
                    context.warning("The engine could not confirm cancellation. Check ComfyUI before starting another task.")
            raise
        assets = []
        self.directory.mkdir(parents=True, exist_ok=True)
        for output in history.get("outputs", {}).values():
            for group in ("images", "gifs", "videos"):
                for item in output.get(group, []):
                    context.check()
                    name = item.get("filename", "")
                    suffix = Path(name).suffix.lower()
                    if (suffix not in MIME or Path(name).name != name or "\\" in name
                            or item.get("type", "output") != "output"):
                        continue
                    subfolder = item.get("subfolder", "")
                    if not isinstance(subfolder, str) or ".." in Path(subfolder).parts:
                        continue
                    if len(assets) >= 8:
                        raise FeatureError("The workflow returned too many files.")
                    query = urlencode({"filename": name, "subfolder": subfolder, "type": "output"})
                    data = client.request("/view?" + query, binary=True, limit=256 * 1024 ** 2)
                    asset_id = uuid.uuid4().hex
                    filename = asset_id + suffix
                    (self.directory / filename).write_bytes(data)
                    asset = {"id": asset_id, "filename": filename, "name": name, "mime": MIME[suffix],
                             "size": len(data), "url": "/assets/" + asset_id}
                    with self.store.connection() as db:
                        db.execute("INSERT INTO media_assets VALUES (?, ?, ?)", (asset_id, chat_id, json.dumps(asset)))
                    assets.append(asset)
                    context.update(assets=assets)
        if not assets or (kind == "video" and not any(item["mime"].startswith("video/") for item in assets)):
            raise FeatureError("The engine finished without the requested media output. Check its save node.")
        return {"assets": assets, "content": "", "seed": seed}
