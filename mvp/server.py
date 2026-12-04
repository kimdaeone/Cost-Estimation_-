"""Local DWG takeoff service. Start with: python server.py [--port 8765]."""
import argparse
import hashlib
import io
import json
import math
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from decimal import Decimal, InvalidOperation, localcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from estimate_catalog import comparison_inputs, validate_links, save_assembly, price_update
from estimate import CATEGORIES, estimate_summary, estimate_workbook
from explicit_materials import explicit_material_pending_items, explicit_material_rows
from member_takeoff import member_candidates, plan_view_options, position_candidates
from quantity_reference import compare, load_reference, preview, select_rows
from review_workbook import review_workbook
from schedule_inventory import schedule_inventory

ROOT = Path(__file__).resolve().parent
WWW = ROOT / "www"
UPLOAD_LIMIT = 128 * 1024 * 1024
PROJECT_ROUTE = re.compile(r"/api/projects/([0-9a-f]{32})(?:/(review|json|excel|coverage|count|area|length|scope|plan-view|quantity|unit-price|estimate|reference-preview|reference-import|reference-link))?\Z")
STATUSES = {"proposed", "approved", "rejected"}
METERS_PER_UNIT = {"mm": 0.001, "cm": 0.01, "m": 1, "in": 0.0254, "ft": 0.3048}
EXTRACTION_VERSION = 4
RELEASE_VERSION = os.environ.get("TAKEOFF_RELEASE_VERSION", "dev")


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def encode_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def encode_project(project):
    data = {**project, "estimate": estimate_summary(project)}
    groups = {}
    trades = {}
    amounts = {entry["rowId"]: entry["amount"] for entry in data["estimate"]["rows"]}
    for row in project["rows"]:
        if row["status"] != "approved" or row.get("quantity") is None:
            continue
        key = (row.get("trade") or "", row["item"], row.get("spec") or "", row["unit"])
        groups[key] = groups.get(key, Decimal(0)) + Decimal(str(row["quantity"]))
        trade = trades.setdefault(key[0], {"rows": 0, "priced": 0, "amount": 0})
        trade["rows"] += 1
        amount = amounts.get(row["id"])
        if amount is not None:
            trade["priced"] += 1
            trade["amount"] += amount
    data["quantityTotals"] = [dict(trade=trade, item=item, spec=spec, unit=unit, quantity=float(quantity))
                              for (trade, item, spec, unit), quantity in groups.items()]
    data["tradeAmounts"] = [dict(trade=trade, **values) for trade, values in trades.items()]
    if project.get("reference"):
        data["reference"] = {**project["reference"], "rows": compare(project["reference"], project["rows"])}
    return encode_json(data)


def checked_text(value, label, required=False):
    if (not isinstance(value, str) or len(value) > 500 or (required and not value.strip())
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value)):
        raise RequestError(400, f"{label} 입력을 확인하세요. 최대 500자입니다.")
    return value.strip()


def checked_number(value, label, maximum, places=6, minimum=0):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise RequestError(400, f"{label}에 {minimum:g}~{maximum:g} 범위의 숫자를 입력하세요.")
    if Decimal(str(value)).as_tuple().exponent < -places:
        raise RequestError(400, f"{label}의 소수점 아래는 {places}자리까지 입력하세요.")
    return value


def resource_inputs(payload):
    if not isinstance(payload, list) or len(payload) > 100:
        raise RequestError(400, "산출 행 하나에 자원을 100개까지 입력할 수 있습니다.")
    resources = []
    for entry in payload:
        if not isinstance(entry, dict):
            raise RequestError(400, "자원 입력을 확인하세요.")
        category = entry.get("category")
        if not isinstance(category, str) or category not in CATEGORIES:
            raise RequestError(400, "재료, 노무, 경비 중 하나를 선택하세요.")
        name = checked_text(entry.get("name"), "자원명", required=True)
        unit = checked_text(entry.get("unit"), "자원 단위", required=True)
        usage = checked_number(entry.get("usage"), "소요량", 1e9)
        price, quote_amount, quote_quantity = (entry.get(key) for key in ("unitPrice", "quoteAmount", "quoteQuantity"))
        quoted = quote_amount is not None or quote_quantity is not None
        if price is not None and quoted:
            raise RequestError(400, "직접 단가와 견적 환산 중 하나를 입력하세요.")
        if price is not None:
            price = checked_number(price, "자원 단가", 1e12)
        if quoted:
            quote_amount = checked_number(quote_amount, "견적 금액", 1e12)
            quote_quantity = checked_number(quote_quantity, "견적 수량", 1e9, minimum=0.000001)
        source = checked_text(entry.get("priceSource", ""), "단가 출처", required=price is not None or quoted)
        extra = comparison_inputs(entry, checked_text, checked_number, RequestError)
        if "catalogId" in entry:
            extra["catalogId"] = checked_text(entry["catalogId"], "공통 자원 ID", required=True)
        resources.append({"category": category, "name": name, "unit": unit, "usage": usage,
                          "unitPrice": price, "priceSource": source, "quoteAmount": quote_amount,
                          "quoteQuantity": quote_quantity, **extra})
    return resources


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_bytes(encode_json(value))
    for attempt in range(6):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.025 * (2 ** attempt))


