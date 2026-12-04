"""Conservative projected member takeoff from the detailed framing plans."""

from collections import defaultdict
from math import dist, isclose
import re
from statistics import median

from schedule_inventory import schedule_inventory, text_key


TOLERANCE = 0.1  # mm, including numeric noise on repeated views


def _text(entity):
    return (entity.get("text") or "").strip()


def _xy(entity):
    return entity["points"][0][:2]


def _in_bounds(point, bounds):
    x, y = point[:2]
    left, bottom, right, top = bounds
    return left <= x <= right and bottom <= y <= top


def _plan_bounds(scope, origin, texts):
    """Isolate the framing plan from sections and elevations sharing the sheet."""
    sheet = scope.get("bounds")
    if not sheet:
        return None
    axes = []
    for entity in texts:
        point = _xy(entity)
        label = re.fullmatch(r"([A-Z])(\d+)", text_key(_text(entity)))
        if label and point[1] > origin[1] and _in_bounds(point, sheet):
            axes.append((label[1], int(label[2]), point))
    rows = []
    for axis in sorted(axes, key=lambda item: item[2][1]):
        if not rows or axis[2][1] - rows[-1][0][2][1] > (sheet[2] - sheet[0]) * 0.005:
            rows.append([])
        rows[-1].append(axis)
    groups = []
    for row in rows:
        # A run must be a single numbered axis family, without skipped or
        # repeated labels. Isolated labels outside a run cannot set its bounds.
        if len(row) < 3 or len({axis[0] for axis in row}) != 1:
            continue
        group = sorted(row, key=lambda item: item[2][0])
        steps = [second[1] - first[1] for first, second in zip(group, group[1:])]
        if set(steps) not in ({1}, {-1}):
            continue
        spaces = [second[2][0] - first[2][0] for first, second in zip(group, group[1:])]
        typical = median(spaces)
        if typical <= 0 or any(not typical / 4 <= space <= typical * 2 for space in spaces):
            continue
        groups.append(group)
    if len(groups) != 1:
        return None
    group = groups[0]
    left, right = group[0][2][0], group[-1][2][0]
    base = min(axis[2][1] for axis in group)
    width = right - left
    margin = width * 0.03
    signature = tuple((prefix, number, _signature([point], origin)) for prefix, number, point in group)
    return (left - margin, base, right + margin, sheet[3]), signature


def _axis_lines(lines, bounds, axis):
    normal = 1 - axis
    result = {}
    for line in lines:
        start, end = sorted((p[:2] for p in line["points"]), key=lambda p: p[axis])
        if not (_in_bounds(start, bounds) and _in_bounds(end, bounds)):
            continue
        if abs(start[normal] - end[normal]) > TOLERANCE:
            continue
        key = tuple(round(value, 3) for value in (*start, *end))
        result.setdefault(key, (start, end, line["handle"]))
    return list(result.values())


def _section_width(row):
    size = re.match(r"^\s*\d+(?:\.\d+)?\s*[Xx×]\s*(\d+(?:\.\d+)?)\s*[Xx×]", row["spec"])
    return float(size[1]) if size else 0


def _parallel_matches(point, width, axis, lines):
    normal = 1 - axis
    nearby = [line for line in lines
              if line[1][axis] - line[0][axis] >= width * 5
              and line[0][axis] <= point[axis] <= line[1][axis]
              and abs(line[0][normal] - point[normal]) <= width * 3]
    for index, first in enumerate(nearby):
        for second in nearby[index + 1:]:
            start, end, _ = first
            other_start, other_end, _ = second
            offset = abs(start[normal] - other_start[normal])
            gap = min(abs(edge[0][normal] - point[normal]) for edge in (first, second))
            if (abs(offset - width) <= TOLERANCE and gap <= width * 2
                    and abs(start[axis] - other_start[axis]) <= TOLERANCE
                    and abs(end[axis] - other_end[axis]) <= TOLERANCE):
                yield first, second


