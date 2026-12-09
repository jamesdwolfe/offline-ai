"""Small, local-only tools. Discovery keeps unused schemas out of model context."""
import ast
import csv
import difflib
import fnmatch
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from local_jobs import FeatureError

TEXT = {"type": "string"}
STRINGS = {"type": "array", "items": TEXT, "maxItems": 32}
EXCLUDED = {"node_modules", "venv", "__pycache__", "dist", "build"}


def schema(name, description, properties, required=()):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(required),
                           "additionalProperties": False}}}


ARTIFACT_PROPERTIES = {
    "path": TEXT, "kind": {"type": "string", "enum": ["text", "python", "json", "csv"]},
    "contains": STRINGS, "keys": STRINGS, "columns": STRINGS,
}
EXTRA_TOOLS = [
    schema("discover_tools", "Load extra local tools for this run: project (finding, retrieval, symbols, diffs, "
           "folders, copies), data (JSON/CSV inspection and artifact validation), or workflows (task recipes).",
           {"category": {"type": "string", "enum": ["project", "data", "workflows"]}}, ["category"]),
    schema("run_python", "Actually execute an existing project .py file with a local Python interpreter. "
           "Captures stdout/stderr and exit code; cancellable, NOT sandboxed. Requires enabled commands.",
           {"path": TEXT, "args": STRINGS, "timeout": {"type": "integer", "minimum": 1, "maximum": 600}}, ["path"]),
    schema("get_environment", "Inspect available local Python, Node and Git executables without running them.", {}),
    schema("find_files", "Find non-hidden project files by glob, e.g. **/*.py. Bounded; no symlink traversal.",
           {"pattern": TEXT}, ["pattern"]),
    schema("file_info", "Get a file's size, text SHA-256 and line count, or directory metadata.",
           {"path": TEXT}, ["path"]),
    schema("read_files", "Read small numbered excerpts from up to five files. Use read_file for longer ranges.",
           {"paths": {"type": "array", "items": TEXT, "minItems": 1, "maxItems": 5}}, ["paths"]),
    schema("retrieve_context", "Rank project paths and matching text snippets for a query. Local lexical retrieval, "
           "not embeddings. Reread relevant files before editing.",
           {"query": TEXT}, ["query"]),
    schema("search_history", "Recover matching excerpts from saved messages in this conversation after context compaction. "
           "Past claims are not proof of current file state.", {"query": TEXT}, ["query"]),
    schema("list_symbols", "Parse Python definitions and imports without executing code. Reports line ranges.",
           {"path": TEXT}, ["path"]),
    schema("diff_files", "Compare two UTF-8 project files without changing them.",
           {"left": TEXT, "right": TEXT}, ["left", "right"]),
    schema("make_directory", "Create a relative project directory. Does not move or delete existing files.",
           {"path": TEXT}, ["path"]),
    schema("copy_file", "Copy a UTF-8 project file to a new path. Never overwrites an existing destination.",
           {"source": TEXT, "destination": TEXT}, ["source", "destination"]),
    schema("inspect_data", "Inspect JSON structure or CSV headers and a bounded sample. CSV data_rows and rows "
           "count data records only, excluding the header; total_rows includes the header. Does not execute data.",
           {"path": TEXT}, ["path"]),
    schema("validate_artifact", "Check an actual file's format and optional required text, JSON keys, or CSV columns. "
           "Returns pass/fail with the tested content hash. Syntax is not program correctness.",
           ARTIFACT_PROPERTIES, ["path", "kind"]),
    schema("load_workflow", "Load a small local task recipe; instructions only, not executed work.",
           {"name": {"type": "string", "enum": ["python", "data", "fix_tests", "website"]}}, ["name"]),
]
GROUPS = {
    "project": {"find_files", "file_info", "read_files", "retrieve_context", "list_symbols",
                "diff_files", "make_directory", "copy_file", "search_history"},
    "data": {"inspect_data", "validate_artifact"},
    "workflows": {"load_workflow"},
}
READ_TOOLS = {"discover_tools", "get_environment", "find_files", "file_info", "read_files",
              "retrieve_context", "search_history", "list_symbols", "diff_files", "inspect_data", "validate_artifact", "load_workflow"}