def build_extractor():
    projects = list((ROOT / "Extractor").glob("*.csproj"))
    if len(projects) != 1:
        raise RuntimeError("Extractor 폴더의 .NET 프로젝트를 찾을 수 없습니다.")
    project = projects[0]
    subprocess.run(["dotnet", "build", str(project), "-c", "Release", "--nologo"], check=True)
    dlls = list((project.parent / "bin" / "Release").glob("*/" + project.stem + ".dll"))
    if len(dlls) != 1:
        raise RuntimeError("DWG 추출 실행 파일을 확인하세요.")
    return dlls[0]


def extractor_command(path):
    return [str(path)] if path.suffix.lower() == ".exe" else ["dotnet", str(path)]


class Projects:
    def __init__(self, folder, extractor):
        self.folder = folder
        self.extractor = extractor
        folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.extract_slots = threading.BoundedSemaphore(1)

    def create(self, filename, raw):
        if not self.extract_slots.acquire(blocking=False):
            raise RequestError(409, "다른 도면을 읽는 중입니다. 잠시 후 다시 시도하세요.")
        project_id = uuid.uuid4().hex
        try:
            with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
                tmp = Path(tmp)
                dwg = tmp / "source.dwg"
                dwg.write_bytes(raw)
                extracted = tmp / "extracted.json"
                try:
                    run = subprocess.run([*extractor_command(self.extractor), str(dwg), str(extracted)],
                                         cwd=tmp, capture_output=True, timeout=180,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                except subprocess.TimeoutExpired:
                    raise RequestError(422, "도면을 읽는 시간이 초과됐습니다. 도면을 확인한 후 다시 시도하세요.")
                if run.returncode or not extracted.is_file():
                    print(run.stderr.decode("utf-8", errors="replace")[-2000:], file=sys.stderr)
                    raise RequestError(422, "DWG를 읽을 수 없습니다. 원본 파일과 DWG 버전을 확인하세요.")
                project = json.loads(extracted.read_text(encoding="utf-8-sig"))
                source = project["source"]
                source.update(fileName=filename, sha256=hashlib.sha256(raw).hexdigest())
                project.update(id=project_id, name=filename, units=source["units"], createdWithVersion=RELEASE_VERSION,
                               geometry=project.pop("entities"), extractionVersion=EXTRACTION_VERSION)
                project["scheduleInventory"] = schedule_inventory(project)
                project["rows"].extend(member_candidates(project))
                project["rows"].extend(position_candidates(project))
                project["rows"].extend(explicit_material_rows(project))
                add_explicit_pending(project)
                project["planViewOptions"] = plan_view_options(project)
                project["planViewOverride"] = None
                for row in project["rows"]:
                    row["status"] = "proposed"
                write_json(tmp / "project.json", project)
                # Stage both files in a single directory and publish them atomically.
                ready = tmp / "ready"
                ready.mkdir()
                dwg.replace(ready / "source.dwg")
                (tmp / "project.json").replace(ready / "project.json")
                ready.replace(self.folder / project_id)
                return project
        finally:
            self.extract_slots.release()

    def get(self, project_id):
        with self.lock:
            project, _ = self._load(project_id)
            return project

    def _load(self, project_id):
        path = self.folder / project_id / "project.json"
        if not path.is_file():
            raise RequestError(404, "저장된 도면을 찾을 수 없습니다.")
        project = json.loads(path.read_bytes())
        if "scheduleInventory" not in project:
            project["scheduleInventory"] = schedule_inventory(project)
        if project.get("extractionVersion", 1) < EXTRACTION_VERSION:
            add_explicit_pending(project)
            project.setdefault("warnings", []).append("최신 산출 후보를 확인하려면 원본 DWG를 다시 여세요. 기존 검토 기록은 이 도면에 보관됩니다.")
        review_path = path.with_name("review.json")
        state = {"rows": project["rows"], "planViewOverride": None, "planRowsByView": {}}
        if review_path.is_file():
            saved = json.loads(review_path.read_bytes())
            # Earlier projects store a list of reviewed rows at this path.
            state.update({"rows": saved} if isinstance(saved, list) else saved)
        project["reference"] = state.get("reference")
        project["assemblies"] = state.setdefault("assemblies", [])
        project["rows"] = state["rows"]
        project["planViewOverride"] = state["planViewOverride"]
        if "planViewOptions" not in project:
            project["planViewOptions"] = plan_view_options(project)
        return project, state

    def _save_review(self, project_id, state):
        write_json(self.folder / project_id / "review.json", state)

    def set_reference(self, pid, reference):
        with self.lock:
            project, state = self._load(pid)
            previous_id = (state.get("reference") or {}).get("id")
            if previous_id != reference["mapping"].pop("previousId", None):
                raise RequestError(409, "기준 산출서가 변경됐습니다. 화면을 다시 열어 확인하세요.")
            reference["id"] = uuid.uuid4().hex
            state["reference"] = project["reference"] = reference
            self._save_review(pid, state)
            return project

    def link_reference(self, pid, payload):
        with self.lock:
            project, state = self._load(pid)
            ref = state.get("reference")
            if not ref or not isinstance(payload, dict) or ref.get("id") != payload.get("id"):
                raise RequestError(409, "현재 대조표를 다시 열어 주세요.")
            cell, row_id = payload.get("cell"), payload.get("rowId")
            if not any(r["cell"] == cell for r in ref["rows"]):
                raise RequestError(400, "원본 수량 셀을 확인하세요.")
            if row_id is None:
                ref["links"].pop(cell, None)
            elif any(r["id"] == row_id for r in project["rows"]):
                ref["links"][cell] = row_id
            else:
                raise RequestError(400, "연결할 도면 행을 확인하세요.")
            self._save_review(pid, state)
            return project

    def select_plan_view(self, project_id, payload):
        if not isinstance(payload, dict) or "scopeId" not in payload:
            raise RequestError(400, "사용할 골조 평면도를 지정하세요.")
        scope_id = payload["scopeId"]
        if scope_id is not None and (not isinstance(scope_id, str) or not scope_id):
            raise RequestError(400, "골조 평면도 식별자를 확인하세요.")
        with self.lock:
            project, state = self._load(project_id)
            if scope_id is not None and not any(option["scopeId"] == scope_id
                                                for option in project["planViewOptions"]):
                raise RequestError(422, "이 도면에서 선택할 수 있는 골조 평면도가 아닙니다.")
            previous = state["planViewOverride"]
            if scope_id == previous:
                return project
            # Keep reviews associated with their original drawing evidence.
            def plan_row(row):
                return row.get("memberCode") and row["id"].startswith(("member-", "position-"))

            saved_rows = state["planRowsByView"]
            saved_rows[previous or "auto"] = [row for row in project["rows"] if plan_row(row)]
            project["planViewOverride"] = scope_id
            candidates = saved_rows.pop(scope_id or "auto", None)
            if candidates is None:
                candidates = member_candidates(project) + position_candidates(project)
            rows = []
            inserted = False
            for row in project["rows"]:
                if plan_row(row):
                    if not inserted:
                        rows.extend(candidates)
                        inserted = True
                else:
                    rows.append(row)
            if not inserted:
                rows.extend(candidates)
            project["rows"] = rows
            for row in candidates:
                if row["status"] != "rejected":
                    self.check_length_overlap(project, row)
            state.update(rows=rows, planViewOverride=scope_id)
            self._save_review(project_id, state)
            return project

    def review(self, project_id, row_id, status):
        with self.lock:
            project, state = self._load(project_id)
            row = next((r for r in project["rows"] if r["id"] == row_id), None)
            if row is None:
                raise RequestError(404, "검토할 산출 행을 찾을 수 없습니다.")
            if status == "approved":
                quantity = row.get("quantity")
                if not row.get("handles") or type(quantity) not in (int, float) or not math.isfinite(quantity):
                    raise RequestError(422, "수량과 근거 객체를 확인해야 승인할 수 있습니다.")
            if status != "rejected":
                self.check_length_overlap(project, row)
                self.check_boundary_overlap(project, row)
            if status == "approved" and row["status"] != "approved":
                row["lastApprovalVersion"] = RELEASE_VERSION
            row["status"] = status
            self._save_review(project_id, state)
            return project

    def correct_scope(self, project_id, payload):
        if not isinstance(payload, dict):
            raise RequestError(400, "산출 범위를 입력하세요.")
        scope = payload.get("scope")
        if not isinstance(scope, str) or not 0 < len(scope.strip()) <= 500:
            raise RequestError(400, "산출 범위를 1~500자로 입력하세요.")
        scope = scope.strip()
        with self.lock:
            project, state = self._load(project_id)
            row = next((r for r in project["rows"] if r["id"] == payload.get("rowId")), None)
            if row is None:
                raise RequestError(404, "검토할 산출 행을 찾을 수 없습니다.")
            if scope != row["scope"]:
                if row.get("method") != "straight-length":
                    self.check_overlap(project, row.get("method"), row["item"], scope, set(row["handles"]), row["id"])
                self.check_length_overlap(project, row)
                self.check_boundary_overlap(project, {**row, "scope": scope})
                row["scope"], row["status"] = scope, "proposed"
                self._save_review(project_id, state)
            return project

    @staticmethod
    def edit_row(project, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("rowId"), str):
            raise RequestError(400, "수정할 산출 행을 확인하세요.")
        row = next((row for row in project["rows"] if row["id"] == payload["rowId"]), None)
        if row is None:
            raise RequestError(404, "수정할 산출 행을 찾을 수 없습니다.")
        return row

    def update_quantity(self, project_id, payload):
        with self.lock:
            project, state = self._load(project_id)
            row = self.edit_row(project, payload)
            changes = {key: checked_text(payload[key], label, required=key != "spec")
                       for key, label in (("item", "품목"), ("scope", "범위"), ("spec", "규격")) if key in payload}
            if "trade" in payload:
                trade = checked_text(payload["trade"], "공종")
                if trade != (row.get("trade") or ""):
                    changes["trade"] = trade
            if "quantity" in payload:
                quantity = payload["quantity"]
                if type(quantity) is bool or quantity != row.get("quantity"):
                    quantity = checked_number(quantity, "수량", 1e12, places=12)
                    reason = checked_text(payload.get("reason"), "수량 변경 사유", required=True)
                    changes.update(quantity=quantity, quantityOverrideReason=reason,
                                   originalQuantity=row.get("originalQuantity", row.get("quantity")))
            if any(row.get(key) != value for key, value in changes.items()):
                edited = {**row, **changes, "status": "proposed"}
                if edited.get("method") != "straight-length":
                    self.check_overlap(project, edited.get("method"), edited["item"], edited["scope"],
                                       set(edited["handles"]), edited["id"])
                self.check_length_overlap(project, edited)
                self.check_boundary_overlap(project, edited)
                row.update(edited)
                self._save_review(project_id, state)
            return project

    def update_unit_price(self, project_id, payload):
        with self.lock:
            project, state = self._load(project_id)
            row = self.edit_row(project, payload)
            operation = payload.get("operation", "save")
            if operation == "saveAssembly":
                save_assembly(project, row, checked_text(payload.get("name"), "구성 이름", required=True), RequestError)
                self._save_review(project_id, state)
                return project
            if operation in ("previewPrice", "applyPrice"):
                price_update(project, row, payload, RequestError)
                if operation == "applyPrice":
                    self._save_review(project_id, state)
                return project
            if operation != "save":
                raise RequestError(400, "단가 작업을 확인하세요.")
            if "previousResources" in payload and row.get("resources", []) != payload["previousResources"]:
                raise RequestError(409, "다른 곳에서 자원을 변경했습니다. 다시 열어 확인하세요.")
            resources = resource_inputs(payload.get("resources"))
            validate_links(project, resources, RequestError)
            if resources != row.get("resources", []):
                row["resources"] = resources
                self._save_review(project_id, state)
            return project

    @staticmethod
    def check_overlap(project, method, item, scope, handles, skip_id=None):
        for row in project["rows"]:
            if (row["id"] != skip_id and row.get("method") == method and row["item"] == item
                    and row["scope"] == scope and handles.intersection(row["handles"])):
                raise RequestError(409, "같은 품목과 범위에서 이미 선택한 객체가 있습니다.")

    @staticmethod
    def check_length_overlap(project, candidate):
        lines = set(candidate.get("lineHandles", []))
        if not lines:
            return
        manual = candidate.get("method") == "straight-length"
        for row in project["rows"]:
            if row["id"] == candidate["id"] or row["status"] == "rejected" or not row.get("lineHandles"):
                continue
            if manual:
                overlaps = lines.intersection(row["lineHandles"] + row.get("repeatHandles", []))
            elif row.get("method") == "straight-length":
                overlaps = set(row["lineHandles"]).intersection(lines.union(candidate.get("repeatHandles", [])))
            else:
                continue
            if overlaps:
                raise RequestError(409, "같은 직선이 다른 길이 산출에 포함됐습니다. 중복을 확인하고 사용할 행을 선택하세요.")

    def add_measurement(self, project_id, payload, action):
        if not isinstance(payload, dict):
            raise RequestError(400, "산출 항목을 확인하세요.")
        fields = {}
        for key in ("item", "scope", "spec"):
            value = payload.get(key, "")
            if not isinstance(value, str) or len(value) > 500:
                raise RequestError(400, "품목, 범위, 규격은 각각 500자까지 입력할 수 있습니다.")
            fields[key] = value.strip()
        if not fields["item"] or not fields["scope"]:
            raise RequestError(400, "품목과 산출 범위를 입력하세요.")
        handles = payload.get("handles")
        if not isinstance(handles, list) or not handles or not all(isinstance(h, str) and h for h in handles):
            raise RequestError(400, "산출할 원본 객체를 선택하세요.")
        chosen = set(handles)
        if len(chosen) != len(handles):
            raise RequestError(400, "같은 객체가 두 번 선택됐습니다.")
        with self.lock:
            project, state = self._load(project_id)
            known = {entity["handle"]: entity for entity in project["geometry"]}
            if chosen - known.keys():
                raise RequestError(422, "이 도면에 없는 객체가 포함됐습니다.")
            if action == "area" and payload.get("measurementMode") == "boundary":
                measurement = boundary_area(payload, [known[handle] for handle in handles], self.extractor)
            elif action == "area":
                measurement = rectangular_area(payload)
            elif action == "length":
                measurement = straight_length(payload, [known[handle] for handle in handles])
            else:
                measurement = dict(method="manual-count", quantity=len(handles), unit="개",
                                   formula=f"선택 객체 {len(handles)}개 × 1",
                                   note="선택한 객체 하나를 실제 부재 한 개로 계산합니다.")
            if action != "length":
                self.check_overlap(project, measurement["method"], fields["item"], fields["scope"], chosen)
            row = dict(fields, **measurement, id=uuid.uuid4().hex, handles=handles, status="proposed")
            self.check_length_overlap(project, row)
            self.check_boundary_overlap(project, row)
            project["rows"].append(row)
            self._save_review(project_id, state)
            return project

    @staticmethod
    def check_boundary_overlap(project, candidate):
        if candidate.get("method") != "boundary-area":
            return
        for row in project["rows"]:
            if (row["id"] != candidate["id"] and row.get("method") == "boundary-area"
                    and row["boundaryKey"] == candidate["boundaryKey"] and row["boundaryZ"] == candidate["boundaryZ"]
                    and (row["item"], row["scope"]) == (candidate["item"], candidate["scope"])):
                raise RequestError(409, "같은 품목과 범위에 이 면적이 이미 있습니다. 기존 산출 행을 확인하세요.")


def add_explicit_pending(project):
    pending = project.setdefault("pendingItems", [])
    def key(entry):
        origins = [o["handles"][0] for o in entry.get("occurrences", []) if o.get("handles")]
        return entry["item"], frozenset(origins or entry["handles"])
    existing = {key(entry) for entry in pending}
    for entry in explicit_material_pending_items(project):
        if key(entry) not in existing:
            pending.append(entry)
            existing.add(key(entry))


def rectangular_area(payload):
    if payload.get("planeConfirmed") is not True:
        raise RequestError(422, "판의 실제 면에서 잰 폭과 길이를 확인하세요.")
    dimensions = []
    for key in ("widthMm", "lengthMm"):
        try:
            value = Decimal(str(payload.get(key)))
            if not value.is_finite() or value <= 0 or value.adjusted() > 9 or value.as_tuple().exponent < -6:
                raise ValueError()
        except (InvalidOperation, ValueError):
            raise RequestError(422, "폭과 길이는 양수로 입력하세요. mm 단위로 소수 여섯 자리까지 지원합니다.")
        dimensions.append(value)
    count = payload.get("count")
    if type(count) is not int or not 1 <= count <= 1_000_000:
        raise RequestError(422, "판 수는 1~1,000,000 사이의 정수로 입력하세요.")
    width, length = dimensions
    with localcontext() as context:
        context.prec = 48
        area = width * length * count / Decimal(1_000_000)
    # Keep the exact decimal result in JSON alongside the numeric Excel/display value.
    exact = format(area, "f")
    return dict(method="rectangular-area", unit="m²", quantity=float(area), exactQuantity=exact,
                widthMm=format(width, "f"), lengthMm=format(length, "f"), count=count, planeConfirmed=True,
                formula=f"{width:f} mm × {length:f} mm × {count}장 ÷ 1,000,000 = {exact} m²",
                note="사용자가 확인한 직사각형 판의 실제 면 치수와 판 수를 적용했습니다.")


def boundary_area(payload, entities, extractor):
    if payload.get("planeConfirmed") is not True:
        raise RequestError(422, "도면의 경계가 실제 시공면을 나타내는지 확인하세요.")
    view = checked_text(payload.get("view"), "측정면", required=True)
    unit = payload.get("drawingUnit")
    if not isinstance(unit, str) or unit not in METERS_PER_UNIT:
        raise RequestError(422, "모형 공간에서 확인한 도면 단위를 선택하세요.")
    if any(entity.get("boundaryElevation") is None for entity in entities):
        raise RequestError(422, "수평 직선 또는 직선으로 닫힌 경계를 선택하세요. 이전 도면은 원본 DWG를 다시 여세요.")
    try:
        result = subprocess.run([*extractor_command(extractor), "boundary-area"], input=encode_json(entities),
                                capture_output=True, timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RequestError(422, "경계 확인 시간이 초과됐습니다. 한 면의 경계만 선택하세요.")
    if result.returncode:
        raise RequestError(422, "선택한 경계를 읽을 수 없습니다.")
    measured = json.loads(result.stdout)
    if "error" in measured:
        raise RequestError(422, measured["error"])
    factor = Decimal(str(METERS_PER_UNIT[unit]))
    area = Decimal(str(measured["area"])) * factor ** 2
    if not math.isfinite(float(area)) or float(area) <= 0:
        raise RequestError(422, "경계 면적의 계산 범위를 확인하세요.")
    duplicates = measured["duplicateEdges"]
    note = f"측정면 ‘{view}’의 닫힌 경계 1개를 계산했습니다."
    if duplicates:
        note += f" 겹친 선분 {duplicates}개는 한 번만 집계했습니다."
    return dict(method="boundary-area", quantity=float(area), unit="m²", drawingUnit=unit, view=view,
                planeConfirmed=True, boundaryKey=measured["key"], boundaryZ=measured["elevation"],
                formula=f"경계 면적 {measured['area']:.12g} {unit}² × {factor ** 2:f} = {float(area):.12g} m²",
                note=note)


def straight_length(payload, entities):
    if payload.get("planeConfirmed") is not True:
        raise RequestError(422, "선이 실제 길이를 나타내는 모형 공간의 뷰인지 확인하세요.")
    view = payload.get("view")
    if not isinstance(view, str) or not 0 < len(view.strip()) <= 500:
        raise RequestError(422, "실제 길이를 확인한 도면 뷰 이름을 입력하세요.")
    view = view.strip()
    unit = payload.get("drawingUnit")
    if not isinstance(unit, str) or unit not in METERS_PER_UNIT:
        raise RequestError(422, "원본 모형 공간에서 확인한 도면 단위를 선택하세요.")

    segments = []
    for entity in entities:
        handle = entity["handle"]
        points = entity.get("points", [])
        if (entity.get("type") != "Line" or entity.get("visible") is False or len(points) != 2):
            raise RequestError(422, f"객체 {handle}은 표시된 모형 공간 직선(LINE)이 아닙니다.")
        if "lineElevationChange" not in entity:
            raise RequestError(422, "선의 높이 정보를 확인하려면 원본 DWG를 다시 여세요.")
        if entity["lineElevationChange"] != 0:
            raise RequestError(422, f"객체 {handle}은 양 끝의 Z 좌표가 다릅니다. 이 뷰에서 실제 길이를 확인할 수 없습니다.")
        length = math.dist(points[0], points[1])
        if not math.isfinite(length) or length <= 0:
            raise RequestError(422, f"객체 {handle}에서 유효한 길이를 계산할 수 없습니다.")
        segments.append({"handle": handle, "length": length})

    try:
        length_sum = math.fsum(segment["length"] for segment in segments)
    except OverflowError:
        raise RequestError(422, "선택한 길이의 합이 계산 범위를 초과합니다.")
    factor = METERS_PER_UNIT[unit]
    total = length_sum * factor
    if not math.isfinite(total) or total <= 0:
        raise RequestError(422, "변환한 길이가 계산 범위를 벗어났습니다.")
    return dict(method="straight-length", unit="m", quantity=total, drawingUnit=unit, view=view,
                planeConfirmed=True, segments=segments, lineHandles=[entity["handle"] for entity in entities],
                formula=f"직선 {len(segments)}개 합계 {length_sum:.12g} {unit} × {factor:g} m/{unit} = {total:.12g} m",
                note=f"확인한 도면 뷰는 ‘{view}’입니다. 원본 모형 공간의 직선 끝점 간 거리를 합산했습니다.")


def workbook_bytes(project):
    rows = [r for r in project["rows"] if r["status"] == "approved"]
    if not rows:
        raise RequestError(409, "수량을 확인하고 한 행 이상 승인하세요.")
    book = Workbook()
    sheet = book.active
    sheet.title = "승인 물량"
    headers = ["도면", "위치", "품목", "규격", "수량", "단위", "산식", "근거 객체", "검토 참고", "행 ID",
               "원본 수량", "수량 변경 사유", "공종", "승인 프로그램 버전"]
    sheet.append(headers)
    for row in rows:
        values = [project["name"], row["scope"], row["item"], row.get("spec"), row["quantity"],
                  row["unit"], row["formula"], ", ".join(row["handles"]), row.get("note"), row["id"],
                  row.get("originalQuantity"), row.get("quantityOverrideReason"), row.get("trade"),
                  row.get("lastApprovalVersion")]
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="center", wrap_text=True)
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="173754")
        cell.font = Font(color="FFFFFF", bold=True)
    for col, width in enumerate((42, 32, 26, 32, 14, 10, 36, 44, 55, 18, 14, 36, 20), 1):
        sheet.column_dimensions[get_column_letter(col)].width = width
    sheet.column_dimensions["J"].hidden = True
    sheet.freeze_panes = "E2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.row_dimensions[1].height = 26
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, body, mime, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename, safe=""))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self, limit):
        try:
            size = int(self.headers["Content-Length"])
        except (ValueError, TypeError):
            raise RequestError(411, "요청 데이터의 크기를 확인할 수 없습니다.")
        if not 0 < size <= limit:
            raise RequestError(413, "파일 또는 요청 데이터의 크기를 확인하세요. DWG는 128 MiB까지 읽을 수 있습니다.")
        data = self.rfile.read(size)
        if len(data) != size:
            raise RequestError(400, "파일 전송이 중단됐습니다. 다시 시도하세요.")
        return data

    def dispatch(self):
        try:
            port = self.server.server_port
            allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if port == 80:
                allowed_hosts.update(("127.0.0.1", "localhost"))
            host = self.headers.get("Host", "")
            if host not in allowed_hosts:
                raise RequestError(403, "로컬 주소로 접속하세요.")
            origin = self.headers.get("Origin")
            if origin and origin != "http://" + host:
                raise RequestError(403, "로컬 작업 화면에서 요청하세요.")
            self.route(urlsplit(self.path).path)
        except RequestError as error:
            self.respond(error.status, encode_json({"error": str(error)}), "application/json; charset=utf-8")
        except (ConnectionError, TimeoutError):
            pass
        except Exception:
            import traceback
            traceback.print_exc()
            self.respond(500, encode_json({"error": "작업을 완료할 수 없습니다. 로컬 서버의 기록을 확인하세요."}),
                         "application/json; charset=utf-8")

    def route(self, path):
        store = self.server.projects
        if self.command == "POST" and path == "/api/drawings":
            raw = self.read_body(UPLOAD_LIMIT)
            filename = unquote(self.headers.get("X-Filename", "drawing.dwg"))
            filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
            if not filename.lower().endswith(".dwg") or not re.match(rb"AC10\d\d", raw):
                raise RequestError(415, "원본 DWG 파일을 선택하세요.")
            project = store.create(filename, raw)
            return self.respond(201, encode_project(project), "application/json; charset=utf-8")
        match = PROJECT_ROUTE.fullmatch(path)
        if match:
            pid, action = match.groups()
            if self.command == "POST" and action in ("reference-preview", "reference-import"):
                name = unquote(self.headers.get("X-Filename", "")).replace(chr(92), "/").rsplit("/", 1)[-1]
                if not name.lower().endswith(".xlsx"):
                    raise RequestError(415, "기준 산출서 XLSX 파일을 선택하세요.")
                if not (store.folder / pid / "project.json").is_file():
                    raise RequestError(404, "도면 프로젝트를 찾을 수 없습니다.")
                raw = self.read_body(20 * 1024**2)
                try:
                    book = load_reference(raw)
                    try:
                        if action == "reference-preview":
                            return self.respond(200, encode_json(preview(book)), "application/json; charset=utf-8")
                        mapping = json.loads(unquote(self.headers.get("X-Reference-Mapping", "")))
                        reference = select_rows(book, mapping, raw, name)
                    finally:
                        book.close()
                except (ValueError, KeyError, TypeError, IndexError) as error:
                    raise RequestError(400, str(error)) from error
                return self.respond(200, encode_project(store.set_reference(pid, reference)), "application/json; charset=utf-8")
            if self.command == "PUT" and action == "reference-link":
                try:
                    payload = json.loads(self.read_body(8192))
                except (ValueError, UnicodeError):
                    raise RequestError(400, "대조할 셀과 도면 행을 확인하세요.")
                return self.respond(200, encode_project(store.link_reference(pid, payload)), "application/json; charset=utf-8")
            if self.command == "POST" and action in ("count", "area", "length"):
                try:
                    payload = json.loads(self.read_body(1024 * 1024))
                except (ValueError, UnicodeError):
                    raise RequestError(400, "선택 데이터 형식을 확인하세요.")
                return self.respond(201, encode_project(store.add_measurement(pid, payload, action)), "application/json; charset=utf-8")
            if self.command == "PUT" and action in ("quantity", "unit-price"):
                try:
                    payload = json.loads(self.read_body(1024 * 1024))
                except (ValueError, UnicodeError):
                    raise RequestError(400, "수량 또는 단가 수정 요청을 확인하세요.")
                update = store.update_quantity if action == "quantity" else store.update_unit_price
                return self.respond(200, encode_project(update(pid, payload)), "application/json; charset=utf-8")
            if self.command == "PUT" and action == "scope":
                try:
                    payload = json.loads(self.read_body(8192))
                except (ValueError, UnicodeError):
                    raise RequestError(400, "범위 수정 요청을 확인하세요.")
                return self.respond(200, encode_project(store.correct_scope(pid, payload)), "application/json; charset=utf-8")
            if self.command == "PUT" and action == "plan-view":
                try:
                    payload = json.loads(self.read_body(8192))
                except (ValueError, UnicodeError):
                    raise RequestError(400, "골조 평면도 선택 요청을 확인하세요.")
                return self.respond(200, encode_project(store.select_plan_view(pid, payload)), "application/json; charset=utf-8")
            if self.command == "PUT" and action == "review":
                try:
                    payload = json.loads(self.read_body(8192))
                    row_id, status = payload["rowId"], payload["status"]
                    if not isinstance(row_id, str) or status not in STATUSES:
                        raise ValueError()
                except (ValueError, TypeError, KeyError, UnicodeError):
                    raise RequestError(400, "행과 검토 상태를 확인하세요.")
                project = store.review(pid, row_id, status)
                return self.respond(200, encode_project(project), "application/json; charset=utf-8")
            if self.command == "GET" and action in (None, "json", "excel", "coverage", "estimate"):
                project = store.get(pid)
                stem = Path(project["name"]).stem
                if action == "excel":
                    return self.respond(200, workbook_bytes(project),
                                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                        stem + "_승인물량.xlsx")
                if action == "coverage":
                    return self.respond(200, review_workbook(project),
                                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                        stem + "_전체검토표.xlsx")
                if action == "estimate":
                    return self.respond(200, estimate_workbook(project),
                                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                        stem + "_적산.xlsx")
                return self.respond(200, encode_project(project), "application/json; charset=utf-8",
                                    stem + "_추출.json" if action else None)
        if self.command == "GET" and not path.startswith("/api/"):
            local = (WWW / (unquote(path).lstrip("/") or "index.html")).resolve()
            if local.is_relative_to(WWW) and local.is_file():
                mime = mimetypes.guess_type(local.name)[0] or "application/octet-stream"
                return self.respond(200, local.read_bytes(), mime)
        raise RequestError(404, "요청한 항목을 찾을 수 없습니다.")

    do_GET = do_POST = do_PUT = dispatch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    projects = Projects(args.data_dir.resolve(), build_extractor())
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.projects = projects
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
