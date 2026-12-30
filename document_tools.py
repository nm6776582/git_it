"""Generic task-container readers and safely transported Python source."""
import base64
import json
import shlex


def python_command(code):
    encoded = base64.b64encode(code.encode("utf-8")).decode("ascii")
    launcher = "import base64; exec(compile(base64.b64decode(" + repr(encoded) + "), '<agent-python>', 'exec'))"
    return "python3 -c " + shlex.quote(launcher)


READER = r'''
import csv
import json
from pathlib import Path
import zipfile
import xml.etree.ElementTree as ET

def read_document(path, start, count, section):
    path = Path(path)
    if start < 1 or not 1 <= count <= 100:
        raise ValueError("start is 1-based; count must be between 1 and 100")
    result = {"source": str(path), "items": []}
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        import pymupdf
        with pymupdf.open(path) as doc:
            result.update(unit="page", total=len(doc))
            for i in range(start - 1, min(len(doc), start - 1 + min(count, 5))):
                result["items"].append({"page": i + 1, "text": doc[i].get_text()})
    elif suffix == ".docx":
        # Paragraphs and table rows in document order; no invented page numbers.
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        with zipfile.ZipFile(path) as archive:
            body = ET.fromstring(archive.read("word/document.xml")).find("w:body", ns)
        blocks = []
        for child in body:
            if child.tag.endswith("}p"):
                blocks.append("".join(n.text or "" for n in child.findall(".//w:t", ns)))
            elif child.tag.endswith("}tbl"):
                for row in child.findall("w:tr", ns):
                    blocks.append(" | ".join("".join(n.text or "" for n in cell.findall(".//w:t", ns))
                                             for cell in row.findall("w:tc", ns)))
        result.update(unit="body block (paragraph or table row)", total=len(blocks))
        result["items"] = [{"block": i + 1, "text": blocks[i]}
                           for i in range(start - 1, min(len(blocks), start - 1 + count))]
    elif suffix in (".xlsx", ".xlsm"):
        import openpyxl
        formulas = openpyxl.load_workbook(path, read_only=True, data_only=False)
        cached = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            result["sheets"] = formulas.sheetnames
            sheet = formulas[section or formulas.sheetnames[0]]
            values = cached[sheet.title]
            result.update(unit="row", sheet=sheet.title, total=sheet.max_row)
            for row in sheet.iter_rows(min_row=start, max_row=min(sheet.max_row, start + count - 1),
                                       max_col=min(sheet.max_column, 60)):
                cells = []
                for cell in row:
                    if cell.value is None:
                        continue
                    item = {"cell": cell.coordinate, "value": cell.value}
                    if cell.data_type == "f":
                        item["cached_value"] = values[cell.coordinate].value
                    cells.append(item)
                result["items"].append({"row": row[0].row, "cells": cells})
            result["note"] = "Cached formula values may be absent/stale; recompute critical results. Up to 60 columns."
        finally:
            formulas.close()
            cached.close()
    elif suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        result.update(unit="CSV row", total=len(rows))
        result["items"] = [{"row": i + 1, "cells": rows[i]}
                           for i in range(start - 1, min(len(rows), start - 1 + count))]
    elif suffix in (".txt", ".md", ".json", ".yaml", ".yml", ".xml"):
        lines = path.read_text(encoding="utf-8").splitlines()
        result.update(unit="line", total=len(lines))
        result["items"] = [{"line": i + 1, "text": lines[i]}
                           for i in range(start - 1, min(len(lines), start - 1 + count))]
    else:
        raise ValueError("Unsupported format. Use run_python with installed geometry/CAD libraries for IFC/DXF.")
    # Remove whole trailing units rather than cutting through a table or number.
    while result["items"] and len(json.dumps(result, default=str)) > 12000:
        if len(result["items"]) == 1:
            result["items"] = []
            result["error"] = "One unit exceeds the text limit. Use run_python for a targeted extraction."
            break
        result["items"].pop()
        result["truncated"] = True
    result["next_start"] = start + len(result["items"])
    return result
'''


def document_command(path, start, count, section):
    if not isinstance(path, str) or not isinstance(section, str):
        raise ValueError("path and section must be strings")
    if not isinstance(start, int) or not isinstance(count, int) or start < 1 or not 1 <= count <= 100:
        raise ValueError("start is 1-based and count is between 1 and 100")
    args = json.dumps([path, start, count, section])
    return python_command(READER + "\nprint(json.dumps(read_document(*json.loads(" + repr(args) + ")), default=str))")
