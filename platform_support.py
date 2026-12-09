"""Small OS adapters shared by source runs and desktop packages."""
import os
from pathlib import Path
import signal
import subprocess
import sys


def lock_file(path):
    handle = Path(path).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, ImportError):
        handle.close()
        raise
    return handle


def process_options():
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def child_environment(extra=None):
    source = os.environ if extra is None else extra
    env = {key: value for key, value in source.items()
           if not key.startswith(("PYTHON", "_PYI", "DYLD_"))}
    # A frozen process's library search path must not contaminate external Python.
    if "LD_LIBRARY_PATH_ORIG" in env:
        env["LD_LIBRARY_PATH"] = env.pop("LD_LIBRARY_PATH_ORIG")
    else:
        env.pop("LD_LIBRARY_PATH", None)
    env.pop("OFFLINE_AI_BUNDLE_ROOT", None)
    env["PYTHONUTF8"] = "1"
    return env


def stop_process_tree(process, timeout=4):
    if os.name == "nt":
        if process.poll() is None:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout + 4)
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=timeout)
        return
    # Also clean descendants of a command whose parent exited before we observed it.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=timeout)
    finally:
        # A parent can exit while a background child ignores SIGTERM.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def read_log_tail(path, limit):
    with Path(path).open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        stream.seek(max(0, size - limit))
        content = stream.read(limit).decode("utf-8", errors="replace")
    return ("[Earlier output omitted]\n" if size > limit else "") + content


def executable_name(name):
    return name + ".exe" if sys.platform == "win32" and not name.endswith(".exe") else name


def reveal_folder(path):
    """Reveal a validated directory through the OS, never through a command shell."""
    target = Path(path).resolve(strict=True)
    if not target.is_dir():
        raise NotADirectoryError("Choose an existing project folder.")
    if sys.platform == "win32":
        os.startfile(str(target), "explore")
        return
    if sys.platform == "darwin":
        # Reveal, rather than execute, folders that happen to be application bundles.
        command = ["/usr/bin/open", "-R", str(target)]
    elif sys.platform.startswith("linux"):
        command = ["/usr/bin/xdg-open", str(target)]
    else:
        raise OSError("This platform has no supported file browser.")
    subprocess.run(command, check=True, timeout=10, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env=child_environment())