def _signature(points, origin):
    return tuple(round(point[i] - origin[i], 2) for point in points for i in range(2))


def _plan_members(scope, origin, bounds, texts, lines, dimensions, schedule):
    by_layer = defaultdict(list)
    for line in lines:
        by_layer[line.get("layer", "")].append(line)
    plan_lines = [(axis, _axis_lines(layer_lines, bounds, axis))
                  for layer_lines in by_layer.values() for axis in (0, 1)]
    result = defaultdict(dict)
    owners = defaultdict(set)
    for code, row in schedule.items():
        width = _section_width(row)
        if width <= 0:
            continue
        for label in texts:
            point = _xy(label)
            if text_key(_text(label)) != code or not _in_bounds(point, bounds):
                continue
            matches = {}
            for axis, segments in plan_lines:
                for first, second in _parallel_matches(point, width, axis, segments):
                    endpoints = [[(p[i] + q[i]) / 2 for i in range(2)]
                                 for p, q in zip(first[:2], second[:2])]
                    signature = _signature(endpoints, origin)
                    matches.setdefault(signature, (axis, first, second, endpoints))
                    for edge in (first, second):
                        owners[_signature(edge[:2], origin)].add((code, signature))
            if len(matches) != 1:
                result[code][None] = None
                continue
            signature, (axis, first, second, endpoints) = next(iter(matches.items()))
            normal = 1 - axis
            length = dist(*endpoints)
            evidence = [d["handle"] for d in dimensions
                        if bounds[1] <= _xy(d)[1] <= bounds[3]
                        and scope["bounds"][0] <= _xy(d)[0] <= scope["bounds"][2]
                        and isclose(d["measurement"], length, rel_tol=0, abs_tol=TOLERANCE)
                        and abs(_xy(d)[axis] - (endpoints[0][axis] + endpoints[1][axis]) / 2)
                        < width * 2
                        and (not _text(d) or _text(d) == f"{length:.0f}")]
            member = result[code].setdefault(signature, {
                "endpoints": endpoints, "length": length,
                "lineHandles": [first[2], second[2]], "labelHandles": [],
                "dimensionHandles": evidence, "labelPositions": [],
            })
            member["labelHandles"].append(label["handle"])
            member["labelPositions"].append(((point[axis] - endpoints[0][axis]) / length,
                                             (point[normal] - endpoints[0][normal]) / width))
    for placements in owners.values():
        if len(placements) > 1:
            for code, _ in placements:
                result[code][None] = None
    return result


def _same_label_positions(member, duplicate):
    first = sorted(member["labelPositions"])
    second = sorted(duplicate["labelPositions"])
    # Annotation offsets along a bay can vary between sheets. Require the
    # same number, comparable lateral placement, and a corresponding span.
    return len(first) == len(second) and all(
        abs(along - other_along) <= 1 / 3 and abs(across - other_across) <= 0.5
        for (along, across), (other_along, other_across) in zip(first, second)
    )


def _plan_views(project, texts):
    # An automatic candidate requires two independent presentations of the
    # same named view with corresponding grids and relative title placement.
    by_handle = {e["handle"]: e for e in texts}
    selected = list(_selectable_plans(project, texts).values())
    if len(selected) != 2:
        return []
    views = []
    for scope, origin, bounds, sheet_handle, sheet_title in selected:
        if sheet_handle == scope["handle"]:
            return []
        _, grid = _plan_bounds(scope, origin, texts)
        offset = tuple(value - origin[axis] for axis, value in enumerate(_xy(by_handle[sheet_handle])))
        identity = (text_key(scope["title"]), scope.get("phase"), grid,
                    re.sub(r"[0-9]+$", "", text_key(sheet_title)))
        views.append((scope, origin, bounds, sheet_handle, offset, identity))
    a, b = views
    if a[0]["bounds"] == b[0]["bounds"] or a[5] != b[5] or dist(a[4], b[4]) > TOLERANCE:
        return []
    return [view[:5] for view in views]


