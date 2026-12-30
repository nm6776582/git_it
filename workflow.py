"""Opt-in stages with durable handoffs; these gates do not certify engineering."""
import json
import re

from document_tools import python_command

MAX_HANDOFF_BYTES = 64000


STAGE_INSTRUCTIONS = {
    "draft": """FIRST DELIVERABLE VERSION. Save a useful first version at the original task's
exact output paths now, before the longer calculation stage. Include substantive
work from the actual sources: governing requirements and conflicts with citations,
verified geometry/take-off, and small executed calculations on established inputs.
Use the requested formats and archive members. Prefer render_package to render
substantive structured data into all requested formats directly. If that helper
is available and blank workbook templates are provided, use their actual paths
as the render JSON template field to preserve all required sheets and headings.
If the helper
is unavailable, use a small script that writes and reopens the outputs in one
execution; do not spend this stage planning the
whole final analysis. Do not restart inventories or attempt one giant solver.
Clearly label this first version incomplete and list the uncomputed quantities,
unperformed checks and remaining work inside its narrative/calculation documents.
Never invent results, fill uncomputed design quantities with zero, or mark an
unperformed check passed. Keep uncomputed tables empty with explicit incomplete
limitations; substantive sourced work must appear elsewhere in the package.
An archive of empty templates is not a useful first version. Save the actual
substantive files, then assemble and validate the
requested archive. Preserve it on disk while refining the analysis later. This
stage's file check is not engineering approval or final task completion.""",
    "evidence": """EVIDENCE STAGE ONLY. Read the governing sources, reconcile revisions and units,
and save .evidence-loop/evidence.json in the project directory. Use write_file
or run_python to create the directory/file. The JSON must be an object with:
- facts: a nonempty list of objects with name, value, unit, source, location;
  source is a real file path and location is its page/cell/row/JSON key.
  unit may be null for a qualitative statement. For quantitative values, give
  the actual unit, or "dimensionless" only when the source establishes that.
  Missing numeric units are carried as unresolved issues, never guessed.
- deliverables: a nonempty list of requested output paths;
- unresolved: a list of missing or ambiguous inputs (may be empty).
Keep the JSON under 64,000 bytes. Preserve literal source filenames and paths;
never abbreviate them to meet a size limit. Compress prose or save large tables
separately instead. Save specific values, not a list of documents
you found. A file inventory alone cannot pass. Locations such as N/A, unknown
or TBD are invalid: record missing evidence under unresolved instead. Include
the actual governing parameters or sourced decisions needed for computation;
do not invent missing facts. Finish this stage with a short summary
after reopening the file. The next stage gets a fresh conversation and this
saved evidence. Final deliverables are not required at this stage.""",
    "calculation": """CALCULATION STAGE ONLY. Use the saved evidence below and the real inputs.
Write and execute a reusable calculation/processing script, saving numerical
results or application exports on disk. Start writing these files immediately;
reopen sources only for a specific missing input. Do not repeat inventories.
Within the first three calls, save and run a small real calculation module on
the inputs you already have. Extend it in small tested modules; do not design
one giant script in a single response. Use write_file and append_file for
complete chunks of at most 120 lines / 6000 characters, then run the saved code.
Keep the checkpoint's progress field current with exact script/result paths,
what actually ran, remaining missing inputs, and the next executable action.
After context recovery, continue these saved modules rather than reread all inputs.
Resolve any validator warning about a missing numeric unit against the original
source before using that value in an equation. A null unit never means dimensionless.
Save .evidence-loop/calculation_check.json, an object containing:
- script: path of the real reusable script you executed;
- results: nonempty list of real result-file paths;
- checks: nonempty list of objects with description and passed (a boolean),
  reporting checks actually performed; do not mark an unperformed check passed;
- unresolved: a list of limitations or failed checks (may be empty).
Keep the JSON under 64,000 bytes. Preserve the actual script/result paths.
This record is a handoff, not a claim that
the task is solved. Final packaging happens in the next fresh conversation.
Finish with a short summary after saving the script, results and record.""",
    "package": """DELIVERABLE STAGE. Use the saved evidence and computed files below. Refine any
existing first version in place, preserving its useful source work. Produce
every requested format at the original task's exact output paths. Reopen and
validate them and assemble the required package. Do not restart discovery or
replace calculations with placeholders. State unresolved limitations honestly.
Only finish when the actual deliverable files exist and have been checked.""",
}


