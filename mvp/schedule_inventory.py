"""Read material schedules from the visible text in a DWG project."""

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from statistics import median


HEADERS = ("구분", "재질", "형태", "규격")
HEADER_COLUMNS = {title: index for index, titles in enumerate(
    (("구분", "부호"), ("재질", "재료"), ("형태", "형상"), ("규격", "치수"))
) for title in titles}
FIELDS = ("item", "material", "shape", "spec")
ROW_TOLERANCE = 0.12


@dataclass(frozen=True)
class Cell:
    handle: str
    text: str
    x: float
    y: float


def text_key(value):
    return " ".join(unicodedata.normalize("NFKC", value).upper().split())


def field_key(value, field):
    if value is None:
        return None
    value = text_key(value)
    if field == "spec":
        value = re.sub(r"(?<=[0-9T])\s*[X×]\s*(?=[0-9])", "X", value)
    return value


def visible_cells(project):
    for entity in project.get("geometry", project.get("entities", ())):
        if entity.get("visible") is False or not entity.get("handle") or not entity.get("points"):
            continue
        text = (entity.get("text") or "").strip()
        if text:
            x, y = entity["points"][0][:2]
            yield Cell(entity["handle"], text, x, y)


def table_frame(origin, headers):
    materials = sorted(headers[1], key=lambda cell: (math.hypot(cell.x-origin.x, cell.y-origin.y), cell.handle))
    for material in materials:
        dx, dy = material.x - origin.x, material.y - origin.y
        squared_spacing = dx * dx + dy * dy
        if not squared_spacing:
            continue

        def project(cell):
            x, y = cell.x - origin.x, cell.y - origin.y
            return (x * dx + y * dy) / squared_spacing, (x * dy - y * dx) / squared_spacing

        def header_column(index, low, high):
            return [(col, cell) for cell in headers[index] for col, row in (project(cell),)
                    if abs(row) < ROW_TOLERANCE and low < col < high]

        next_origin = min((col for col, _ in header_column(0, ROW_TOLERANCE, 6)), default=6)
        shapes = header_column(2, 1.4, min(3, next_origin))
        specs = header_column(3, 2.5, next_origin)
        if len(shapes) != 1 or len(specs) != 1 or shapes[0][0] >= specs[0][0]:
            continue
        shape_col, shape = shapes[0]
        spec_col, spec = specs[0]
        if header_column(1, 1 + ROW_TOLERANCE, spec_col):
            continue
        return (origin, project, (0, 1, shape_col, spec_col),
                [origin.handle, material.handle, shape.handle, spec.handle])
    return None


def table_rows(cells, frame, origins):
    origin, project, centers, header_handles = frame
    limits = [(left + right) / 2 for left, right in zip(centers, centers[1:])]
    limits.append(centers[3] + (centers[3] - centers[2]) * 0.75)
    # A stacked schedule starts a new set of rows even when the vertical gap is small.
    end = min((row-ROW_TOLERANCE for cell in origins if cell != origin for col, row in (project(cell),)
               if abs(col) <= 0.45 and row > ROW_TOLERANCE), default=math.inf)
    columns = [[] for _ in FIELDS]
    for cell in cells:
        col, row = project(cell)
        if not -0.45 <= col <= limits[-1] or not ROW_TOLERANCE < row < end:
            continue
        index = next(index for index, limit in enumerate(limits) if col <= limit)
        columns[index].append((row, cell))

    bands = []
    for row, cell in sorted(columns[0], key=lambda entry: (entry[0], entry[1].handle)):
        if not bands or row - bands[-1][0][0] >= ROW_TOLERANCE:
            bands.append([])
        bands[-1].append((row, cell))
    previous = 0
    gaps = []
    for band in bands:
        row = median(position for position, _ in band)
        designations = sorted((cell for _, cell in band), key=lambda cell: cell.handle)
        gap = row - previous
        # Start near the headers and stop when a gap exceeds the observed row spacing.
        if gap > (max(0.65, 2 * median(gaps)) if gaps else 2):
            break
        candidates = [
            sorted((cell for candidate_row, cell in column if abs(candidate_row - row) < ROW_TOLERANCE),
                   key=lambda cell: cell.handle)
            for column in columns[1:]
        ]
        if not any(candidates):
            continue
        if gap > ROW_TOLERANCE:
            gaps.append(gap)
            previous = row
        ambiguous = len({field_key(cell.text, "item") for cell in designations}) > 1
        result = []
        alternatives = {}
        if len(designations) > 1:
            alternatives["item"] = [{"handle": cell.handle, "text": cell.text} for cell in designations]
        for field, options in zip(FIELDS[1:], candidates):
            distinct = {field_key(cell.text, field) for cell in options}
            result.append(options[0] if len(distinct) == 1 and not ambiguous else None)
            if len(options) > 1 or (ambiguous and options):
                alternatives[field] = [{"handle": cell.handle, "text": cell.text} for cell in options]
        anchors = {}
        for cell in designations:
            anchors.setdefault(field_key(cell.text, "item"), cell)
        for anchor in anchors.values():
            row_cells = [anchor, *result]
            occurrence = {
                "handles": [cell.handle if cell else None for cell in row_cells],
                "headerHandles": header_handles,
            }
            if alternatives:
                occurrence["cellCandidates"] = alternatives
            if ambiguous:
                occurrence["ambiguousItem"] = True
            yield row_cells, occurrence


def schedule_inventory(project):
    """Return schedule variants with row evidence, grouped by item and cell text."""
    cells = list(visible_cells(project))
    headers = defaultdict(list)
    for cell in cells:
        column = HEADER_COLUMNS.get(text_key(cell.text))
        if column is not None:
            headers[column].append(cell)

    inventory = {}
    observed_values = defaultdict(lambda: defaultdict(set))
    origins = sorted(headers[0], key=lambda cell: cell.handle)
    frames = [frame for origin in origins if (frame := table_frame(origin, headers))]
    frame_origins = [frame[0] for frame in frames]
    for frame in frames:
        for row, occurrence in table_rows(cells, frame, frame_origins):
            values = [cell.text if cell else None for cell in row]
            key = tuple(field_key(value, field) for value, field in zip(values, FIELDS))
            variant = inventory.setdefault(key, dict(zip(FIELDS, values), occurrences=[]))
            if occurrence not in variant["occurrences"]:
                variant["occurrences"].append(occurrence)
            if occurrence.get("ambiguousItem"):
                continue
            for field, value in zip(FIELDS[1:], key[1:]):
                if value is not None:
                    observed_values[key[0]][field].add(value)
                for candidate in occurrence.get("cellCandidates", {}).get(field, []):
                    observed_values[key[0]][field].add(field_key(candidate["text"], field))

    for key, variant in inventory.items():
        conflicting = [field for field in FIELDS[1:] if len(observed_values[key[0]][field]) > 1]
        if any(occurrence.get("ambiguousItem") for occurrence in variant["occurrences"]):
            conflicting.insert(0, "item")
        if conflicting:
            variant.update(status="conflict", conflictingFields=conflicting)
        else:
            variant["status"] = "incomplete" if None in key else "complete"
    return list(inventory.values())
