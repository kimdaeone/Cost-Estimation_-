"""Project-level assemblies and explicit updates to linked resource prices."""

import hashlib
import json
import uuid
from copy import deepcopy
from datetime import date

from estimate import estimate_summary


PRICE_FIELDS = ("unitPrice", "priceSource", "quoteAmount", "quoteQuantity", "offers", "selectedOffer", "selectionReason")
IDENTITY_FIELDS = ("category", "name", "unit")


def comparison_inputs(entry, checked_text, checked_number, error):
    offers = entry.get("offers", [])
    if not isinstance(offers, list) or len(offers) > 12:
        raise error(400, "자원당 견적을 12건까지 비교할 수 있습니다.")
    if not offers:
        return {}
    selected = entry.get("selectedOffer")
    if type(selected) is not int or not 0 <= selected < len(offers):
        raise error(400, "적용할 견적을 선택하세요.")
    cleaned = []
    for offer in offers:
        if not isinstance(offer, dict):
            raise error(400, "견적 입력을 확인하세요.")
        source = checked_text(offer.get("source"), "견적 출처", required=True)
        when = checked_text(offer.get("date"), "견적일", required=True)
        try:
            if date.fromisoformat(when).isoformat() != when:
                raise ValueError()
        except ValueError:
            raise error(400, "견적일을 연-월-일로 입력하세요.") from None
        delivery = checked_text(offer.get("delivery"), "운반비 조건", required=True)
        amount = checked_number(offer.get("amount"), "견적 금액", 1e12)
        quantity = checked_number(offer.get("quantity"), "견적 기준수량", 1e9, minimum=0.000001)
        cleaned.append(dict(source=source, date=when, delivery=delivery, amount=amount, quantity=quantity))
    choice = cleaned[selected]
    return dict(offers=cleaned, selectedOffer=selected,
                selectionReason=checked_text(entry.get("selectionReason"), "선택 이유", required=True),
                unitPrice=None, quoteAmount=choice["amount"], quoteQuantity=choice["quantity"], priceSource=choice["source"])


def price_fields(resource):
    return {key: resource[key] for key in PRICE_FIELDS if key in resource}


def catalog_resources(project):
    return {r["catalogId"]: r for entry in project.get("assemblies", []) for r in entry["resources"]}


def validate_links(project, resources, error):
    catalog = catalog_resources(project)
    for resource in resources:
        if "catalogId" in resource:
            master = catalog.get(resource["catalogId"])
            if not master or any(resource[key] != master[key] for key in IDENTITY_FIELDS):
                raise error(409, "연결 자원의 이름·단위·구분을 확인하세요.")


def save_assembly(project, row, name, error):
    assemblies = project["assemblies"]
    if not row.get("resources") or len(assemblies) >= 100:
        raise error(400, "저장한 자원이 있어야 합니다. 구성은 100개까지 등록할 수 있습니다.")
    if any(entry["name"] == name for entry in assemblies):
        raise error(409, "프로젝트에 같은 구성 이름이 있습니다.")
    master = catalog_resources(project)
    resources = deepcopy(row["resources"])
    for original, resource in zip(row["resources"], resources):
        if original.get("catalogId") in master:
            base = master[original["catalogId"]]
            for key in PRICE_FIELDS:
                resource.pop(key, None)
            resource.update(price_fields(base))
        else:
            original["catalogId"] = resource["catalogId"] = uuid.uuid4().hex
    assemblies.append(dict(id=uuid.uuid4().hex, name=name, unit=row["unit"], resources=resources))


def price_update(project, row, payload, error):
    key = payload.get("catalogId")
    if not isinstance(key, str) or key not in catalog_resources(project):
        raise error(404, "공통 자원을 찾지 못했습니다.")
    matching = [r for r in row.get("resources", []) if r.get("catalogId") == key]
    if not matching or any(price_fields(r) != price_fields(matching[0]) for r in matching):
        raise error(409, "이 품목의 같은 공통 자원에 단가가 여러 개 있습니다. 적용 단가를 확인하세요.")
    price = price_fields(matching[0])
    if price.get("unitPrice") is None and price.get("quoteAmount") is None:
        raise error(400, "기준 품목의 단가를 먼저 저장하세요.")
    changes = {}
    impacts = []
    for target in project["rows"]:
        resources = deepcopy(target.get("resources", []))
        for r in resources:
            if r.get("catalogId") == key:
                for field in PRICE_FIELDS:
                    r.pop(field, None)
                r.update(price)
        if resources == target.get("resources", []):
            continue
        changes[target["id"]] = resources
        versions = [target, {**target, "resources":resources}]
        amounts = []
        for version in versions:
            if version.get("quantity") is None:
                amounts.append(None)
            else:
                summary = estimate_summary({"rows":[{**version, "status":"approved"}]})
                amounts.append(summary["rows"][0]["amount"])
        impacts.append(dict(rowId=target["id"], item=target["item"], scope=target.get("scope"), status=target["status"],
                            before=amounts[0], after=amounts[1]))
    context = [row["id"], key, price, project["assemblies"], project["rows"]]
    revision = hashlib.sha256(json.dumps(context, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if payload["operation"] == "previewPrice":
        project["pricePreview"] = dict(revision=revision, impacts=impacts)
        return
    ids = payload.get("targetIds")
    if payload.get("revision") != revision:
        raise error(409, "저장 상태가 달라졌습니다. 단가 변경을 다시 미리 보세요.")
    if not isinstance(ids, list) or any(not isinstance(i, str) or i not in changes for i in ids):
        raise error(400, "미리 본 품목에서 적용 대상을 선택하세요.")
    for assembly in project["assemblies"]:
        for r in assembly["resources"]:
            if r["catalogId"] == key:
                for field in PRICE_FIELDS:
                    r.pop(field, None)
                r.update(price)
    for target in project["rows"]:
        if target["id"] in ids:
            target["resources"] = changes[target["id"]]
