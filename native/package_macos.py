#!/usr/bin/env python3
"""Build a relocatable Apple Silicon .app and optional drag-to-Applications DMG."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import plistlib
import signal
import shutil
import subprocess
import sys
import sysconfig
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from download_model import ASSETS, REPOSITORY, REVISION, verify
from native.macos_bundle import audit_bundle, copy_runtime, run, verify_runtime_plugins


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def copy_licenses(sources, destination):
    shutil.copytree(ROOT / "native" / "licenses", destination)
    roots = set()
    for source in sources:
        for parent in source.parents:
            if (parent / "INSTALL_RECEIPT.json").is_file():
                roots.add(parent)
                break
    for root in sorted(roots):
        directory = destination / f"{root.parent.name}-{root.name}"
        directory.mkdir()
        notices = [path for path in root.iterdir()
                   if path.is_file() and path.name.upper().startswith(("LICENSE", "COPYING", "NOTICE", "AUTHORS"))]
        if not notices:
            raise RuntimeError(f"Missing redistribution notices for {root}")
        for path in notices:
            shutil.copy2(path, directory / path.name)

    python_license = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    if not python_license.is_file():
        raise RuntimeError(f"Python license not found: {python_license}")
    shutil.copy2(python_license, destination / "Python-LICENSE.txt")
    package = importlib.metadata.distribution("pyinstaller")
    notices = [entry for entry in package.files or []
               if entry.name.upper().startswith(("COPYING", "LICENSE"))]
    if not notices:
        raise RuntimeError("PyInstaller's redistribution license was not found.")
    for index, entry in enumerate(notices):
        shutil.copy2(package.locate_file(entry), destination / f"PyInstaller-{index}-{entry.name}")
    pdf = importlib.metadata.distribution("pypdfium2")
    for entry in pdf.files or []:
        if ".dist-info/licenses/" in str(entry):
            target = destination / "PDFium" / str(entry).split(".dist-info/licenses/", 1)[1]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pdf.locate_file(entry), target)
    xls = importlib.metadata.distribution("xlrd")
    notices = [entry for entry in xls.files or [] if entry.name.upper().startswith(("LICENSE", "COPYING"))]
    if not notices:
        raise RuntimeError("xlrd's redistribution license was not found.")
    for entry in notices:
        shutil.copy2(xls.locate_file(entry), destination / f"xlrd-{entry.name}")


def freeze_backend(work, helpers, identity):
    print("Freezing Python and the local web server...", flush=True)
    arguments = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", work / "frozen", "--workpath", work / "pyinstaller",
        ROOT / "native" / "backend.spec",
    ]
    environment = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "pyinstaller-cache"),
                   "OFFLINE_AI_SIGN_IDENTITY": identity}
    run(arguments, cwd=ROOT, env=environment)
    shutil.move(str(work / "frozen" / "OfflineAIServer.app"), helpers / "OfflineAIServer.app")


def create_icon(work, resources):
    tool = work / "create-icon"
    run(["swiftc", "-module-cache-path", work / "swift-cache",
         ROOT / "native" / "CreateIcon.swift", "-o", tool])
    iconset = work / "OfflineAI.iconset"
    run([tool, iconset])
    run(["iconutil", "-c", "icns", iconset, "-o", resources / "OfflineAI.icns"])


def create_disk_image(source, destination):
    # Copy explicitly: create -srcfolder can hit copy-helper locks, while
    # makehybrid synthesizes FinderInfo attributes that invalidate code signatures.
    uncompressed = destination.with_name(destination.stem + "-uncompressed.dmg")
    payload = sum(path.stat().st_size for path in source.rglob("*")
                  if path.is_file() and not path.is_symlink())
    capacity = (payload * 11 // 10) + 128 * 1024 * 1024
    run(["hdiutil", "create", "-sectors", str((capacity + 511) // 512), "-fs", "HFS+",
         "-volname", "Offline AI", "-nospotlight", uncompressed])
    # Keep mountpoints outside staging so a failed detach cannot trigger recursive
    # cleanup of a still-mounted filesystem.
    mountpoint = Path(tempfile.mkdtemp(prefix="offline-ai-dmg-volume-"))
    attached = False
    try:
        run(["hdiutil", "attach", uncompressed, "-readwrite", "-nobrowse",
             "-mountpoint", mountpoint])
        attached = True
        run(["ditto", "--norsrc", "--noextattr", "--noqtn", source, mountpoint])
        run(["codesign", "--verify", "--deep", "--strict", mountpoint / "Offline AI.app"])
    finally:
        if attached:
            run(["hdiutil", "detach", mountpoint])
        mountpoint.rmdir()
    run(["hdiutil", "convert", uncompressed, "-format", "UDZO",
         "-imagekey", "zlib-level=1", "-o", destination])
    uncompressed.unlink()


def sign_bundle(bundle, images, identity):
    arguments = ["codesign", "--force", "--sign", identity]
    if identity != "-":
        arguments += ["--options", "runtime", "--timestamp"]
    for image in sorted(images, key=lambda path: len(path.parts), reverse=True):
        # Main executables are sealed when their enclosing app is signed below.
        if image.parent.name == "MacOS" and image.parent.parent.name == "Contents":
            continue
        run([*arguments, image], stdout=subprocess.DEVNULL)
    nested = sorted([*bundle.rglob("*.framework"), *bundle.rglob("*.app")],
                    key=lambda path: len(path.parts), reverse=True)
    for component in nested:
        run([*arguments, component], stdout=subprocess.DEVNULL)
    run([*arguments, "--entitlements", ROOT / "native" / "entitlements.plist", bundle])
    run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", bundle])


def build(args):
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise RuntimeError("Build this Apple Silicon package on an arm64 Mac.")
    try:
        installer_version = importlib.metadata.version("pyinstaller")
    except importlib.metadata.PackageNotFoundError:
        raise RuntimeError("Build tools are missing. Run: bash build_macos.sh --install-build-deps")
    for tool in ("swiftc", "otool", "lipo", "install_name_tool", "codesign", "iconutil", "hdiutil", "ditto"):
        if not shutil.which(tool):
            raise RuntimeError(f"Required macOS build tool is missing: {tool}")
    runtime = args.runtime or shutil.which("llama-server")
    if not runtime:
        raise RuntimeError("Install llama.cpp or pass --runtime /absolute/path/to/llama-server.")
    runtime = Path(runtime).expanduser().resolve()
    if not runtime.is_file():
        raise RuntimeError(f"Runtime not found: {runtime}")
    if not args.without_models:
        for filename, size, checksum in ASSETS:
            print(f"Verifying model: {filename}", flush=True)
            if not verify(args.models_dir / filename, size, checksum):
                raise RuntimeError(f"Missing or unverified model: {args.models_dir / filename}. "
                                   "Run python3 download_model.py first.")

    destination = args.output_dir.expanduser().resolve()
    target_app = destination / "Offline AI.app"
    if target_app.exists():
        raise RuntimeError(f"Output already exists: {target_app}. Use a new --output-dir or move the previous build.")
    if (destination / "macos-build-manifest.json").exists() or (destination / "macos-SHA256SUMS.txt").exists():
        raise RuntimeError("Mac release metadata already exists. Move the previous build before rebuilding.")
    destination.mkdir(parents=True, exist_ok=True)
    source_files = ["app.py", "app_paths.py", "download_model.py", "platform_support.py", "local_jobs.py", "model_library.py",
                    "local_agent.py", "local_media.py", "local_engines.py", "local_projects.py", "local_documents.py",
                    "local_formats.py",
                    "local_toolkit.py", "local_context.py", "local_changes.py",
                    "requirements.txt", "native/OfflineAI.swift",
                    "native/Info.plist", "native/CreateIcon.swift", "native/package_macos.py",
                    "native/macos_bundle.py", "native/Bundle-README.md", "build_macos.sh",
                    "native/build-requirements.txt", "native/backend.spec", "native/entitlements.plist",
                    "native/licenses/Feature-References.md",
                    "web/app.js", "web/features.js", "web/projects.js", "web/index.html", "web/style.css"]
    source_hashes = {name: digest(ROOT / name) for name in source_files}
    with tempfile.TemporaryDirectory(prefix="offline-ai-package-") as directory:
        work = Path(directory)
        image = work / "image"
        bundle = image / "Offline AI.app"
        contents = bundle / "Contents"
        helpers = contents / "Helpers"
        resources = contents / "Resources"
        (contents / "MacOS").mkdir(parents=True)
        helpers.mkdir()
        resources.mkdir()

        freeze_backend(work, helpers, args.sign_identity)
        print("Bundling inference libraries and GPU/CPU plugins...", flush=True)
        runtime_sources = copy_runtime(runtime, helpers / "llama")
        copy_licenses(runtime_sources, resources / "licenses")
        shutil.copy2(ROOT / "native" / "Bundle-README.md", resources / "README.md")
        shutil.copy2(ROOT / "native" / "Bundle-README.md", image / "Read Me.md")
        if not args.without_models:
            print("Copying the verified model and vision projector...", flush=True)
            (resources / "models").mkdir()
            for filename, _, _ in ASSETS:
                # APFS copy-on-write avoids allocating another full model during staging.
                run(["/bin/cp", "-c", args.models_dir / filename, resources / "models" / filename])

        _, minimum = audit_bundle(bundle)
        print(f"Compiling native app for arm64, macOS {minimum}+...", flush=True)
        run(["swiftc", "-O", "-module-cache-path", work / "swift-cache",
             "-target", f"arm64-apple-macos{minimum}", "-framework", "Cocoa", "-framework", "WebKit",
             ROOT / "native" / "OfflineAI.swift", "-o", contents / "MacOS" / "OfflineAI"])
        create_icon(work, resources)
        images, minimum = audit_bundle(bundle)
        with (ROOT / "native" / "Info.plist").open("rb") as source:
            metadata = plistlib.load(source)
        metadata["CFBundleShortVersionString"] = args.version
        metadata["CFBundleVersion"] = args.version
        metadata["LSMinimumSystemVersion"] = minimum
        with (contents / "Info.plist").open("wb") as target:
            plistlib.dump(metadata, target)

        changed = [name for name, checksum in source_hashes.items() if digest(ROOT / name) != checksum]
        if changed:
            raise RuntimeError("Source changed during packaging; rebuild after edits finish: " + ", ".join(changed))
        manifest = {
            "app": "Offline AI", "version": args.version, "architecture": "arm64",
            "minimum_macos": minimum, "python": platform.python_version(),
            "pyinstaller": installer_version, "signing": "ad-hoc" if args.sign_identity == "-" else "Developer ID",
            "notarized": False, "models_included": not args.without_models,
            "model_repository": REPOSITORY, "model_revision": REVISION,
            "models": [] if args.without_models else [
                {"filename": name, "size": size, "sha256": checksum} for name, size, checksum in ASSETS],
            "runtime_inputs": [{"filename": path.name, "sha256": digest(path)} for path in runtime_sources],
            "runtime_relocation": "Load commands use bundled libraries; ggml plugin directory literals use the helper working directory.",
            "source_sha256": source_hashes,
            "macho_images_audited": len(images),
        }
        (resources / "build-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        sign_bundle(bundle, images, args.sign_identity)

        # The frozen interpreter and the bundled plugins must run without Homebrew on PATH.
        clean_env = {**os.environ, "PATH": "/usr/bin:/bin"}
        clean_env.pop("GGML_BACKEND_PATH", None)
        print("Checking bundled executables...", flush=True)
        run([helpers / "OfflineAIServer.app" / "Contents" / "MacOS" / "offline-ai-server", "--help"], env=clean_env,
            cwd=work, stdout=subprocess.DEVNULL)
        run([helpers / "llama" / "llama-server", "--version"], env=clean_env, cwd=helpers / "llama",
            stdout=subprocess.DEVNULL)
        print(verify_runtime_plugins(helpers / "llama" / "llama-server"), flush=True)

        dmg_name = f"Offline-AI-{args.version}-arm64-macOS-{minimum}.dmg"
        target_dmg = destination / dmg_name
        try:
            if not args.no_dmg:
                if target_dmg.exists():
                    raise RuntimeError(f"Disk image already exists: {target_dmg}")
                (image / "Applications").symlink_to("/Applications", target_is_directory=True)
                print("Creating the drag-to-Applications disk image...", flush=True)
                create_disk_image(image, work / dmg_name)
                if args.sign_identity != "-":
                    run(["codesign", "--sign", args.sign_identity, "--timestamp", work / dmg_name])
                run(["hdiutil", "verify", work / dmg_name])
                shutil.move(str(work / dmg_name), target_dmg)
        finally:
            # Keep the validated app even if the optional installer step fails.
            shutil.move(str(bundle), target_app)
            shutil.copy2(target_app / "Contents" / "Resources" / "build-manifest.json",
                         destination / "macos-build-manifest.json")
            print(f"Signed app saved: {target_app}", flush=True)
    artifacts = [target_app]
    if not args.no_dmg:
        (destination / "macos-SHA256SUMS.txt").write_text(f"{digest(target_dmg)}  {target_dmg.name}\n")
        artifacts.append(target_dmg)
    print("\nPackage complete:", *(f"\n  {path}" for path in artifacts), flush=True)
    print(f"\nRequires Apple Silicon and macOS {minimum}+. "
          "Developer ID signing and notarization are separate distribution steps.", flush=True)


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(130))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--models-dir", type=Path, default=ROOT / "models")
    parser.add_argument("--runtime", help="llama-server to redistribute")
    parser.add_argument("--without-models", action="store_true", help="Build a smaller app with external model paths")
    parser.add_argument("--no-dmg", action="store_true", help="Only build the .app")
    parser.add_argument("--sign-identity", default=os.environ.get("MACOS_SIGN_IDENTITY", "-"))
    parser.add_argument("--version", default="1.8.2")
    args = parser.parse_args()
    if not all(part.isdigit() for part in args.version.split(".")) or len(args.version.split(".")) != 3:
        parser.error("--version must be a three-part numeric version, e.g. 1.0.0")
    if args.output_dir is None:
        args.output_dir = ROOT / "dist"
    args.models_dir = args.models_dir.expanduser().resolve()
    try:
        build(args)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Packaging failed: {error}")


if __name__ == "__main__":
    main()