def _visible_texts(entities):
    return [entity for entity in entities if entity.get("visible", True) and entity.get("points")
            and entity["type"] in {"TextEntity", "MText"} and _text(entity)]


def _selectable_plans(project, texts):
    if project.get("units") != "Millimeters":
        return {}
    by_handle = {entity["handle"]: entity for entity in texts}
    scopes = project.get("scopes", [])
    plans = defaultdict(list)
    for scope in scopes:
        if not scope.get("bounds") or not scope.get("id"):
            continue
        scope_title = scope.get("title", "")
        kind = scope.get("kind")
        # Older project scopes may lack the extractor's view classification.
        if kind is None and re.search(r"평면도|배치도", scope_title) and "상세도" not in scope_title:
            kind = "plan"
        if kind != "plan":
            continue
        frame = tuple(scope["bounds"])
        title = by_handle.get(scope.get("handle"))
        if not title or _text(title) != scope_title:
            continue
        origin = _xy(title)
        if not _in_bounds(origin, frame):
            continue
        plan = _plan_bounds(scope, origin, texts)
        if not plan:
            continue
        bounds, _ = plan
        bounds = max(frame[0], bounds[0]), bounds[1], min(frame[2], bounds[2]), bounds[3]
        if not bounds[0] <= origin[0] <= bounds[2]:
            continue
        sheets = [sheet for sheet in scopes if sheet.get("bounds") and tuple(sheet["bounds"]) == frame
                  and re.search(r"(?:평면도|배치도).*상세도", sheet.get("title", ""))]
        sheet = sheets[0] if len(sheets) == 1 else scope
        plans[bounds].append((scope, origin, bounds, sheet["handle"], sheet["title"]))
    return {view[0]["id"]: view for group in plans.values() if len(group) == 1 for view in group}


def plan_view_options(project):
    texts = _visible_texts(project.get("geometry", []))
    return [{"scopeId": scope["id"], "title": scope["title"], "handle": scope["handle"],
             "bounds": list(bounds), "sheetTitle": sheet_title}
            for scope, _, bounds, _, sheet_title in _selectable_plans(project, texts).values()]


def _candidate_views(project, texts):
    views = _plan_views(project, texts)
    scope_id = project.get("planViewOverride")
    if scope_id is None:
        return views
    selected = _selectable_plans(project, texts).get(scope_id)
    if not selected:
        return []
    if any(view[0]["id"] == scope_id for view in views):
        return [selected, *(view for view in views if view[0]["id"] != scope_id)]
    return [selected]


