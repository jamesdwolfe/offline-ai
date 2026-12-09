"""Copy and audit a relocatable Mach-O dependency closure."""
from functools import lru_cache
import os
from pathlib import Path
import re
import shutil
import subprocess

SYSTEM_PREFIXES = ("/System/Library/", "/usr/lib/")
MACHO_MAGICS = {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe",
                b"\xfe\xed\xfa\xce", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",
                b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}


def run(arguments, **kwargs):
    return subprocess.run([str(item) for item in arguments], check=True, **kwargs)


def output(arguments):
    return run(arguments, stdout=subprocess.PIPE, text=True).stdout


def is_macho(path):
    if not path.is_file() or path.is_symlink():
        return False
    with path.open("rb") as source:
        return source.read(4) in MACHO_MAGICS


def parse_load_commands(text):
    result = {"rpaths": [], "id": None, "minimum": "10.13"}
    command = None
    for line in text.splitlines():
        value = line.strip()
        if value.startswith("cmd "):
            command = value[4:]
        elif command == "LC_RPATH" and value.startswith("path "):
            result["rpaths"].append(value[5:].split(" (offset ", 1)[0])
        elif command == "LC_ID_DYLIB" and value.startswith("name "):
            result["id"] = value[5:].split(" (offset ", 1)[0]
        elif (command == "LC_BUILD_VERSION" and value.startswith("minos ")) or (
                command == "LC_VERSION_MIN_MACOSX" and value.startswith("version ")):
            version = value.split()[1]
            if version_tuple(version) > version_tuple(result["minimum"]):
                result["minimum"] = version
    return result


def version_tuple(value):
    return tuple(int(part) for part in value.split(".")) + (0,) * (3 - len(value.split(".")))


@lru_cache(maxsize=None)
def inspect_image(path):
    result = parse_load_commands(output(["otool", "-l", path]))
    dependencies = []
    for line in output(["otool", "-L", path]).splitlines():
        match = re.match(r"\s+(.+?) \(compatibility version ", line)
        if match and match[1] != result["id"]:
            dependencies.append(match[1])
    result["dependencies"] = dependencies
    return result


def expand_path(value, loader, executable):
    return value.replace("@loader_path", str(loader.parent)).replace("@executable_path", str(executable.parent))


def resolve_dependency(dependency, image, executable):
    if dependency.startswith(SYSTEM_PREFIXES):
        return None
    if dependency.startswith("@rpath/"):
        candidates = []
        for origin in dict.fromkeys([image, executable]):
            for path in inspect_image(origin)["rpaths"]:
                candidates.append(Path(expand_path(path, origin, executable)) / dependency[7:])
    else:
        candidates = [Path(expand_path(dependency, image, executable))]
    for candidate in candidates:
        if candidate.is_absolute() and candidate.is_file():
            return candidate.resolve()
    raise RuntimeError(f"Cannot resolve {dependency!r} from {image}")


def localize_plugin_directories(data, directories):
    """Replace exact C-string search directories without changing Mach-O offsets."""
    for directory in sorted(directories, key=lambda path: len(str(path)), reverse=True):
        previous = str(directory).encode("utf-8") + b"\0"
        # The compiler can inline the string's original length. Repeated separators
        # preserve that length while still naming cwd; NUL padding breaks suffix joins.
        replacement = b"." + b"/" * (len(previous) - 2) + b"\0"
        data = data.replace(previous, replacement)
    return data


