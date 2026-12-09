#!/usr/bin/env python3
"""Download the pinned model and projector. This is the only network setup step."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys

REPOSITORY = "mradermacher/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-GGUF"
REVISION = "a713868aa6cd2df2225dee8f77d1b8b07414d742"
PREFIX = "DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic"
ASSETS = [
    (f"{PREFIX}.Q4_K_M.gguf", 5780092768,
     "b4363b5710a29a03cab49bc10df92ca688f891eba1a63cae912e4d96f3fd7a65"),
    (f"{PREFIX}.mmproj-Q8_0.gguf", 624230112,
     "21b2f36f6a4fd8302b68ebd4fc81cd62e12acaa0d6034a24e2dd6817cd5ce643"),
]


def verify(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest() == digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path(__file__).parent / "models")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    for name, size, digest in ASSETS:
        destination = args.directory / name
        print(f"\nChecking {name}", flush=True)
        if verify(destination, size, digest):
            print("Already downloaded and SHA-256 verified.", flush=True)
            continue
        if destination.exists():
            raise SystemExit(f"Existing file failed verification: {destination}. Move it before retrying.")
        partial = destination.with_suffix(".gguf.partial")
        if not verify(partial, size, digest):
            url = f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{name}"
            result = subprocess.run([
                "curl", "--fail", "--location", "--retry", "3", "--connect-timeout", "30",
                "--continue-at", "-", "--output", str(partial), url,
            ])
            if result.returncode:
                raise SystemExit("Download interrupted. Run this command again to resume.")
        print("Verifying SHA-256...", flush=True)
        if not verify(partial, size, digest):
            raise SystemExit(f"Checksum mismatch: {partial}. Move the partial file before retrying.")
        os.replace(partial, destination)
        print(f"Verified: {destination}", flush=True)
    print("\nReady. Start with: python3 app.py --open --load-model", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nInterrupted. Run again to resume the download.")