def member_candidates(project):
    """Return proposed meter quantities from the confirmed or matched plan."""
    if project.get("units") != "Millimeters":
        return []
    entities = [e for e in project.get("geometry", [])
                if e.get("points") and e.get("visible", True)]
    texts = _visible_texts(entities)
    lines = [e for e in entities if e["type"] == "Line" and len(e["points"]) == 2]
    dimensions = [e for e in entities if e["type"] in {"DimensionLinear", "DimensionAligned"}
                  and isinstance(e.get("measurement"), (int, float))]
    inventory = project.get("scheduleInventory")
    if inventory is None:
        inventory = schedule_inventory(project)
    entries = defaultdict(list)
    for row in inventory:
        if row.get("item"):
            entries[text_key(row["item"])].append(row)
    schedule = {code: rows[0] for code, rows in entries.items()
                if len(rows) == 1 and rows[0]["status"] == "complete"
                and text_key(rows[0]["shape"]) == "T-BAR"}
    views = _candidate_views(project, texts)
    if not views:
        return []
    scope, origin, bounds, _, _ = views[0]
    canonical = _plan_members(scope, origin, bounds, texts, lines, dimensions, schedule)
    duplicate = {}
    if len(views) == 2:
        repeat_scope, repeat_origin, repeat_bounds, _, _ = views[1]
        duplicate = _plan_members(repeat_scope, repeat_origin, repeat_bounds, texts, lines, dimensions, schedule)
    override = project.get("planViewOverride") is not None
    output = []
    for code, matches in sorted(canonical.items()):
        repeated_matches = duplicate.get(code, {})
        if None in matches:
            continue
        members = [matches[key] for key in sorted(matches)]
        repeat = []
        if matches.keys() == repeated_matches.keys():
            paired = [repeated_matches[key] for key in sorted(matches)]
            if all(_same_label_positions(first, second) for first, second in zip(members, paired)):
                repeat = paired
        if not override and not repeat:
            continue
        lengths = defaultdict(int)
        for member in members:
            lengths[round(member["length"], 3)] += 1
        formula = " + ".join(f"{number} × {length:g} mm" for length, number in sorted(lengths.items()))
        amount = round(sum(member["length"] for member in members) / 1000, 6)
        row = schedule[code]
        schedule_handles = row["occurrences"][0]["handles"]
        label_handles = [h for member in members for h in member["labelHandles"]]
        line_handles = [h for member in members for h in member["lineHandles"]]
        dimension_handles = [h for member in members for h in member["dimensionHandles"]]
        # Keep primary evidence first; repeat and schedule handles remain available separately.
        handles = list(dict.fromkeys([*label_handles, *line_handles, *dimension_handles,
                                     scope["handle"]]))
        note = ("부재표 폭과 같은 간격으로 평행하며 양 끝이 일치하는 두 선을 한 부재로 묶었습니다. "
                + ("사용자가 선택한 골조 평면도에서 집계했습니다. " if override else "")
                + ("같은 골조 평면도 반복본을 대조해 한 번만 집계했습니다. " if repeat else "")
                + "평면의 XY 투영길이입니다. 제작·발주에는 경사 및 접합부 절단길이 확인이 필요합니다.")
        output.append({
            "id": f"member-{scope['handle']}-{code.lower()}", "item": f"{code} 도면 투영길이",
            "memberCode": code, "spec": " / ".join(row[field] for field in ("material", "shape", "spec")),
            "scope": scope["title"], "scopeId": scope["id"], "quantity": amount, "unit": "m",
            "formula": f"({formula}) ÷ 1,000 = {amount:g} m", "handles": handles,
            "labelHandles": label_handles, "lineHandles": line_handles,
            "scheduleHandles": schedule_handles,
            "sheetHandles": [view[3] for view in (views if repeat else views[:1])],
            "dimensionHandles": list(dict.fromkeys(dimension_handles)),
            "repeatHandles": list(dict.fromkeys(h for member in repeat
                                                    for field in ("labelHandles", "lineHandles")
                                                    for h in member[field])),
            "endpoints": [member["endpoints"] for member in members],
            "note": note, "status": "proposed",
        })
    return output


