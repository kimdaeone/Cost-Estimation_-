import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from schedule_inventory import HEADERS, schedule_inventory


ALIASES = ("부호", "재료", "형상", "치수")


def schedule(prefix, headers, rows, origin=(0, 0), angle=0, scale=1):
    cells = []
    cosine, sine = math.cos(angle), math.sin(angle)
    for index, values in enumerate([headers, *rows]):
        for column, value in enumerate(values):
            for offset, text in enumerate(value if isinstance(value, tuple) else (value,)):
                if text is None:
                    continue
                x, y = scale * (column * 100 + offset * 12), scale * (-index * 45 + offset * 4)
                points = [[origin[0] + x * cosine - y * sine, origin[1] + x * sine + y * cosine]]
                cells.append(dict(handle=f"{prefix}-{index}-{column}-{offset}", text=text, points=points))
    return cells


class ScheduleInventoryTest(unittest.TestCase):
    def test_aliases_unfamiliar_codes_and_rotated_table(self):
        cells = schedule("alias", ALIASES, [
            ("QZ-27", "S355", "ㄱ형", "20×10"),
            ("별도-2", "AA7005", None, "15"),
        ], origin=(1370, 74), angle=1.14, scale=0.26)
        result = schedule_inventory({"geometry": cells})
        self.assertEqual([(row["item"], row["status"]) for row in result],
                         [("QZ-27", "complete"), ("별도-2", "incomplete")])
        self.assertEqual(result[0]["occurrences"][0]["handles"],
                         [f"alias-1-{column}-0" for column in range(4)])

    def test_ambiguous_designations_preserve_evidence_without_assigning_cells(self):
        cells = schedule("top", HEADERS, [
            (("QZ-27", "QT-28"), "S355", "T", "20×10"),
            (("QR-29", "qr-29"), "A572", "L", "19"),
        ])
        cells += schedule("copy", ALIASES, [("QZ-27", "S235", "T", "20×10")], origin=(1000, 0))
        result = schedule_inventory({"geometry": cells})
        unresolved = [row for row in result if row["status"] == "conflict"]
        self.assertEqual(len(unresolved), 2)
        for row in unresolved:
            self.assertEqual(row["conflictingFields"], ["item"])
            self.assertIsNone(row["material"])
            occurrence = row["occurrences"][0]
            self.assertEqual(occurrence["handles"][1:], [None, None, None])
            self.assertEqual([cell["text"] for cell in occurrence["cellCandidates"]["item"]], ["QZ-27", "QT-28"])
            self.assertEqual(occurrence["cellCandidates"]["material"], [{"handle": "top-1-1-0", "text": "S355"}])
        self.assertEqual([(row["item"], row["material"], len(row["occurrences"]))
                          for row in result if row["status"] == "complete"],
                         [("QZ-27", "S235", 1), ("QR-29", "A572", 1)])

    def test_stacked_schedules_do_not_share_rows(self):
        cells = schedule("upper", HEADERS, [("PM1", "S235", "T", "100")])
        cells += schedule("lower", ALIASES, [("PM2", "S355", "L", "200")], origin=(3, -75))
        result = schedule_inventory({"geometry": cells})
        for row in result:
            self.assertEqual(len(row["occurrences"]), 1)
        self.assertEqual([(row["item"], row["material"]) for row in result], [("PM2", "S355"), ("PM1", "S235")])

    def test_other_header_origin_blocks_borrowed_columns(self):
        broken = schedule("broken", ("구분", "재질", None, None), [("stray", "S355", None, None)])
        other = schedule("adjacent", ALIASES, [("valid", "S235", "T", "100")], origin=(200, 0), scale=0.4)
        result = schedule_inventory({"geometry": broken + other})
        self.assertEqual([row["item"] for row in result], ["valid"])


if __name__ == "__main__":
    unittest.main()