def copy_runtime(executable, destination):
    executable = executable.resolve()
    sources = {}
    edges = {}
    queue = [executable]
    backend_directories = set()
    while queue:
        source = queue.pop()
        if source in sources:
            continue
        name = "llama-server" if source == executable else source.name
        if name in sources.values():
            raise RuntimeError(f"Conflicting library filenames: {name}")
        sources[source] = name
        edges[source] = {}
        for dependency in inspect_image(source)["dependencies"]:
            resolved = resolve_dependency(dependency, source, executable)
            if resolved:
                edges[source][dependency] = resolved
                queue.append(resolved)
        if source.name.startswith("libggml"):
            for directory in (source.parent, source.parent.parent / "libexec"):
                if directory.is_dir() and directory not in backend_directories:
                    backend_directories.add(directory)
                    queue.extend(path.resolve() for pattern in ("libggml-*.so", "libggml-*.dylib")
                                 for path in directory.glob(pattern))

    destination.mkdir(parents=True)
    for source, name in sources.items():
        target = destination / name
        shutil.copy2(source, target)
        target.chmod(0o755)
        if source.name.startswith("libggml."):
            # Homebrew hard-codes libexec in the registry, outside Mach-O load commands.
            # Use "." with the subprocess cwd fixed to the bundled plugin directory.
            original = target.read_bytes()
            localized = localize_plugin_directories(original, backend_directories)
            if localized != original:
                target.write_bytes(localized)
                print(f"Relocated embedded ggml plugin search directory in {name}", flush=True)
        changes = []
        if inspect_image(source)["id"]:
            changes += ["-id", "@rpath/" + name]
        for previous, resolved in edges[source].items():
            changes += ["-change", previous, "@loader_path/" + sources[resolved]]
        for path in inspect_image(source)["rpaths"]:
            changes += ["-delete_rpath", path]
        if changes:
            run(["install_name_tool", *changes, target], stdout=subprocess.DEVNULL)
    for directory in backend_directories:
        for pattern in ("*.metal", "*.metallib"):
            for resource in directory.glob(pattern):
                shutil.copy2(resource, destination / resource.name)
    return list(sources)


def verify_runtime_plugins(executable):
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith(("DYLD_", "LLAMA_", "GGML_"))}
    environment.update(PATH="/usr/bin:/bin", DYLD_PRINT_LIBRARIES="1")
    result = run([executable, "--list-devices"], cwd=executable.parent, env=environment,
                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    loaded = [line for line in result.stderr.splitlines() if re.match(r"dyld\[\d+\]:", line)]
    if not loaded:
        raise RuntimeError("Runtime plugin tracing produced no evidence.")
    external = [line for line in loaded if "/opt/homebrew/" in line or "/Library/Developer/" in line]
    if external:
        raise RuntimeError("Runtime loaded external plugins:\n" + "\n".join(external))
    if not any("libggml-metal.so" in line and str(executable.parent.resolve()) in line for line in loaded):
        raise RuntimeError("Bundled Metal plugin was not loaded.")
    return result.stdout.strip()


def audit_bundle(bundle):
    images = [path for path in bundle.rglob("*") if is_macho(path)]
    if not images:
        raise RuntimeError("The bundle contains no executable code.")
    minimum = "12.0"
    for image in images:
        run(["lipo", image, "-verify_arch", "arm64"], stdout=subprocess.DEVNULL)
        info = inspect_image(image)
        if version_tuple(info["minimum"]) > version_tuple(minimum):
            minimum = info["minimum"]
        for dependency in info["dependencies"]:
            if dependency.startswith("/") and not dependency.startswith(SYSTEM_PREFIXES):
                raise RuntimeError(f"Nonportable dependency in {image}: {dependency}")
            if dependency.startswith("@loader_path/"):
                target = Path(expand_path(dependency, image, image)).resolve()
                if not target.is_file() or bundle.resolve() not in target.parents:
                    raise RuntimeError(f"Missing or escaping bundled library in {image}: {dependency}")
        for path in info["rpaths"]:
            if path.startswith("/") and not path.startswith(SYSTEM_PREFIXES):
                raise RuntimeError(f"Nonportable rpath in {image}: {path}")
    for path in bundle.rglob("*"):
        if path.is_symlink() and bundle.resolve() not in path.resolve().parents:
            raise RuntimeError(f"Symlink escapes the app bundle: {path}")
    return images, minimum