WRITE_TOOLS = {"write_file", "edit_file", "copy_file"}
COMMAND_TOOLS = {"run_command", "run_python", "run_checks"}
CORE_EXTRAS = {"discover_tools", "run_python", "get_environment"}
RECIPES = {
    "python": ["Inspect existing code and inputs.", "Create or edit the requested .py file.",
               "Validate Python syntax.", "Run the script with run_python when commands are enabled.",
               "Inspect actual output and report the exit code; do not equate syntax with execution."],
    "data": ["Inspect headers and sample rows before processing.", "Write a reproducible script for larger transformations.",
             "Preserve the source data.", "Validate the output format and required columns or keys.",
             "Report counts and limitations using actual tool results."],
    "fix_tests": ["Inspect the failure and related symbols.", "Run the configured checks to reproduce when enabled.",
                  "Make a focused implementation change; do not weaken tests to get a pass.",
                  "Rerun the same checks.", "Report passing, failing and unrun checks accurately."],
    "website": ["Inspect the existing entrypoint and assets.", "Make focused HTML, CSS and JavaScript changes.",
                "Run configured checks when enabled.", "Do not claim browser validation without actual browser evidence.",
                "Report relative output paths and unverified behavior."],
}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def csv_counts(data_rows, header_rows):
    return {"rows": data_rows, "data_rows": data_rows, "header_rows": header_rows,
            "total_rows": data_rows + header_rows, "rows_include_header": False,
            "row_count_note": "data_rows and rows exclude the header; total_rows includes it."}


def text_list(value, name, limit=32):
    if (not isinstance(value, list) or len(value) > limit
            or any(not isinstance(v, str) or len(v) > 4096 or "\0" in v for v in value)):
        raise FeatureError(f"{name} must contain at most {limit} short strings.")
    return value


def validate_rule(rule):
    if not isinstance(rule, dict) or set(rule) - set(ARTIFACT_PROPERTIES):
        raise FeatureError("An output check needs path, kind, and optional contains, keys or columns.")
    if (not isinstance(rule.get("path"), str) or not rule["path"]
            or rule.get("kind") not in ("text", "python", "json", "csv")):
        raise FeatureError("Choose an output path and text, python, json or csv format.")
    for name in ("contains", "keys", "columns"):
        text_list(rule.get(name, []), name)
    if rule.get("keys") and rule["kind"] != "json" or rule.get("columns") and rule["kind"] != "csv":
        raise FeatureError("keys require JSON; columns require CSV.")


def validate_artifact(workspace, rule):
    validate_rule(rule)
    result = {"path": rule["path"], "kind": rule["kind"], "state": "failed", "sha256": None,
              "rule_sha256": digest(json.dumps(rule, sort_keys=True))}
    try:
        text = workspace.read(workspace.path(rule["path"]))
        result["sha256"] = digest(text)
        for required in rule.get("contains", []):
            if required not in text:
                raise FeatureError(f"Missing required text: {required[:100]}")
        if rule["kind"] == "python":
            ast.parse(text, filename=rule["path"])
        elif rule["kind"] == "json":
            data = json.loads(text)
            for key in rule.get("keys", []):
                if not isinstance(data, dict) or key not in data:
                    raise FeatureError(f"Missing top-level JSON key: {key}")
        elif rule["kind"] == "csv":
            rows = csv.reader(io.StringIO(text), strict=True)
            header = next(rows, None)
            if not header or any(column not in header for column in rule.get("columns", [])):
                raise FeatureError("CSV is empty or missing a required column.")
            count = 0
            for row in rows:
                if len(row) != len(header):
                    raise FeatureError(f"CSV row {count + 2} has {len(row)} fields; expected {len(header)}.")
                count += 1
            result.update(columns=header, **csv_counts(count, 1))
        result["state"] = "passed"
    except (FeatureError, OSError, ValueError, SyntaxError, csv.Error, RecursionError) as error:
        result["error"] = str(error)[:1000]
    return result