def validate_record(stage, record):
    """Validate structure and reject empty evidence; source truth still needs auditing."""
    from pathlib import PurePosixPath

    placeholders = {"n/a", "na", "none", "unknown", "not available", "not specified", "tbd", "?", ""}
    if not isinstance(record, dict) or not isinstance(record.get("unresolved"), list):
        raise ValueError("Stage record must be an object with an unresolved list")
    if stage == "evidence":
        facts, outputs = record.get("facts"), record.get("deliverables")
        if not isinstance(facts, list) or not facts:
            raise ValueError("Save a nonempty facts list with actual extracted values")
        substantive = 0
        unit_warnings = []
        for index, fact in enumerate(facts):
            label = "facts[" + str(index) + "]"
            if not isinstance(fact, dict) or "value" not in fact:
                raise ValueError(label + " needs a value and source coordinates")
            for key in ("name", "source", "location"):
                if not isinstance(fact.get(key), str) or not fact[key].strip():
                    raise ValueError(label + "." + key + " must be nonempty text")
            label += " (" + fact["name"][:100] + ")"
            if "unit" not in fact or (fact["unit"] is not None and not isinstance(fact["unit"], str)):
                raise ValueError(label + ".unit must be a string or null")
            if fact["location"].strip().lower().rstrip(".") in placeholders:
                raise ValueError(label + " needs an actual page/cell/row/entity/JSON-key location; move unavailable evidence to unresolved")
            value = fact["value"]
            if value is None or (isinstance(value, str) and value.strip().lower().rstrip(".") in placeholders):
                raise ValueError(label + " needs an extracted value; move missing values to unresolved")
            # This is a transcription handoff, not an engineering acceptance
            # gate. Qualitative facts need no physical unit. Preserve uncertain
            # quantitative units as explicit issues for the calculation stage;
            # never infer them from a name or silently call them dimensionless.
            def contains_number(item):
                if type(item) in (int, float):
                    return True
                if isinstance(item, str):
                    try:
                        float(item)
                        return True
                    except ValueError:
                        return False
                if isinstance(item, dict):
                    return any(contains_number(v) for v in item.values())
                if isinstance(item, list):
                    return any(contains_number(v) for v in item)
                return False
            unit = fact["unit"]
            if contains_number(value) and (unit is None or unit.strip().lower().rstrip(".") in placeholders):
                unit_warnings.append("Validator: " + label + " has a quantitative value without an established unit. "
                    "Resolve its unit (including whether dimensionless) from the cited source before calculation.")
            # File references are useful metadata, but alone are not extracted
            # evidence. Qualitative decisions remain valid (no numeric quota).
            reference = isinstance(value, str) and PurePosixPath(value.strip()).suffix.lower() in {
                ".pdf", ".docx", ".xlsx", ".csv", ".json", ".ifc", ".dxf", ".ply", ".txt", ".md"}
            if not reference and not isinstance(value, (dict, list)):
                substantive += 1
        if not substantive:
            raise ValueError("File references alone are not evidence: extract actual source values or governing decisions with source locations")
        if not isinstance(outputs, list) or not outputs or not all(isinstance(p, str) and p.strip() for p in outputs):
            raise ValueError("Save the requested deliverable paths")
        if unit_warnings:
            # Do not rewrite the evidence file or invent a missing unit. The
            # augmented in-memory handoff explicitly carries these limitations.
            record = dict(record, unresolved=[*record["unresolved"], *[
                warning for warning in unit_warnings if warning not in record["unresolved"]]])
    elif stage == "calculation":
        if not isinstance(record.get("script"), str) or not record["script"].strip():
            raise ValueError("Save the executed script path")
        results, checks = record.get("results"), record.get("checks")
        if not isinstance(results, list) or not results or not all(isinstance(p, str) and p.strip() for p in results):
            raise ValueError("Save the computed result-file paths")
        if not isinstance(checks, list) or not checks:
            raise ValueError("Record the checks actually performed")
        for check in checks:
            if not isinstance(check, dict) or not isinstance(check.get("description"), str) or not check["description"].strip() or type(check.get("passed")) is not bool:
                raise ValueError("Each check needs a description and boolean passed")
    else:
        raise ValueError("Unknown handoff stage")
    return record


def inspection_request(name, arguments):
    if name in ("read_file", "read_document", "read_image", "mcp_search"):
        return True
    # Exporting geometry may intentionally refresh a changed file; do not block it.
    if name == "inspect_ifc":
        return not arguments.get("save_csv")
    if name == "bash":
        command = arguments.get("command", "").strip()
        return bool(re.match(r"^(?:ls|find)\b", command)) and not re.search(r"[;|&>]|\$|`|\n|\s-(?:exec|delete)\b", command)
    return False


def stage_check_command(stage):
    if stage not in ("evidence", "calculation"):
        raise ValueError("Unknown handoff stage")
    # Run this trusted validator inside the task container. No generated code
    # or source documents are executed by the harness/host for this gate.
    import inspect
    code = inspect.getsource(validate_record) + "\nMAX_HANDOFF_BYTES = " + str(MAX_HANDOFF_BYTES) + "\n" + r'''
import json,hashlib
from pathlib import Path

def check_stage(stage):
    try:
        name = 'evidence' if stage == 'evidence' else 'calculation_check'
        path = Path('.evidence-loop') / (name + '.json')
        data = path.read_bytes()
        if len(data) > MAX_HANDOFF_BYTES:
            raise ValueError('Stage record exceeds 64000 bytes; preserve real file paths and condense prose or move large tables to CSVs')
        def invalid_constant(value):
            raise ValueError('Non-JSON numeric value in stage record')
        record = validate_record(stage, json.loads(data, parse_constant=invalid_constant))
        paths = [fact['source'] for fact in record['facts']] if stage == 'evidence' else [record['script'], *record['results']]
        for value in paths:
            p = Path(value)
            if not p.is_file() or p.stat().st_size == 0:
                raise ValueError('Missing or empty referenced file: ' + value)
        # Return a small receipt, not the whole record through stdout (which
        # can be truncated). The harness reads/hashes the file separately.
        return {'ok': True, 'record_path': str(path), 'record_bytes': len(data),
                'record_sha256': hashlib.sha256(data).hexdigest(),
                'unresolved_count': len(record['unresolved']),
                'scope': 'Handoff structure and referenced-file existence only; engineering content and self-reported checks are not certified.'}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return {'ok': False, 'error': str(exc)[:500]}
'''
    return python_command(code + "\nprint(json.dumps(check_stage(" + repr(stage) + "), allow_nan=False))")
