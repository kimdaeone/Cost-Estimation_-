"""Regression checks for price inputs, quantity provenance, and draft export."""

from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from estimate import estimate_workbook
from server import Projects, RequestError, encode_project, write_json


class EstimateTest(unittest.TestCase):
    def test_overview_subtotals_keep_unknown_prices_and_distinct_units(self):
        source = dict(item="방수", trade="방수공", spec="우레탄", unit="m²", status="approved", resources=[])
        rows = [{**source, "id": str(i), "quantity": q} for i, q in enumerate((0.1, 0.2, 2, 7, 3))]
        rows[2]["unit"] = "개"
        rows[3]["status"] = "proposed"
        rows[4]["trade"] = ""
        encoded = json.loads(encode_project({"rows": rows}))
        observed = [(r["trade"], r["unit"], r["quantity"]) for r in encoded["quantityTotals"]]
        self.assertEqual(observed, [("방수공", "m²", 0.3), ("방수공", "개", 2), ("", "m²", 3)])
        self.assertEqual(encoded["tradeAmounts"][0]["priced"], 0)
        self.assertEqual(encoded["tradeAmounts"][0]["rows"], 3)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.pid = "c" * 32
        self.store = Projects(self.folder, None)
        document = self.folder / self.pid
        document.mkdir()
        self.path = document / "review.json"
        row = {"id": "row-1", "item": "자재", "scope": "평면도", "spec": "원본 규격", "quantity": 2,
               "unit": "개", "status": "approved", "formula": "2개", "handles": ["3F"]}
        write_json(document / "project.json", {"name": "시험.dwg", "rows": [row], "geometry": [],
                                                "scheduleInventory": [], "extractionVersion": 3})

    def resource(self, **updates):
        return {"category": "material", "name": "강재", "unit": "kg", "usage": 2, "unitPrice": None,
                "priceSource": "", **updates}

    def save(self, *resources):
        return self.store.update_unit_price(self.pid, {"rowId": "row-1", "resources": list(resources)})

    def calculation(self, project):
        return json.loads(encode_project(project))["estimate"]

    def test_edit_quantity_requires_reason_and_restores_approval_gate(self):
        with self.assertRaises(RequestError):
            self.store.update_quantity(self.pid, {"rowId": "row-1", "quantity": 3})
        self.assertFalse(self.path.exists())
        project = self.store.update_quantity(self.pid, {"rowId": "row-1", "quantity": 3,
                                                        "reason": "현장 대조", "scope": "설치 위치"})
        row, = project["rows"]
        self.assertEqual((row["quantity"], row["originalQuantity"], row["quantityOverrideReason"]), (3, 2, "현장 대조"))
        self.assertEqual((row["status"], row["formula"], row["handles"]), ("proposed", "2개", ["3F"]))
        self.assertEqual(self.calculation(project)["rows"], [])
        project = self.store.update_quantity(self.pid, {"rowId": "row-1", "quantity": 4, "reason": "실측 검토"})
        self.assertEqual(project["rows"][0]["originalQuantity"], 2)
        self.assertEqual(self.store.review(self.pid, "row-1", "approved")["rows"][0]["status"], "approved")

    def test_missing_zero_and_quote_prices_preserve_their_meanings(self):
        no_price = self.calculation(self.save(self.resource()))
        self.assertEqual(no_price["rows"][0]["pricingStatus"], "unpriced")
        self.assertIsNone(no_price["subtotal"])
        zero = self.resource(category="labor", unitPrice=0, priceSource="무상 합의")
        partial = self.calculation(self.save(self.resource(), zero))
        self.assertEqual(partial["rows"][0]["pricingStatus"], "partial")
        self.assertEqual(partial["rows"][0]["rates"], {"material": None, "labor": 0, "expense": None})
        complete = self.calculation(self.save(self.resource(quoteAmount=50000, quoteQuantity=20,
                                                              priceSource="2026-11-27 공급사 견적"), zero))
        row, = complete["rows"]
        self.assertEqual((row["resources"][0]["appliedUnitPrice"], row["unitRate"], row["amount"]), (2500, 5000, 10000))
        self.assertEqual(complete["subtotal"], 10000)
        self.assertFalse(complete["hasUnpriced"])
        self.assertEqual(self.calculation(self.save(zero))["subtotal"], 0)

    def test_invalid_price_write_is_atomic(self):
        self.save(self.resource())
        before = self.path.read_bytes()
        for invalid in (self.resource(unitPrice=0), self.resource(quoteAmount=100, quoteQuantity=0),
                        self.resource(quoteAmount=100), self.resource(unitPrice=10, quoteAmount=100, quoteQuantity=10),
                        self.resource(unitPrice=float("inf"), priceSource="invalid")):
            with self.subTest(resource=invalid), self.assertRaises(RequestError):
                self.save(invalid)
        self.assertEqual(self.path.read_bytes(), before)

    def test_workbook_keeps_draft_inputs_and_uses_shared_approved_total(self):
        self.store.update_quantity(self.pid, {"rowId": "row-1", "quantity": 3, "reason": "실측 대조"})
        quote = self.resource(usage=3, quoteAmount=1, quoteQuantity=3, priceSource="=외부 수식처럼 보이는 출처")
        project = self.save(quote)
        draft = load_workbook(BytesIO(estimate_workbook(project)), data_only=True)
        self.assertEqual(draft.sheetnames, ["물량산출서", "일위대가표", "단가산출서", "내역서"])
        self.assertEqual([draft["물량산출서"][f"{col}2"].value for col in "FGHIJK"],
                         [3, "제안", 2, "실측 대조", "2개", "3F"])
        self.assertEqual(draft["일위대가표"]["H2"].value, 1)
        self.assertEqual(draft["단가산출서"]["G2"].value, quote["priceSource"])
        self.assertIsNone(draft["내역서"]["N2"].value)
        project = self.store.review(self.pid, "row-1", "approved")
        saved = Projects(self.folder, None).get(self.pid)
        self.assertEqual(saved["rows"], project["rows"])
        approved = load_workbook(BytesIO(estimate_workbook(project)), data_only=True)
        self.assertEqual(approved["내역서"]["N2"].value, self.calculation(saved)["subtotal"])
        self.assertEqual(approved["내역서"]["N3"].value, 3)


if __name__ == "__main__":
    unittest.main()