def output_checks(workspace, configured):
    rules = list(configured)
    for path in workspace.changes:
        kind = {".py": "python", ".json": "json", ".csv": "csv"}.get(Path(path).suffix.lower())
        if kind and not any(r["path"] == path and r["kind"] == kind for r in rules):
            rules.append({"path": path, "kind": kind})
    return [validate_artifact(workspace, rule) for rule in rules]


def file_index(workspace, context):
    files, visited, limited = [], 0, False
    for directory, dirs, names in os.walk(workspace.root, followlinks=False):
        context.check()
        visited += 1
        if visited > 1000:
            limited = True
            break
        dirs[:] = sorted(name for name in dirs if not name.startswith(".") and name not in EXCLUDED
                         and not (Path(directory) / name).is_symlink()
                         and not getattr(Path(directory) / name, "is_junction", lambda: False)())
        if len(Path(directory).relative_to(workspace.root).parts) >= 12:
            limited |= bool(dirs)
            dirs[:] = []
        for name in sorted(names):
            path = Path(directory) / name
            if name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(workspace.root).as_posix()
            try:
                workspace.path(relative)
            except FeatureError:
                continue
            files.append(relative)
            if len(files) == 1000:
                return files, True
    return files, limited


def python_executable(configured=""):
    if configured:
        path = Path(configured).expanduser()
        if not path.is_file():
            raise FeatureError("The configured Python executable is unavailable. Update Settings > Agent.")
        return str(path.resolve())
    if not getattr(sys, "frozen", False):
        return sys.executable
    candidate = shutil.which("python3") or shutil.which("python")
    if not candidate:
        raise FeatureError("No Python interpreter found. Choose an installed Python executable in Settings > Agent.")
    return candidate


def runnable_code(message, block_index):
    """Use the same closed, triple-backtick blocks displayed by the chat renderer."""
    if message.get("role") != "assistant" or message.get("state") != "complete":
        raise FeatureError("Only code from a completed assistant response can be run.")
    if type(block_index) is not int or block_index < 0:
        raise FeatureError("Choose a valid code block.")
    lines = message.get("content", "").replace("\r\n", "\n").split("\n")
    blocks, index = 0, 0
    while index < len(lines):
        if not lines[index].startswith("```"):
            index += 1
            continue
        language = lines[index][3:].strip().lower()
        index += 1
        start = index
        while index < len(lines) and not lines[index].startswith("```"):
            index += 1
        if blocks == block_index:
            if index == len(lines):
                raise FeatureError("The code block is incomplete.")
            language = {"py": "python", "python3": "python", "sh": "bash", "shell": "bash"}.get(language, language)
            if language not in ("python", "bash"):
                raise FeatureError("Run supports Python and Bash code blocks only.")
            code = "\n".join(lines[start:index])
            if not code.strip() or len(code) > 100000 or "\0" in code:
                raise FeatureError("Choose nonempty code under 100,000 characters without NUL bytes.")
            return language, code
        blocks += 1
        index += 1
    raise FeatureError("Code block not found.", 404)


def code_interpreter(language, configured=""):
    if language == "python":
        return python_executable(configured)
    executable = shutil.which("bash")
    if not executable:
        raise FeatureError("Bash is not installed or is not on PATH. On Windows, install Git Bash and expose bash on PATH.")
    return executable


def run_code(context, workspace, language, code, executable):
    # Keep helper scripts outside the project; relative file operations use its root.
    with tempfile.TemporaryDirectory(prefix="offline-ai-code-") as directory:
        script = Path(directory) / ("snippet.py" if language == "python" else "snippet.sh")
        script.write_text(code + "\n", encoding="utf-8")
        arguments = ["-B", "-u"] if language == "python" else ["--noprofile", "--norc"]
        env = dict(os.environ)
        env.pop("BASH_ENV", None)
        env.pop("ENV", None)
        context.trace("Run " + language, code, state="running")
        script_path = str(script) if language == "python" else script.as_posix()
        return context.process([executable, *arguments, script_path], cwd=workspace.root,
                               timeout=60, env=env, record_command=True)


