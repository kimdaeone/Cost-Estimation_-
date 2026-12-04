"""Calculate and export the approved quantities and their entered price basis."""

from fractions import Fraction
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from estimate_layout import format_estimate_pages


CATEGORIES = {"material": "재료", "labor": "노무", "expense": "경비"}
PRICING_STATUS = {"unpriced": "미단가", "partial": "일부 미단가", "priced": "단가 입력 완료"}
REVIEW_STATUS = {"proposed": "제안", "approved": "승인", "rejected": "반려"}


def _number(value):
    if value is None:
        return None
    return int(value) if value.denominator == 1 else float(value)


def _resource_price(resource):
    price = resource["unitPrice"]
    if price is not None:
        return Fraction(str(price))
    if resource.get("quoteAmount") is not None:
        return Fraction(str(resource["quoteAmount"])) / Fraction(str(resource["quoteQuantity"]))
    return None


def estimate_summary(project):
    """Build the calculation shared by the client and workbook from saved inputs."""
    rows = []
    draft_rows = []
    for row in project["rows"]:
        approved = row["status"] == "approved"
        resources = []
        by_category = {category: [] for category in CATEGORIES}
        for resource in row.get("resources", []):
            price = _resource_price(resource)
            cost = None if price is None else Fraction(str(resource["usage"])) * price
            by_category[resource["category"]].append(cost)
            resources.append({**resource, "appliedUnitPrice": _number(price), "extendedCost": _number(cost)})
        rates = {category: sum(costs) if costs and None not in costs else None
                 for category, costs in by_category.items()}
        priced = sum(resource["appliedUnitPrice"] is not None for resource in resources)
        complete = bool(priced) and priced == len(resources)
        pricing_status = "priced" if complete else "partial" if priced else "unpriced"
        quantity = Fraction(str(row["quantity"])) if approved else None
        amounts = {category: int(rate * quantity) if rate is not None and approved else None
                   for category, rate in rates.items()}
        unit_rate = sum(rate for rate in rates.values() if rate is not None) if complete else None
        amount = sum(value for value in amounts.values() if value is not None) if complete and approved else None
        result = {"rowId": row["id"], "rates": {k: _number(v) for k, v in rates.items()},
                  "amounts": amounts, "unitRate": _number(unit_rate), "amount": amount,
                  "pricingStatus": pricing_status, "resources": resources}
        (rows if approved else draft_rows).append(result)
    totals = [row["amount"] for row in rows if row["amount"] is not None]
    return {"rows": rows, "draftRows": draft_rows, "subtotal": sum(totals) if totals else None,
            "hasUnpriced": len(totals) != len(rows)}


def _sheet(page, headers, widths):
    page.append(headers)
    page.freeze_panes = "C2"
    for cell in page[1]:
        cell.fill = PatternFill("solid", fgColor="173754")
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    page.row_dimensions[1].height = 28
    for index, width in enumerate(widths, 1):
        page.column_dimensions[get_column_letter(index)].width = width


def _append(page, values):
    page.append(values)
    for cell in page[page.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"
        cell.alignment = Alignment(wrap_text=True, vertical="top")


def estimate_workbook(project):
    summary = estimate_summary(project)
    sources = {row["id"]: row for row in project["rows"]}
    book = Workbook()
    quantities = book.active
    quantities.title = "물량산출서"
    rates = book.create_sheet("일위대가표")
    prices = book.create_sheet("단가산출서")
    boq = book.create_sheet("내역서")
    _sheet(quantities, ["행 ID", "품목", "규격", "적용 범위", "단위", "적용 수량", "검토 상태", "원본 수량",
                        "수량 변경 사유", "원본 산식", "도면 근거 객체", "검토 참고", "원본 도면", "공종"],
           [32, 26, 32, 32, 10, 14, 14, 14, 36, 46, 50, 46, 35, 24])
    _sheet(boq, ["행 ID", "품목", "규격", "적용 범위", "단위", "승인 수량",
                 "재료비 단가", "노무비 단가", "경비 단가", "합계 단가",
                 "재료비 금액", "노무비 금액", "경비 금액", "합계 금액", "단가 상태",
                 "원본 수량", "수량 변경 사유", "원본 산식", "도면 근거 객체", "공종"],
           [32, 26, 32, 32, 10, 14, 15, 15, 15, 15, 15, 15, 15, 15, 18, 14, 36, 46, 50, 24])
    _sheet(rates, ["행 ID", "품목", "구분", "자원명", "자원 단위", "소요량", "자원 단가", "구성 금액", "검토 상태"],
           [32, 26, 12, 32, 14, 14, 16, 16, 14])
    _sheet(prices, ["행 ID", "품목", "구분", "자원명", "자원 단위", "적용 단가", "단가 출처",
                    "견적 금액", "견적 수량", "검토 상태", "견적 구분", "견적일", "운반비 조건", "환산 단가", "선택 이유"], [32, 26, 12, 32, 14, 16, 52, 16, 16, 14, 14, 16, 24, 16, 36])
    for row in project["rows"]:
        _append(quantities, [row["id"], row["item"], row.get("spec"), row.get("scope"), row["unit"], row.get("quantity"),
                             REVIEW_STATUS[row["status"]], row.get("originalQuantity", row.get("quantity")),
                             row.get("quantityOverrideReason"), row.get("formula"), ", ".join(row.get("handles", [])),
                             row.get("note"), project["name"], row.get("trade")])
    for result in summary["rows"]:
        row = sources[result["rowId"]]
        _append(boq, [row["id"], row["item"], row.get("spec"), row.get("scope"), row["unit"], row["quantity"],
                      *result["rates"].values(), result["unitRate"], *result["amounts"].values(), result["amount"],
                      PRICING_STATUS[result["pricingStatus"]], row.get("originalQuantity"),
                      row.get("quantityOverrideReason"), row.get("formula"), ", ".join(row.get("handles", [])), row.get("trade")])
    for result in summary["rows"] + summary["draftRows"]:
        row = sources[result["rowId"]]
        status = REVIEW_STATUS[row["status"]]
        for resource in result["resources"]:
            base = [row["id"], row["item"], CATEGORIES[resource["category"]], resource["name"], resource["unit"]]
            _append(rates, [*base, resource["usage"], resource["appliedUnitPrice"], resource["extendedCost"], status])
            if resource.get("offers"):
                for index, offer in enumerate(resource["offers"]):
                    chosen = index == resource["selectedOffer"]
                    normalized = Fraction(str(offer["amount"])) / Fraction(str(offer["quantity"]))
                    _append(prices, [*base, resource["appliedUnitPrice"] if chosen else None, offer["source"],
                                     offer["amount"], offer["quantity"], status, "선택" if chosen else "비교",
                                     offer["date"], offer["delivery"], _number(normalized),
                                     resource["selectionReason"] if chosen else None])
            else:
                _append(prices, [*base, resource["appliedUnitPrice"], resource["priceSource"],
                                 resource.get("quoteAmount"), resource.get("quoteQuantity"), status])
    for page in (quantities, boq, rates, prices):
        page.auto_filter.ref = page.dimensions
    status = "미단가 행 제외" if summary["hasUnpriced"] else None
    _append(boq, [None, "단가 입력 완료분 소계", *([None] * 11), summary["subtotal"], status])
    output = BytesIO()
    format_estimate_pages(book, project["name"])
    book.save(output)
    return output.getvalue()
