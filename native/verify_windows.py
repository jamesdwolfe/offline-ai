#!/usr/bin/env python3
"""Validate a Windows portable bundle; runtime checks run only on Windows."""
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def request(port, path, body=None, token=""):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        connection.request("POST" if body is not None else "GET", path,
                           json.dumps(body) if body is not None else None,
                           {"Content-Type": "application/json", "X-Local-Token": token})
        response = connection.getresponse()
        raw = response.read()
        require(response.status in (200, 201, 202), raw.decode(errors="replace"))
        if response.headers.get("Content-Type", "").startswith("text/event-stream"):
            packets = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith(b"data: ")]
            message = next(item["message"] for item in packets if item["type"] == "done")
            require(message["state"] == "complete", str(message))
            return message
        return json.loads(raw)
    finally:
        connection.close()


def window_for_pid(pid):
    found = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user = ctypes.windll.user32
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]

    @callback_type
    def visit(window, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(window):
            found.append(window)
        return True
    user.EnumWindows(visit, 0)
    return found[0] if found else None


def verify(bundle, report, static_only):
    manifest = json.loads((bundle / "build-manifest.json").read_text(encoding="utf-8"))
    report["build_manifest_sha256"] = digest(bundle / "build-manifest.json")
    require(manifest["platform"] == "windows" and manifest["architecture"] == "x64", "Wrong platform manifest.")
    for filename, checksum in manifest["files"].items():
        path = bundle / filename
        require(path.is_file() and digest(path) == checksum, f"File integrity mismatch: {filename}")
    require(not list(bundle.rglob("chats.sqlite3*")), "A chat database was included in the release.")
    report["checks"]["all_bundled_file_hashes"] = "pass"
    report["checks"]["no_private_chat_database"] = "pass"
    with (bundle / "Offline AI.exe").open("rb") as image:
        require(image.read(2) == b"MZ", "Missing Windows executable header.")
        image.seek(0x3C)
        image.seek(struct.unpack("<I", image.read(4))[0])
        require(image.read(4) == b"PE\0\0" and struct.unpack("<H", image.read(2))[0] == 0x8664,
                "Launcher is not a Windows x64 executable.")
    report["checks"]["native_x64_executable"] = "pass"
    if static_only or sys.platform != "win32":
        report.update(status="static-pass-runtime-unverified",
                      runtime_reason="No native Windows execution was performed.")
        return

    work = tempfile.TemporaryDirectory(prefix="offline-ai-windows-check-")
    data = Path(work.name) / "private-data"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    environment = {**os.environ, "OFFLINE_AI_DATA_DIR": str(data), "OFFLINE_AI_PORT": str(port)}
    process = subprocess.Popen([str(bundle / "Offline AI.exe")], cwd=work.name, env=environment)
    try:
        deadline = time.monotonic() + 240
        while True:
            require(process.poll() is None, "The app exited. Install the bundled Microsoft prerequisites first.")
            try:
                bootstrap = request(port, "/api/bootstrap")
                status = request(port, "/api/status", token=bootstrap["token"])
                if status["state"] == "ready":
                    break
                require(status["state"] != "error", "The bundled model could not load. See the isolated runtime.log.")
            except (OSError, http.client.HTTPException):
                pass
            require(time.monotonic() < deadline, "Windows app/model startup timed out.")
            threading.Event().wait(0.25)
        require(bootstrap["packaged"], "The app did not use its bundled runtime.")
        require(bundle in Path(bootstrap["settings"]["model_path"]).parents, "Model path escaped the package.")
        window = window_for_pid(process.pid)
        require(window, "The native Windows window was not visible.")
        report["checks"]["native_window_and_bundled_model"] = "pass"
        token = bootstrap["token"]
        request(port, "/api/settings", {"temperature": 0, "max_tokens": 128, "thinking": False}, token)
        chat = request(port, "/api/chats", {}, token)["id"]
        reply = request(port, f"/api/chats/{chat}/stream", {"content": "Reply with only WINDOWS-OK."}, token)
        require("WINDOWS-OK" in reply["content"], "Unexpected Windows inference response.")
        report["checks"]["real_windows_inference"] = "pass"
        ctypes.windll.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        ctypes.windll.user32.PostMessageW(window, 0x0010, 0, 0)
        process.wait(timeout=35)
        with socket.socket() as sock:
            require(sock.connect_ex(("127.0.0.1", port)) != 0, "The backend remained running after window close.")
        report["checks"]["native_shutdown"] = "pass"
        report["status"] = "pass"
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        try:
            work.cleanup()
        except PermissionError:
            report["cleanup_note"] = "Windows retained temporary WebView2 handles: " + work.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--static-only", action="store_true")
    args = parser.parse_args()
    target = args.report or Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Offline AI" / "windows-verification.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    report = {"status": "fail", "checks": {}, "platform": sys.platform}
    try:
        verify(args.bundle.resolve(), report, args.static_only)
    except Exception as error:
        report["error"] = str(error)
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    if report["status"] == "fail":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
