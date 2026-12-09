#!/usr/bin/env python3
"""Exercise real optional engines in a separate, reusable validation data folder."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app
from local_media import Comfy


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def wait_job(application, job, timeout=3600):
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        job = application.jobs.get(job["id"])
        percent = round((job.get("progress") or 0) * 100)
        progress = (job["state"], job["stage"], percent)
        if progress != last:
            print(f"{job['kind']}: {job['stage']} ({percent}%)", flush=True)
            last = progress
        if job["state"] in ("complete", "error", "cancelled", "interrupted"):
            require(job["state"] == "complete", job.get("error") or job["state"])
            return job
        threading.Event().wait(0.5)
    application.jobs.cancel(job["id"])
    raise RuntimeError("Optional engine job exceeded its test deadline.")


def check_cancellation(application, client):
    chat = application.store.create_chat()
    job = application.start_job(chat["id"], {
        "kind": "image", "content": "A blue ceramic cup on a wooden table.",
        "width": 768, "height": 768, "steps": 40, "seed": 237,
    })
    deadline = time.monotonic() + 180
    while True:
        job = application.jobs.get(job["id"])
        require(job["state"] not in ("complete", "error", "cancelled", "interrupted"),
                "The cancellation fixture ended before the engine was observed running.")
        prompt_id = job.get("engine_prompt_id")
        queue = client.request("/queue")
        if prompt_id and any(item[1] == prompt_id for item in queue.get("queue_running", [])):
            break
        require(time.monotonic() < deadline, "Media job did not enter the running queue.")
        threading.Event().wait(0.1)
    application.jobs.cancel(job["id"])
    deadline = time.monotonic() + 60
    while True:
        job = application.jobs.get(job["id"])
        queue = client.request("/queue")
        present = any(item[1] == prompt_id for item in
                      queue.get("queue_running", []) + queue.get("queue_pending", []))
        if job["state"] == "cancelled" and not present and not application.generation_lock.locked():
            break
        require(time.monotonic() < deadline, "Cancelled media job or generation lock remained active.")
        threading.Event().wait(0.2)
    require(not job.get("assets") and not job.get("warning"), "Media cancellation left output or uncertain cleanup.")
    return {"status": "pass", "job": job["id"], "engine_prompt_id": prompt_id,
            "engine_queue_cleared": True, "generation_lock_released": True}


def run(args, report):
    require(args.data_dir.resolve() != app.data_directory().resolve(), "Use isolated test storage, not the normal app data folder.")
    application = app.Application(args.data_dir.resolve())
    try:
        if args.prepare:
            for kind in ("comfy", "voice", "image", "video"):
                job = wait_job(application, application.engines.install(kind), timeout=5400)
                report["checks"]["setup_" + kind] = {"status": "pass", "job": job["id"]}
                args.report.write_text(json.dumps(report, indent=2) + "\n")
        if args.prepare_only:
            report["status"] = "prepared"
            return
        settings = application.store.settings()
        client = Comfy(settings["comfy_url"])
        application.engines.start(settings)
        deadline = time.monotonic() + 180
        while True:
            try:
                client.schema()
                break
            except Exception:
                process = application.engines.process
                require(process and process.poll() is None, "ComfyUI exited: " +
                        (application.store.directory / "media-engine.log").read_text(errors="replace")[-12000:])
                require(time.monotonic() < deadline, "ComfyUI startup timed out.")
                threading.Event().wait(1)
        report["checks"]["comfy_startup"] = {"status": "pass"}
        if args.recovery:
            report["checks"]["cancel_running_image"] = check_cancellation(application, client)
            args.report.write_text(json.dumps(report, indent=2) + "\n")

        for kind, prompt, extra in [
            ("image", "A red ceramic cup on a white tabletop, studio photograph.", {}),
            ("video", "Gentle clouds drifting across a blue sky, fixed camera.", {"frames": 33 if args.standard else 9, "fps": 16}),
        ]:
            width = 512 if args.standard else 256
            height = (320 if kind == "video" else 512) if args.standard else 256
            steps = 20 if args.standard else 4
            chat = application.store.create_chat()
            started = time.monotonic()
            job = application.start_job(chat["id"], {"kind": kind, "content": prompt, "width": width,
                                                     "height": height, "steps": steps, "seed": 42, **extra})
            result = wait_job(application, job, timeout=1800)
            require(result.get("assets"), f"{kind} returned no output.")
            asset, path = application.media.asset(result["assets"][0]["id"])
            evidence = {"status": "pass", "path": str(path), "size": path.stat().st_size,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "seconds": round(time.monotonic() - started, 2),
                        "settings": {"width": width, "height": height, "steps": steps, "seed": 42, **extra}}
            if kind == "image":
                raw = path.read_bytes()
                require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "Image output is not a PNG.")
                require(struct.unpack(">II", raw[16:24]) == (width, height), "Wrong generated image dimensions.")
            else:
                probe = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)], text=True)
                streams = json.loads(probe)["streams"]
                require(any(item["codec_type"] == "video" and int(item.get("nb_frames", 0)) >= extra["frames"] for item in streams),
                        "Video output has no valid video frames.")
                evidence["streams"] = streams
            report["checks"][kind + "_inference"] = evidence
            args.report.write_text(json.dumps(report, indent=2) + "\n")

        audio = args.data_dir / "speech-fixture.aiff"
        wav = args.data_dir / "speech-fixture.wav"
        subprocess.run(["say", "-v", "Samantha", "-o", str(audio), "The local speech test is ready."], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(audio), "-ar", "16000", "-ac", "1",
                        "-c:a", "pcm_s16le", str(wav)], check=True)
        data = base64.b64encode(wav.read_bytes()).decode()
        job = application.jobs.submit("voice", "Speech fixture",
            lambda context: application.engines.transcribe(context, data, application.store.settings()))
        result = wait_job(application, job, timeout=240)
        text = result["content"].lower()
        require(all(word in text for word in ("local", "speech", "ready")), "Unexpected transcript: " + result["content"])
        report["checks"]["whisper_recorded_audio"] = {"status": "pass", "transcript": result["content"]}
        report["not_exercised"] = ["Physical microphone capture and user permission dialogs",
                                  "Windows runtime execution", "Long/high-resolution media quality and performance"]
        report["status"] = "pass"
    finally:
        application.jobs.close()
        application.engines.stop()
        application.runtime.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--standard", action="store_true", help="Exercise normal 20-step image and video defaults")
    parser.add_argument("--recovery", action="store_true", help="Cancel a real engine job before testing subsequent generation")
    args = parser.parse_args()
    report = {"status": "running", "checks": {}, "data_directory": str(args.data_dir.resolve())}
    try:
        run(args, report)
    except Exception as error:
        report.update(status="fail", error=str(error))
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2), flush=True)
    if report["status"] not in ("pass", "prepared"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