def _post_positions(entities, texts, bounds, origin, schedule_codes):
    # The plan callouts are exploded diagonal LINE leaders with a CIRCLE
    # target. The text sits to the left and below the leader's landing.
    circles = {}
    for entity in entities:
        points = entity["points"]
        if entity["type"] != "Circle" or len(points) < 4:
            continue
        limits = [(min(p[i] for p in points), max(p[i] for p in points)) for i in range(2)]
        center = [(low + high) / 2 for low, high in limits]
        radius = (limits[0][1] - limits[0][0]) / 2
        if radius > 0 and _in_bounds(center, bounds):
            circles[(entity.get("layer"), *[round(value, 2) for value in center])] = (center, radius, entity["handle"])
    leaders = []
    for entity in entities:
        points = entity["points"]
        if (entity["type"] != "Line" or len(points) != 2
                or not all(_in_bounds(p, bounds) for p in points)):
            continue
        p, q = (point[:2] for point in points)
        if any(abs(p[i] - q[i]) <= TOLERANCE for i in range(2)):
            continue
        for target, landing in ((p, q), (q, p)):
            marker = circles.get((entity.get("layer"), *[round(value, 2) for value in target]))
            if marker:
                leaders.append((landing, marker, entity["handle"]))
    result = defaultdict(dict)
    for label in texts:
        label_text = text_key(_text(label))
        suffix = re.fullmatch(r"([A-Z0-9-]+)지주", label_text)
        code = f"지주{suffix[1]}" if suffix else label_text
        x, y = _xy(label)
        if code not in schedule_codes or not _in_bounds((x, y), bounds):
            continue
        candidates = [(marker, handle) for (lx, ly), marker, handle in leaders
                      if 10 * marker[1] <= lx - x <= 18 * marker[1]
                      and 2 * marker[1] <= ly - y <= 3.5 * marker[1]]
        if len(candidates) != 1:
            result[code][None] = []
            continue
        (center, _, circle), leader = candidates[0]
        key = tuple(round(value - origin[i], 2) for i, value in enumerate(center))
        result[code].setdefault(key, []).extend((label["handle"], leader, circle))
    owners = defaultdict(set)
    for code, positions in result.items():
        for key in positions:
            if key is not None:
                owners[key].add(code)
    for codes in owners.values():
        if len(codes) > 1:
            for code in codes:
                result[code][None] = []
    return result


def _angle_positions(texts, lines, bounds, origin, schedule):
    result = defaultdict(dict)
    units = defaultdict(set)
    by_layer = defaultdict(list)
    for line in lines:
        by_layer[line.get("layer")].append(line)
    segments = [(axis, _axis_lines(group, bounds, axis)) for group in by_layer.values() for axis in (0, 1)]
    for code, row in schedule.items():
        if text_key(row["shape"]) != "L-BAR":
            continue
        width = _section_width(row)
        if width <= 0:
            continue
        for label in texts:
            point = _xy(label)
            if text_key(_text(label)) != code or not _in_bounds(point, bounds):
                continue
            candidates = []
            for axis, edges in segments:
                normal = 1 - axis
                near = [edge for edge in edges if edge[0][axis] <= point[axis] <= edge[1][axis]
                        and dist(*edge[:2]) >= width * 5 and abs(edge[0][normal] - point[normal]) <= width * 3]
                for index, first in enumerate(near):
                    for second in near[index + 1:]:
                        if abs(abs(first[0][normal] - second[0][normal]) - width) > TOLERANCE:
                            continue
                        if all(abs(first[k][axis] - second[k][axis]) <= TOLERANCE for k in (0, 1)):
                            inner, outer = sorted((first, second), key=lambda e: e[0][normal])
                            candidates.append((inner, outer, "개소"))
                        else:
                            inner, outer = sorted((first, second), key=lambda e: dist(*e[:2]))
                            if (outer[0][axis] <= inner[0][axis] + TOLERANCE
                                    and outer[1][axis] >= inner[1][axis] - TOLERANCE
                                    and dist(*outer[:2]) >= 2 * dist(*inner[:2])):
                                candidates.append((inner, outer, "구간"))
            if len(candidates) != 1:
                result[code][None] = []
                continue
            inner, outer, unit = candidates[0]
            units[code].add(unit)
            key = _signature(inner[:2], origin)
            result[code].setdefault(key, []).extend((label["handle"], inner[2], outer[2]))
    owners = defaultdict(set)
    for code, positions in result.items():
        for key in positions:
            if key is not None:
                owners[key].add(code)
    for codes in owners.values():
        if len(codes) > 1:
            for code in codes:
                result[code][None] = []
    for code in units:
        if len(units[code]) != 1:
            result[code][None] = []
    return result, {code: next(iter(values)) for code, values in units.items() if len(values) == 1}


