#!/usr/bin/env python3
"""Cross-build a Windows x64 portable app with official embedded runtimes."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from download_model import ASSETS, verify

APP_FILES = ["app.py", "app_paths.py", "download_model.py", "platform_support.py",
             "local_jobs.py", "local_agent.py", "local_media.py", "local_engines.py", "model_library.py",
             "local_projects.py", "local_documents.py", "local_formats.py",
             "local_toolkit.py", "local_context.py", "local_changes.py"]
WEB_FILES = ["index.html", "style.css", "app.js", "features.js", "projects.js"]
SYSTEM_DLLS = {
    "advapi32.dll", "bcrypt.dll", "comdlg32.dll", "crypt32.dll", "dwmapi.dll", "gdi32.dll",
    "imm32.dll", "iphlpapi.dll", "kernel32.dll", "msvcrt.dll", "ncrypt.dll", "netapi32.dll",
    "ntdll.dll", "ole32.dll", "oleaut32.dll", "powrprof.dll", "propsys.dll", "psapi.dll",
    "rpcrt4.dll", "secur32.dll", "setupapi.dll", "shell32.dll", "shlwapi.dll", "user32.dll",
    "userenv.dll", "version.dll", "winhttp.dll", "winmm.dll", "wintrust.dll", "ws2_32.dll",
    "wtsapi32.dll", "normaliz.dll", "cabinet.dll", "dbghelp.dll", "winspool.drv", "ucrtbase.dll",
}
CPP_DLLS = {"msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll",
            "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll", "vcomp140.dll"}


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def run(arguments, **kwargs):
    return subprocess.run([str(item) for item in arguments], check=True, **kwargs)


def fetch_input(entry, cache):
    path = cache / entry["filename"]
    if not path.exists():
        partial = path.with_name(path.name + ".download")
        if entry.get("github_asset"):
            with partial.open("wb") as target:
                run(["gh", "api", "-H", "Authorization: anonymous", "-H", "Accept: application/octet-stream",
                     entry["github_asset"]], stdout=target, env={**os.environ, "GH_TOKEN": "public-only"})
        else:
            with urllib.request.urlopen(entry["url"], timeout=60) as source, partial.open("wb") as target:
                shutil.copyfileobj(source, target)
        if digest(partial) != entry["sha256"]:
            raise RuntimeError(f"Input checksum mismatch: {entry['filename']}. Do not use this download.")
        partial.rename(path)
    if digest(path) != entry["sha256"]:
        raise RuntimeError(f"Cached input checksum mismatch: {path}")
    return path


def extract(archive_path, destination):
    with zipfile.ZipFile(archive_path) as archive:
        for item in archive.infolist():
            path = PurePosixPath(item.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in item.filename or ":" in item.filename
                    or (item.external_attr >> 16) & 0o170000 == 0o120000):
                raise RuntimeError(f"Unsafe input archive entry: {item.filename}")
        archive.extractall(destination)


def pe_machine(path):
    with path.open("rb") as image:
        if image.read(2) != b"MZ":
            raise RuntimeError(f"Not a Windows executable image: {path}")
        image.seek(0x3C)
        offset = struct.unpack("<I", image.read(4))[0]
        image.seek(offset)
        if image.read(4) != b"PE\0\0":
            raise RuntimeError(f"Invalid PE signature: {path}")
        return struct.unpack("<H", image.read(2))[0]


def audit_windows(bundle, objdump):
    images, prerequisites = [], set()
    for path in bundle.rglob("*"):
        if path.suffix.lower() not in (".exe", ".dll", ".pyd") or "prerequisites" in path.parts:
            continue
        if pe_machine(path) != 0x8664:
            raise RuntimeError(f"Non-x64 runtime image: {path}")
        text = run([objdump, "-p", path], stdout=subprocess.PIPE, text=True).stdout
        available = {item.name.lower() for item in path.parent.iterdir()}
        if path.parent.name == "python":
            available |= {item.name.lower() for item in (bundle / "python").iterdir()}
        for name in re.findall(r"DLL Name:\s*(\S+)", text):
            lower = name.lower()
            if lower in available or lower in SYSTEM_DLLS or lower.startswith(("api-ms-win-", "ext-ms-win-")):
                continue
            if lower in CPP_DLLS:
                prerequisites.add("Microsoft Visual C++ Runtime")
            elif lower == "vulkan-1.dll" and path.name.lower() == "ggml-vulkan.dll":
                prerequisites.add("Vulkan driver for optional GPU acceleration")
            else:
                raise RuntimeError(f"Unresolved Windows dependency {name} in {path.relative_to(bundle)}")
        images.append(str(path.relative_to(bundle)))
    return images, sorted(prerequisites)


def copy_runtime(archive_path, destination, executable, objdump):
    with tempfile.TemporaryDirectory(prefix="offline-ai-win-runtime-") as directory:
        work = Path(directory)
        extract(archive_path, work)
        binaries = list(work.rglob(executable))
        if len(binaries) != 1:
            raise RuntimeError(f"Expected one {executable} in {archive_path.name}")
        source = binaries[0].parent
        destination.mkdir(parents=True)
        available = {path.name.lower(): path for path in source.iterdir() if path.is_file()}
        queue = [binaries[0], *source.glob("ggml-cpu-*.dll"), *source.glob("ggml-vulkan.dll")]
        visited = set()
        while queue:
            path = queue.pop()
            if path in visited:
                continue
            visited.add(path)
            shutil.copy2(path, destination / path.name)
            text = run([objdump, "-p", path], stdout=subprocess.PIPE, text=True).stdout
            queue.extend(available[name.lower()] for name in re.findall(r"DLL Name:\s*(\S+)", text)
                         if name.lower() in available)
        for path in work.rglob("*"):
            if path.is_file() and path.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                shutil.copy2(path, destination / path.name)


def build(args):
    compiler = shutil.which(args.compiler)
    objdump = shutil.which(args.objdump)
    windres = shutil.which(args.windres)
    if not all((compiler, objdump, windres)):
        raise RuntimeError("Install MinGW-w64 (on Mac: brew install mingw-w64) or supply compiler tool paths.")
    destination = args.output_dir.resolve()
    bundle = destination / "Offline AI"
    archive_target = destination / f"Offline-AI-{args.version}-windows-x64.zip"
    if (bundle.exists() or archive_target.exists() or
            (destination / "windows-build-manifest.json").exists() or
            (destination / "windows-SHA256SUMS.txt").exists()):
        raise RuntimeError("Windows output already exists. Move the previous build or select a new output directory.")
    args.cache.mkdir(parents=True, exist_ok=True)
    inputs = json.loads((ROOT / "native" / "windows-inputs.json").read_text())
    archives = {name: fetch_input(entry, args.cache) for name, entry in inputs.items()}
    for filename, size, checksum in ASSETS:
        if not verify(ROOT / "models" / filename, size, checksum):
            raise RuntimeError("Missing or invalid bundled model: " + filename)
    source_names = APP_FILES + ["web/" + name for name in WEB_FILES] + [
        "native/OfflineAIWindows.cpp", "native/OfflineAI.ico", "native/package_windows.py",
        "native/windows-inputs.json", "native/Windows-README.md", "native/verify_windows.py"]
    source_hashes = {name: digest(ROOT / name) for name in source_names}
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="offline-ai-windows-package-") as directory:
        work = Path(directory)
        staged = work / "Offline AI"
        staged.mkdir()
        sdk = work / "sdk"
        extract(archives["webview2"], sdk)
        resource = work / "icon.rc"
        resource.write_text('1 ICON "' + str(ROOT / "native" / "OfflineAI.ico").replace("\\", "/") + '"\n')
        run([windres, resource, work / "icon.o"])
        run([compiler, "-std=c++17", "-O2", "-municode", "-mwindows", "-static", "-Wno-attributes",
             "-I" + str(sdk / "build" / "native" / "include"), ROOT / "native" / "OfflineAIWindows.cpp",
             work / "icon.o", "-o", staged / "Offline AI.exe", "-lole32", "-loleaut32", "-luuid",
             "-lshell32", "-lshlwapi", "-lwinhttp", "-luser32", "-lgdi32"])
        shutil.copy2(sdk / "build" / "native" / "x64" / "WebView2Loader.dll", staged / "WebView2Loader.dll")
        extract(archives["python"], staged / "python")
        pth = next((staged / "python").glob("python*._pth"))
        stdlib = next((staged / "python").glob("python*.zip")).name
        pth.write_text(stdlib + "\n.\n../app\n", encoding="utf-8")
        app_dir = staged / "app"
        app_dir.mkdir()
        for name in APP_FILES:
            shutil.copy2(ROOT / name, app_dir / name)
        extract(archives["pdfium"], app_dir)
        extract(archives["xlrd"], app_dir)
        shutil.copy2(ROOT / "native" / "verify_windows.py", app_dir / "verify_windows.py")
        (app_dir / "web").mkdir()
        for name in WEB_FILES:
            shutil.copy2(ROOT / "web" / name, app_dir / "web" / name)
        copy_runtime(archives["llama"], staged / "runtime", "llama-server.exe", objdump)
        copy_runtime(archives["whisper"], staged / "runtime" / "whisper", "whisper-cli.exe", objdump)
        (staged / "models").mkdir()
        for filename, _, _ in ASSETS:
            if sys.platform == "darwin":
                run(["/bin/cp", "-c", ROOT / "models" / filename, staged / "models" / filename])
            else:
                shutil.copy2(ROOT / "models" / filename, staged / "models" / filename)
        (staged / "prerequisites").mkdir()
        for key in ("cpp_runtime", "webview_runtime"):
            shutil.copy2(archives[key], staged / "prerequisites" / archives[key].name)
        shutil.copytree(ROOT / "native" / "licenses", staged / "licenses")
        pdf_licenses = next(app_dir.glob("pypdfium2-*.dist-info")) / "licenses"
        shutil.copytree(pdf_licenses, staged / "licenses" / "PDFium")
        xls_license = next(app_dir.glob("xlrd-*.dist-info/LICENSE"))
        shutil.copy2(xls_license, staged / "licenses" / "xlrd-LICENSE")
        shutil.copy2(sdk / "LICENSE.txt", staged / "licenses" / "Microsoft-WebView2-SDK.txt")
        shutil.copy2(staged / "python" / "LICENSE.txt", staged / "licenses" / "Python.txt")
        for filename in ("llama-LICENSE.txt", "whisper-LICENSE.txt", "MinGW-COPYING.txt",
                         "GCC-RUNTIME-EXCEPTION.txt", "GPL-3.0.txt"):
            source = args.cache / filename
            if not source.is_file():
                raise RuntimeError(f"Missing redistribution notice in build cache: {filename}")
            shutil.copy2(source, staged / "licenses" / filename)
        shutil.copy2(ROOT / "native" / "Windows-README.md", staged / "Read Me.md")
        (staged / "Verify Windows.cmd").write_text(
            '@echo off\r\n"%~dp0python\\python.exe" -I -X utf8 -B "%~dp0app\\verify_windows.py" "%~dp0"\r\npause\r\n')
        images, requirements = audit_windows(staged, objdump)
        changed = [name for name, checksum in source_hashes.items() if digest(ROOT / name) != checksum]
        if changed:
            raise RuntimeError("Source changed during build: " + ", ".join(changed))
        manifest = {
            "app": "Offline AI", "version": args.version, "platform": "windows", "architecture": "x64",
            "signed": False, "cross_built": sys.platform != "win32", "runtime_verified": False,
            "python": "3.14.11", "llama_build": "b12977", "models_included": True,
            "requirements": requirements + ["Microsoft Edge WebView2 Runtime", "Windows 10/11 x64"],
            "inputs": inputs, "source_sha256": source_hashes, "pe_images_audited": len(images),
            "models": [{"filename": name, "size": size, "sha256": checksum} for name, size, checksum in ASSETS],
            "files": {str(path.relative_to(staged)).replace("\\", "/"): digest(path)
                      for path in staged.rglob("*") if path.is_file()},
        }
        (staged / "build-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        with zipfile.ZipFile(work / archive_target.name, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as output:
            for path in staged.rglob("*"):
                if path.is_file():
                    output.write(path, str(path.relative_to(work)))
        with zipfile.ZipFile(work / archive_target.name) as archive:
            if archive.testzip() is not None:
                raise RuntimeError("Distribution ZIP integrity check failed.")
        shutil.move(str(staged), bundle)
        shutil.move(str(work / archive_target.name), archive_target)
        shutil.copy2(bundle / "build-manifest.json", destination / "windows-build-manifest.json")
    (destination / "windows-SHA256SUMS.txt").write_text(digest(archive_target) + "  " + archive_target.name + "\n")
    print(f"Windows portable package built:\n{archive_target}\n{bundle / 'Offline AI.exe'}", flush=True)
    print("Static PE/dependency checks passed. Native Windows execution has NOT been performed.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--cache", type=Path, default=Path.home() / "Library" / "Caches" / "Offline AI Windows Build")
    parser.add_argument("--compiler", default="x86_64-w64-mingw32-g++")
    parser.add_argument("--objdump", default="x86_64-w64-mingw32-objdump")
    parser.add_argument("--windres", default="x86_64-w64-mingw32-windres")
    parser.add_argument("--version", default="1.8.2")
    args = parser.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        parser.error("Use a numeric three-part version.")
    if args.output_dir is None:
        args.output_dir = ROOT / "dist"
    try:
        build(args)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit("Windows packaging failed: " + str(error))


if __name__ == "__main__":
    main()