def execute(workspace, context, name, arguments, commands):
    if name == "discover_tools":
        category = arguments.get("category")
        if category not in GROUPS:
            raise FeatureError("Choose project, data or workflows.")
        workspace.extra_tools.update(GROUPS[category])
        return {"loaded": sorted(GROUPS[category]), "note": "Stage and command permissions still apply."}
    if name == "get_environment":
        try:
            python = python_executable(getattr(workspace, "python_path", ""))
        except FeatureError:
            python = None
        return {"python": python, "node": shutil.which("node"), "git": shutil.which("git"),
                "commands_enabled": bool(commands), "sandboxed": False}
    if name == "run_python":
        if not commands:
            raise FeatureError("Enable commands in Settings > Agent to run Python.")
        target = workspace.path(arguments.get("path"))
        if target.suffix.lower() != ".py" or not target.is_file():
            raise FeatureError("Choose an existing project .py file.")
        args = text_list(arguments.get("args", []), "args")
        argv = [python_executable(getattr(workspace, "python_path", "")), "-B", "-u", str(target)] + args
        return workspace.execute(context, "run_command", {"argv": argv, "timeout": arguments.get("timeout", 60)}, True)
    if name == "search_history":
        query = arguments.get("query")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise FeatureError("Use a history search of 1-200 characters.")
        matches = []
        for message in reversed(getattr(workspace, "history", [])):
            content = message.get("content", "")
            index = content.casefold().find(query.casefold())
            if index >= 0:
                matches.append({"id": message["id"], "role": message["role"], "state": message.get("state"),
                                "excerpt": content[max(0, index - 150):index + 650]})
                if len(matches) == 8:
                    break
        return {"matches": matches, "limit": 8}
    if name in ("find_files", "retrieve_context"):
        files, limited = file_index(workspace, context)
        if name == "find_files":
            pattern = arguments.get("pattern")
            if not isinstance(pattern, str) or not 1 <= len(pattern) <= 200 or pattern.startswith(("/", ".")):
                raise FeatureError("Use a relative, non-hidden glob such as **/*.py.")
            matches = [p for p in files if fnmatch.fnmatchcase(p, pattern)
                       or pattern.startswith("**/") and fnmatch.fnmatchcase(p, pattern[3:])]
            return {"files": matches[:100], "limited": limited or len(matches) > 100}
        query = arguments.get("query")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 300:
            raise FeatureError("Use a query of 1-300 characters.")
        terms = set(re.findall(r"[\w.-]+", query.casefold())) - {"the", "a", "in", "and", "or", "of", "to"}
        if not terms:
            raise FeatureError("Include a filename, symbol or topic.")
        matches, scanned = [], 0
        for path in files:
            context.check()
            try:
                text = workspace.read(workspace.path(path))
            except (FeatureError, OSError):
                continue
            scanned += len(text.encode())
            if scanned > 8 * 1024 * 1024:
                limited = True
                break
            score = sum(8 for term in terms if term in path.casefold())
            snippets = []
            for number, line in enumerate(text.splitlines(), 1):
                hits = sum(term in line.casefold() for term in terms)
                if hits:
                    score += min(hits, 3)
                    if len(snippets) < 3:
                        snippets.append({"line": number, "text": line[:300]})
            if score:
                matches.append({"path": path, "score": score, "sha256": digest(text), "snippets": snippets})
        matches.sort(key=lambda m: (-m["score"], m["path"]))
        return {"matches": matches[:8], "limited": limited or len(matches) > 8, "method": "local lexical ranking"}
    if name == "file_info":
        path = workspace.path(arguments.get("path"))
        if not path.exists():
            return {"path": arguments["path"], "exists": False}
        result = {"path": arguments["path"], "exists": True, "directory": path.is_dir(), "size": path.stat().st_size}
        if path.is_file():
            try:
                text = workspace.read(path)
                result.update(sha256=digest(text), lines=len(text.splitlines()))
            except FeatureError:
                result["text_available"] = False
        return result
    if name == "read_files":
        paths = text_list(arguments.get("paths"), "paths", 5)
        if not paths:
            raise FeatureError("Choose 1-5 files.")
        results = []
        for path in paths:
            result = workspace.execute(context, "read_file", {"path": path, "line_count": 60})
            if len(result.get("content", "")) > 4000:
                result = {"path": path, "error": "Use read_file with a smaller range for this file."}
            results.append(result)
        return {"files": results}
    if name == "list_symbols":
        path = workspace.path(arguments.get("path"))
        if path.suffix.lower() != ".py":
            raise FeatureError("Symbol inspection currently supports Python files.")
        tree = ast.parse(workspace.read(path), filename=arguments["path"])
        symbols = [{"name": node.name, "kind": type(node).__name__, "line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno)}
                   for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        imports = [{"module": getattr(node, "module", None), "names": [n.name for n in node.names], "line": node.lineno}
                   for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]
        return {"symbols": sorted(symbols, key=lambda s: s["line"])[:100],
                "imports": imports[:50], "limited": len(symbols) > 100 or len(imports) > 50}
    if name == "diff_files":
        left = workspace.read(workspace.path(arguments.get("left")))
        right = workspace.read(workspace.path(arguments.get("right")))
        diff = "".join(difflib.unified_diff(left.splitlines(True), right.splitlines(True),
                                          fromfile=arguments["left"], tofile=arguments["right"]))
        return {"diff": diff[:16000], "limited": len(diff) > 16000}
    if name == "make_directory":
        path = workspace.path(arguments.get("path"))
        existed = path.is_dir()
        path.mkdir(parents=True, exist_ok=True)
        return {"directory": path.relative_to(workspace.root).as_posix(), "created": not existed,
                "note": "Directory creation is not included in file undo."}
    if name == "copy_file":
        text = workspace.read(workspace.path(arguments.get("source")))
        target = workspace.path(arguments.get("destination"))
        if target.exists():
            raise FeatureError("The copy destination already exists.")
        return workspace.execute(context, "write_file", {"path": arguments["destination"], "content": text, "_create_only": True})
    if name == "inspect_data":
        path = workspace.path(arguments.get("path"))
        text = workspace.read(path)
        if path.suffix.lower() == ".json":
            data = json.loads(text)
            if isinstance(data, dict):
                info = {"type": "object", "keys": list(data)[:100], "count": len(data)}
            elif isinstance(data, list):
                info = {"type": "array", "count": len(data), "sample": data[:3]}
            else:
                info = {"type": type(data).__name__, "value": data}
        elif path.suffix.lower() == ".csv":
            rows = csv.reader(io.StringIO(text), strict=True)
            header = next(rows, None)
            columns, sample, count, inconsistent = header or [], [], 0, 0
            for row in rows:
                count += 1
                inconsistent += len(row) != len(columns)
                if len(sample) < 5:
                    sample.append(row)
            info = {"columns": columns, **csv_counts(count, int(header is not None)),
                    "sample": sample, "inconsistent_rows": inconsistent}
        else:
            raise FeatureError("Choose a .json or .csv file.")
        raw = json.dumps(info, ensure_ascii=False)
        return {"path": arguments["path"], "sha256": digest(text),
                **({"summary": raw[:8000], "limited": True} if len(raw) > 8000 else {"data": info})}
    if name == "validate_artifact":
        return validate_artifact(workspace, arguments)
    if name == "load_workflow":
        recipe = RECIPES.get(arguments.get("name"))
        if recipe is None:
            raise FeatureError("Choose python, data, fix_tests or website.")
        return {"name": arguments["name"], "steps": recipe, "executed": False}
    raise FeatureError("That tool is not available in this run.")