def position_candidates(project):
    """Return plan positions and spans, separate from length."""
    if project.get("units") != "Millimeters":
        return []
    entities = [e for e in project.get("geometry", []) if e.get("points") and e.get("visible", True)]
    texts = _visible_texts(entities)
    lines = [e for e in entities if e["type"] == "Line" and len(e["points"]) == 2]
    views = _candidate_views(project, texts)
    if not views:
        return []
    inventory = project.get("scheduleInventory")
    if inventory is None:
        inventory = schedule_inventory(project)
    complete = {text_key(row["item"]): row for row in inventory if row["status"] == "complete"}
    evidence = []
    classifications = []
    codes = {text_key(row["item"]) for row in inventory if row.get("item")}
    for _, origin, bounds, _, _ in views:
        angle_positions, units = _angle_positions(texts, lines, bounds, origin, complete)
        callout_bounds = bounds[0], origin[1], bounds[2], bounds[3]
        post_positions = _post_positions(entities, texts, callout_bounds, origin, codes - angle_positions.keys())
        classifications.append(units)
        evidence.append({**angle_positions, **post_positions})
    primary = evidence[0]
    repeated = evidence[1] if len(evidence) == 2 else {}
    scope = views[0][0]
    override = project.get("planViewOverride") is not None
    output = []
    for code, positions in sorted(primary.items()):
        if not positions or None in positions:
            continue
        repeat = repeated.get(code, {})
        if positions.keys() != repeat.keys():
            repeat = {}
        unit = classifications[0].get(code, "개소")
        if len(classifications) > 1 and classifications[1].get(code, "개소") != unit:
            repeat = {}
        if not override and not repeat:
            continue
        rows = [row for row in inventory if text_key(row["item"]) == code]
        if not rows:
            continue
        schedule_handles = list(dict.fromkeys(handle for row in rows for occurrence in row["occurrences"]
                                              for handle in occurrence["handles"] if handle))
        spec = (" / ".join(complete[code][key] for key in ("material", "shape", "spec"))
                if code in complete else "규격 대조 필요")
        count = len(positions)
        note = ("표기와 부재표 폭에 맞는 외곽선을 대조했습니다." if code in classifications[0] else
                "부재 표기와 지시선의 원 중심을 기준으로 위치를 구분했습니다.")
        if override:
            note += " 사용자가 선택한 골조 평면도에서 집계했습니다."
        if repeat:
            note += " 골조 평면도 두 장의 일치 위치를 한 번씩 집계했습니다."
        note += " 제작 절단과 발주 수량은 별도 확인이 필요합니다."
        if code not in complete:
            note += " 부재표에 상이한 규격이 있어 적용 규격을 대조해야 합니다."
        code_token = re.compile(r"(?<![A-Z0-9])" + re.escape(code) + r"(?![A-Z0-9])", re.I)
        details = [detail for detail in project["scopes"]
                   if detail.get("kind") in {"section", "detail", "elevation"}
                   and code_token.search(detail.get("title", "")) and detail.get("bounds") and detail.get("handle")]
        output.append({
            "id": f"position-{scope['handle']}-{code.lower()}",
            "item": f"{code} 배치 {unit}", "memberCode": code,
            "quantityKind": "plan-position", "spec": spec, "scope": scope["title"],
            "scopeId": scope["id"], "quantity": count, "unit": unit, "status": "proposed",
            "formula": f"중복 없는 배치 = {count} {unit}",
            "handles": list(dict.fromkeys(h for handles in positions.values() for h in handles)),
            "repeatHandles": list(dict.fromkeys(h for handles in repeat.values() for h in handles)),
            "scheduleHandles": schedule_handles, "sheetHandles": [view[3] for view in (views if repeat else views[:1])],
            "fabricationReferences": [{"title": detail["title"], "handle": detail["handle"]}
                                      for detail in details],
            "note": note,
        })
    return output
