"""Extract narrow, explicitly stated work quantities from DWG notes."""

import math
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal


ITEM = r"[가-힣A-Za-z0-9 ·-]{1,40}?"
COUNT = r"[1-9][0-9]{0,4}"
AREA = r"(?:[1-9][0-9]{0,8}(?:\.[0-9]{1,6})?|0\.[0-9]{1,6})"
LOCATIONS = re.compile(rf"(?P<item>{ITEM}\s+설치)\s*\(\s*(?:지정\s*,\s*)?(?P<n>{COUNT})\s*개소\s*\)")
STEPS = re.compile(
    rf"(?:(?P<thickness>THK\s*[0-9]+)\s+)?(?P<item>{ITEM}\s+설치)\s*"
    rf"\(\s*(?P<n>{COUNT})\s*단\s*\)(?:\s*\((?P<finish>[^()\n]{{1,50}})\))?"
)
SECTION_AREA = re.compile(
    rf"(?P<item>{ITEM}\s+단면\s*면적)\s*:\s*(?P<n>{AREA})\s*m2\s*\(\s*CAD\s*측정\s*\)", re.I
)
UNNAMED_AREA = re.compile(rf"(?:캐드|CAD)\s*면적\s*:?\s*(?P<n>{AREA})\s*m2", re.I)


def _text_objects(project):
    return {
        obj["handle"]: obj for obj in project.get("geometry", project.get("entities", ()))
        if obj.get("visible") is not False and obj.get("text") and obj.get("points") and obj.get("handle")
    }


def _scope(note, scopes, text_objects, kind, phase=None):
    x, y = note["points"][0][:2]
    matches = []
    for scope in scopes:
        if scope.get("kind") != kind or (phase and scope.get("phase") != phase):
            continue
        title = text_objects.get(scope.get("handle"))
        if not title or not scope.get("bounds"):
            continue
        left, bottom, right, top = scope["bounds"]
        if left <= x <= right and bottom <= y <= top:
            distance = math.dist((x, y), title["points"][0][:2])
            matches.append(((right-left)*(top-bottom), distance, scope["handle"], scope))
    return min(matches)[-1] if matches else None


def _adjacent_boundary(note, text_objects, scopes):
    x, y = note["points"][0][:2]
    height = note.get("textHeight") or 0
    if height <= 0:
        return None
    frames = [s["bounds"] for s in scopes if s.get("bounds")
              and s["bounds"][0] <= x <= s["bounds"][2] and s["bounds"][1] <= y <= s["bounds"][3]]
    if not frames:
        return None
    left,bottom,right,top = min(frames,key=lambda b:(b[2]-b[0])*(b[3]-b[1]))
    candidates = []
    for obj in text_objects.values():
        if obj.get("layer") != note.get("layer") or "경계선" not in obj["text"]:
            continue
        px, py = obj["points"][0][:2]
        if left <= px <= right and bottom <= py <= top and 0 < py-y <= 3*height and abs(x-px) <= (py-y)*0.05:
            candidates.append((py-y, obj["handle"], obj))
    return candidates[0][-1] if len(candidates) == 1 else None


def _classify(project):
    text_objects = _text_objects(project)
    scopes = project.get("scopes", ())
    groups = defaultdict(list)
    for handle, obj in sorted(text_objects.items()):
        source = obj["text"].strip()
        text = unicodedata.normalize("NFKC", source)
        for rule, pattern, unit in (
            ("location", LOCATIONS, "개소"),
            ("steps", STEPS, "단"),
            ("section", SECTION_AREA, "m²"),
            ("unnamed", UNNAMED_AREA, "m²"),
        ):
            match = pattern.fullmatch(text)
            if not match:
                continue
            values = match.groupdict()
            precise = Decimal(values["n"])
            if not precise:
                continue
            item = " ".join(values.get("item", "CAD 면적").split())
            quantity = int(precise) if unit != "m²" else float(precise)
            scope = None
            handles = [handle]
            if rule == "section":
                scope = _scope(obj, scopes, text_objects, "section")
            if rule == "steps":
                scope = _scope(obj, scopes, text_objects, "plan", "after")
            if scope:
                handles.append(scope["handle"])
            boundary = _adjacent_boundary(obj, text_objects, scopes) if rule == "unnamed" else None
            if boundary:
                handles.append(boundary["handle"])
            spec = " · ".join(value.strip() for key in ("thickness", "finish") if (value := values.get(key)))
            groups[rule, item].append(dict(handle=handle, handles=handles, sourceText=source,
                                           quantity=quantity, exact=values["n"], unit=unit,
                                           scope=scope, spec=spec, boundary=boundary))
            break
    return groups


def _is_reviewable(rule, evidence):
    return rule in {"steps", "section"} and len(evidence) == 1 and evidence[0]["scope"]


def explicit_material_rows(project):
    rows = []
    for (rule, item), evidence in _classify(project).items():
        if not _is_reviewable(rule, evidence):
            continue
        note = evidence[0]
        scope = note["scope"]
        if rule == "section":
            spec = "도면 표기 단면면적"
            basis = "도면에 적힌 단면 측정값입니다. 공사 내역 면적에 적용할 범위를 확인하세요."
        else:
            spec = note["spec"] or "도면 표기 설치 단수"
            basis = "도면에 명시된 설치 단수입니다. 부재 개수로 환산하려면 단별 구성을 확인하세요."
        rows.append(dict(id="note-"+note["handle"], item=item, spec=spec,
                         scope=scope["title"], scopeId=scope["id"], status="proposed",
                         quantity=note["quantity"], unit=note["unit"], handles=note["handles"],
                         formula=f'{note["exact"]} {note["unit"]} (원문 수량)',
                         note=f'원문 «{note["sourceText"]}». {basis}'))
    return rows


def explicit_material_pending_items(project):
    pending = []
    for (rule, item), evidence in _classify(project).items():
        if _is_reviewable(rule, evidence):
            continue
        mentions = " / ".join(f'«{note["sourceText"]}»' for note in evidence)
        if rule == "unnamed":
            reason = "면적이 적용되는 개별 공종과 경계를 확인해야 합니다."
            boundaries = [note["boundary"]["text"].strip() for note in evidence if note["boundary"]]
            if boundaries:
                related = " / ".join(f"«{boundary}»" for boundary in dict.fromkeys(boundaries))
                reason = f"인접 경계 주기 {related}. {reason}"
        elif len(evidence) > 1:
            reason = "주기별 적용 위치와 중복 여부를 확인해야 합니다."
        else:
            reason = "수량 주기의 적용 위치와 범위를 확인해야 합니다."
        handles = list(dict.fromkeys(handle for note in evidence for handle in note["handles"]))
        pending.append(dict(item=item, scope="도면 주기", reason=f"{mentions}. {reason}", handles=handles,
                            occurrences=[{key: note[key] for key in ("sourceText", "quantity", "unit", "handles")}
                                         for note in evidence]))
    return pending
