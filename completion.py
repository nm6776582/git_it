"""Conservative completion checks, independent of model self-assessment."""
import json
from pathlib import PurePosixPath
import re

from document_tools import python_command


def has_unparsed_tool_call(text):
    return any(marker in text for marker in (
        "<|tool_call>", "<tool_call|>", "<|channel>call:", "<tool_call>"))


def tool_arguments(call):
    """Decode arguments; keep failed calls replayable by strict chat templates.

    The empty object is only a history placeholder paired with an error tool
    result. The invalid request is never executed, nor are missing arguments
    guessed. Some model servers JSON.parse every historical argument string.
    """
    def reject_constant(value):
        raise ValueError("Non-JSON numeric constant: " + value)

    function = call["function"]
    try:
        arguments = json.loads(function["arguments"], parse_constant=reject_constant)
        if not isinstance(arguments, dict):
            raise ValueError("Arguments must be a JSON object")
        return arguments
    except (ValueError, TypeError, KeyError) as exc:
        function["arguments"] = "{}"
        raise ValueError("Malformed tool arguments: request not executed. "
                         "The history contains an empty argument placeholder. "
                         "Resend a complete JSON argument object.") from exc


def explicit_output_paths(instruction):
    """Find only file paths explicitly introduced as write/save destinations.

    This deliberately does not guess paths from source references or infer
    application-only deliverables. The engineering review still checks the
    complete task contract; existence is only a minimum completion condition.
    """
    pattern = re.compile(
        r"\b(?:write|save|export|deliver)\b[^\n.]{0,100}?\b(?:to|at|as)\s+"
        r"(?:`(/[^`\n]+)`|\"(/[^\"\n]+)\"|'(/[^'\n]+)'|(/[^\s`\"',;]+))", re.I)
    paths = []
    for match in pattern.finditer(instruction):
        path = next(group for group in match.groups() if group).rstrip(".)")
        if PurePosixPath(path).suffix and path not in paths:
            paths.append(path)
    return paths


def declared_archive_members(paths, evidence):
    """Use literal names from the verified handoff, including a descriptive list."""
    archives = [p for p in paths if PurePosixPath(p).suffix.lower() == '.zip']
    if len(archives) != 1 or not isinstance(evidence, dict):
        return {}
    members = []
    for path in evidence.get('deliverables', []):
        if not isinstance(path, str):
            continue
        tokens = [next(g for g in match.groups() if g) for match in re.finditer(
            r'''[`"']([^`"']+\.[A-Za-z][A-Za-z0-9]{0,7})[`"']|([^\s`"'(),;]+\.[A-Za-z][A-Za-z0-9]{0,7})(?=$|[\s`"'(),;])''', path)]
        # A lone literal filename may contain spaces. Multiple filename tokens
        # indicate a list such as "bundle.zip containing a.csv, memo.md".
        values = tokens if len(tokens) > 1 or not re.search(r'\.[A-Za-z][A-Za-z0-9]{0,7}$',path.strip()) else [path.strip().strip('`"\'')]
        for value in values:
            name = PurePosixPath(value).name
            if name and PurePosixPath(name).suffix and PurePosixPath(name).suffix.lower() != '.zip' and name not in members:
                members.append(name)
    return {archives[0]: members} if members else {}


CHECK = r'''
import json
from pathlib import Path
import zipfile

def check_outputs(paths, archive_members=None):
    archive_members = archive_members or {}
    items = []
    for path in paths:
        p = Path(path)
        item = {"path": path, "ok": False}
        try:
            if not p.is_file():
                item["reason"] = "missing file"
            elif p.stat().st_size == 0:
                item["reason"] = "empty file"
            elif p.suffix.lower() in (".zip", ".docx", ".xlsx", ".pptx"):
                with zipfile.ZipFile(p) as archive:
                    entries = [entry for entry in archive.infolist() if not entry.is_dir()]
                    if not entries or not any(entry.file_size for entry in entries):
                        item["reason"] = "archive contains no nonempty files"
                    elif sum(entry.file_size for entry in entries) > 512 * 1024 * 1024:
                        item["reason"] = "archive exceeds the verification size limit"
                    elif archive.testzip() is not None:
                        item["reason"] = "archive integrity check failed"
                    else:
                        expected = archive_members.get(path, [])
                        by_name = {entry.filename: entry for entry in entries}
                        missing = [name for name in expected if name not in by_name]
                        empty = [name for name in expected if name in by_name and by_name[name].file_size == 0]
                        if missing or empty:
                            item.update(reason="declared archive members missing or empty", missing_members=missing, empty_members=empty)
                        else:
                            item.update(ok=True, size=p.stat().st_size, archive_files=len(entries), checked_members=expected)
            else:
                item.update(ok=True, size=p.stat().st_size)
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
            item["reason"] = type(exc).__name__
        items.append(item)
    return {"ok": all(item["ok"] for item in items), "files": items,
            "scope": "Existence/basic archive validity only; engineering content is not validated."}
'''


def output_check_command(paths, archive_members=None):
    args = json.dumps([paths, archive_members or {}])
    return python_command(CHECK + "\nargs=json.loads(" + repr(args) + ")\nprint(json.dumps(check_outputs(*args)))")
