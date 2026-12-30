"""Task-independent IFC geometry inspection with explicit units and provenance."""
import json

from document_tools import python_command


IFC_READER = r'''
import csv
import json
import math
from pathlib import Path

def inspect_ifc(path, element_type, start, count, save_csv):
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.placement
    import ifcopenshell.util.unit
    if start < 1 or not 1 <= count <= 200:
        raise ValueError("start is 1-based; count must be in 1..200")
    model = ifcopenshell.open(path)
    length_unit = ifcopenshell.util.unit.get_project_unit(model, "LENGTHUNIT")
    if length_unit is None:
        raise ValueError("IFC declares no project length unit; establish units from source evidence first")
    scale = float(ifcopenshell.util.unit.calculate_unit_scale(model))
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("Invalid IFC length-unit conversion")
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("convert-back-units", False)
    elements = sorted(model.by_type(element_type), key=lambda element: element.id())
    axes = ("x", "y", "z")
    rows = []
    for element in elements[start - 1:start - 1 + count]:
        row = {"entity_id": element.id(), "global_id": getattr(element, "GlobalId", None),
               "name": getattr(element, "Name", None), "tag": getattr(element, "Tag", None),
               "type": element.is_a(),
               "opening_entity_ids": sorted({rel.RelatedOpeningElement.id()
                   for rel in getattr(element, "HasOpenings", ())}),
               "host_entity_ids": sorted({rel.RelatingBuildingElement.id()
                   for rel in getattr(element, "VoidsElements", ())}),
               "geometry_ok": False,
               "error": ""}
        for axis in axes:
            for side in ("min", "max"):
                for unit in ("m", "project"):
                    row[axis + "_" + side + "_" + unit] = None
            row[axis + "_size_m"] = None
            row[axis + "_origin_m"] = None
        placement = getattr(element, "ObjectPlacement", None)
        if placement is not None:
            try:
                matrix = ifcopenshell.util.placement.get_local_placement(placement)
                for i, axis in enumerate(axes):
                    row[axis + "_origin_m"] = float(matrix[i, 3]) * scale
            except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
                row["placement_error"] = type(exc).__name__
        try:
            shape = ifcopenshell.geom.create_shape(settings, element)
            vertices = tuple(shape.geometry.verts)
            if not vertices or len(vertices) % 3 or not all(math.isfinite(v) for v in vertices):
                raise ValueError("No valid finite triangulated vertices")
            for i, axis in enumerate(axes):
                lo, hi = min(vertices[i::3]), max(vertices[i::3])
                row[axis + "_min_m"], row[axis + "_max_m"] = lo, hi
                row[axis + "_size_m"] = hi - lo
                row[axis + "_min_project"], row[axis + "_max_project"] = lo / scale, hi / scale
            row["geometry_ok"] = True
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            row["error"] = type(exc).__name__ + ": " + str(exc)[:200]
        rows.append(row)
    result = {"source": str(path), "schema": model.schema, "library_version": ifcopenshell.version,
              "element_type": element_type, "total_elements": len(elements), "start": start,
              "next_start": start + len(rows), "returned": len(rows),
              "coordinates_unit": "m", "coordinate_frame": "IFC world placement; not georeferenced map coordinates",
              "project_length_to_m": scale, "project_length_unit": {
                  "kind": length_unit.is_a(), "name": getattr(length_unit, "Name", None),
                  "prefix": getattr(length_unit, "Prefix", None)},
              "geometry_failures": sum(not row["geometry_ok"] for row in rows),
              "limitations": "Axis-aligned mesh bounds, not wall centreline, stiffness, exact clash or structural analysis. "
                             "Placement origins alone are not physical extents. Failed geometry is not replaced by zero.",
              "elements": rows}
    if save_csv:
        target = Path(save_csv)
        target.parent.mkdir(parents=True, exist_ok=True)
        columns = list(dict.fromkeys(key for row in rows for key in row))
        with target.open("w", newline="", encoding="utf-8") as handle:
            if columns:
                writer = csv.DictWriter(handle, fieldnames=columns)
                writer.writeheader()
                writer.writerows({key: json.dumps(value) if isinstance(value, list) else value
                                  for key, value in row.items()} for row in rows)
        result.update(csv_path=str(target), csv_rows=len(rows), elements=rows[:5])
    return result
'''


def inspect_ifc(path, element_type="IfcWall", start=1, count=50, save_csv=""):
    """Deterministic local entry point, also used by the fixture check."""
    namespace = {}
    exec(IFC_READER, namespace)
    return namespace["inspect_ifc"](path, element_type, start, count, save_csv)


def geometry_command(path, element_type, start, count, save_csv):
    if not all(isinstance(value, str) for value in (path, element_type, save_csv)):
        raise ValueError("path, element_type and save_csv must be strings")
    if not isinstance(start, int) or not isinstance(count, int) or start < 1 or not 1 <= count <= 200:
        raise ValueError("start is 1-based; count must be in 1..200")
    args = json.dumps([path, element_type, start, count, save_csv])
    return python_command(IFC_READER + "\nimport json\nprint(json.dumps(inspect_ifc(*json.loads(" +
                          repr(args) + ")), allow_nan=False))")
