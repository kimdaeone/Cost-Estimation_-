"""Read selected XLSX cells and reconcile reference quantities with drawing rows."""
import hashlib
import io
import math
import re
from collections import Counter, defaultdict
from decimal import Decimal
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string, coordinate_from_string

FIELDS = ("scope", "item", "spec", "quantity", "unit")
MAX_ROWS = 5000


def load_reference(raw):
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            files = archive.infolist()
            if (len(files) > 5000 or sum(f.file_size for f in files) > 150 * 1024**2
                    or "xl/workbook.xml" not in archive.namelist()):
                raise ValueError("지원 범위를 벗어난 엑셀 파일입니다.")
        return load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    except (BadZipFile, KeyError, OSError, SyntaxError, ValueError) as error:
        raise ValueError("읽을 수 있는 XLSX 파일을 선택하세요.") from error


def cell_text(value):
    return "" if value is None else str(value).strip()


def preview(book):
    return [{"name": sheet.title, "rows": [
        [cell_text(v)[:90] for v in row] for row in sheet.iter_rows(
            max_row=min(sheet.max_row or 12, 12), max_col=min(sheet.max_column or 12, 12), values_only=True)
    ]} for sheet in book.worksheets[:100]]


def select_rows(book, mapping, raw, name):
    if not isinstance(mapping, dict) or mapping.get("sheet") not in book.sheetnames:
        raise ValueError("원본 시트를 선택하세요.")
    sheet = book[mapping["sheet"]]
    first, last = mapping.get("first"), mapping.get("last")
    if (type(first) is not int or type(last) is not int or not 1 <= first <= last <= 1048576
            or last-first >= MAX_ROWS):
        raise ValueError("시작 행과 끝 행을 확인하세요. 한 번에 5,000행까지 대조합니다.")
    cols = {}
    for key in FIELDS:
        col = mapping.get(key, "")
        if not isinstance(col, str) or not re.fullmatch("[A-Z]{0,3}", col):
            raise ValueError("열을 A, B와 같은 문자로 입력하세요.")
        if col:
            cols[key] = column_index_from_string(col)
    if ("quantity" not in cols or "item" not in cols or len(cols) != len(set(cols.values()))
            or max(cols.values()) > 16384):
        raise ValueError("품목 열과 수량 열을 지정하고 각 열이 겹치지 않는지 확인하세요.")
    unit_cell = mapping.get("unitCell", "")
    if not isinstance(unit_cell, str) or (unit_cell and not re.fullmatch(r"[A-Z]{1,3}[1-9]\d{0,6}", unit_cell)):
        raise ValueError("공통 단위가 적힌 셀 주소를 확인하세요.")
    if unit_cell:
        letter, number = coordinate_from_string(unit_cell)
        if column_index_from_string(letter) > 16384 or number > 1048576:
            raise ValueError("공통 단위 셀 주소가 엑셀 범위를 벗어났습니다.")
    fallback = cell_text(sheet[unit_cell].value) if unit_cell else ""
    if unit_cell and not fallback:
        raise ValueError("공통 단위 셀이 비어 있습니다.")
    records = []
    # Only read the selected column span. Keep blank/missing quantities visible for review.
    left, right = min(cols.values()), max(cols.values())
    if (right-left+1)*(last-first+1) > 250000:
        raise ValueError("선택한 행 또는 열 범위를 줄이세요.")
    for number, values in enumerate(sheet.iter_rows(min_row=first, max_row=last, min_col=left, max_col=right, values_only=True), first):
        selected = {key: values[i-left] for key, i in cols.items()}
        if not any(v is not None for v in selected.values()):
            continue
        row = {key:cell_text(selected.get(key)) for key in FIELDS}
        value = selected["quantity"]
        row.update(row=number, cell=mapping["quantity"] + str(number), rawQuantity=cell_text(value),
                   quantity=value if type(value) in (int, float) and math.isfinite(value) else None,
                   unitCell=(mapping["unit"] + str(number)) if row["unit"] else unit_cell)
        row["unit"] = row["unit"] or fallback
        records.append(row)
    if not records:
        raise ValueError("지정한 범위에서 대조할 행을 찾지 못했습니다.")
    return {"name": name, "sha256": hashlib.sha256(raw).hexdigest(), "mapping": mapping,
            "sheet": sheet.title, "rows": records, "links": {}}


def norm(value):
    return "".join(str(value or "").lower().split())


def unit(value):
    return {"m2":"m²", "㎡":"m²", "m3":"m³", "㎥":"m³", "ea":"개"}.get(norm(value),norm(value))


def compare(reference, rows):
    indexed = {r["id"]:r for r in rows}
    by_name = defaultdict(list)
    for r in rows:
        by_name[norm(r.get("item"))].append(r)
    result = []
    for source in reference["rows"]:
        manual = reference["links"].get(source["cell"])
        candidates = [r for r in by_name.get(norm(source["item"]), ()) if source["item"]
                      and all(not source[k] or norm(source[k]) == norm(r.get(k)) for k in ("scope","spec"))]
        exact = indexed.get(manual) if manual else (candidates[0] if len(candidates) == 1 and source["scope"] else None)
        report = {**source, "drawingRowId":exact["id"] if exact else "", "difference":None,
                  "drawingQuantity":exact.get("quantity") if exact else None, "manual":bool(manual)}
        if manual and not exact:
            report["result"] = "연결한 도면 행 없음"
        elif not exact:
            report["result"] = "중복 후보" if len(candidates)>1 else "범위 확인 필요" if candidates else "도면 산출 행 없음"
        elif not source["unit"] or not exact.get("unit"):
            report["result"] = "단위 확인 필요"
        elif unit(source["unit"]) != unit(exact["unit"]):
            report["result"] = "단위 불일치"
        elif source["quantity"] is None or exact.get("quantity") is None:
            report["result"] = "수량 확인 필요"
        else:
            diff = Decimal(str(exact["quantity"])) - Decimal(str(source["quantity"]))
            report.update(result="일치" if diff==0 else "수량 차이", difference=float(diff))
        result.append(report)
    used = Counter(r["drawingRowId"] for r in result if r["drawingRowId"])
    for r in result:
        if used[r["drawingRowId"]] > 1:
            r.update(result="도면 행 중복 연결", difference=None)
    return result
