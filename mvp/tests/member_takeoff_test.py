"""Regression checks for geometry-driven framing-plan length candidates."""

from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from member_takeoff import member_candidates, plan_view_options, position_candidates
from server import Projects, RequestError, write_json


def example():
    project = {"units": "Millimeters", "geometry": [], "scopes": [], "scheduleInventory": [{
        "item": "T-17", "status": "complete", "shape": "T-BAR", "material": "STS304",
        "spec": "250X80X18TX22T", "occurrences": [{"handles": ["schedule-T-17"]}],
    }]}
    for page in (1, 2):
        offset = 20000 * (page - 1)
        bounds = [offset, 0, offset + 10000, 8000]
        for handle, title, x, y in (
            ("sheet", f"시험 평면도·상세도 {page}", 9000, 500),
            ("plan", "검증 평면도", 1800, 1500),
        ):
            project["scopes"].append({
                "title": title, "handle": f"{handle}-{page}", "id": f"scope-{handle}-{page}",
                "bounds": bounds, "phase": "unknown",
            })
            project["geometry"].append({
                "type": "MText", "handle": f"{handle}-{page}", "text": title,
                "points": [[offset + x, y]],
            })
        for handle, value, x, y in (
            ("first-axis", "X0", 9000, 2500), ("middle-axis", "X1", 5000, 2500),
            ("last-axis", "X2", 1000, 2500),
            ("reference", "T-17", 7500, 5000),
        ):
            project["geometry"].append({
                "type": "MText", "handle": f"{handle}-{page}", "text": value,
                "points": [[offset + x, y]],
            })
        for edge, x in enumerate((7600, 7680)):
            project["geometry"].append({
                "type": "Line", "layer": "STEEL-OUTLINE", "handle": f"edge-{page}-{edge}",
                "points": [[offset + x, 3500], [offset + x, 6500]],
            })
    return project


class MemberTakeoffTest(unittest.TestCase):
    def test_position_and_span_follow_drawn_edges_and_not_designation(self):
        project = example()
        project["scheduleInventory"][0].update(item="R-61", shape="L-BAR")
        for entry in project["geometry"]:
            if entry["handle"].startswith("reference"):
                entry["text"] = "R-61"
        whole, = position_candidates(project)
        self.assertEqual((whole["memberCode"], whole["quantity"], whole["unit"]), ("R-61", 1, "개소"))
        for entry in project["geometry"]:
            if entry["handle"].startswith("edge") and entry["handle"].endswith("-0"):
                entry["points"][0][1] = 4350
                entry["points"][1][1] = 5350
        span, = position_candidates(project)
        self.assertEqual((span["quantity"], span["unit"]), (1, "구간"))

    def test_grid_uses_ordered_labels_and_corresponding_layout(self):
        project = example()
        for entity in project["geometry"]:
            if "-axis-" in entity["handle"]:
                entity["text"] = "G" + str(int(entity["text"][1:]) + 17)
        self.assertEqual(member_candidates(project)[0]["quantity"], 3)
        project["geometry"].append({
            "type": "MText", "text": "G25", "handle": "stray-axis", "points": [[24000, 2500]],
        })
        self.assertEqual(member_candidates(project), [])

    def test_two_ordered_grid_rows_are_ambiguous(self):
        project = example()
        extra_axes = [deepcopy(e) for e in project["geometry"] if "-axis-" in e["handle"]]
        for entity in extra_axes:
            entity["handle"] += "-other-row"
            entity["points"][0][1] += 300
        project["geometry"].extend(extra_axes)
        self.assertEqual(member_candidates(project), [])

    def test_new_code_and_one_vertical_reference(self):
        row, = member_candidates(example())
        self.assertEqual((row["memberCode"], row["quantity"], row["unit"]), ("T-17", 3, "m"))
        self.assertEqual(row["lineHandles"], ["edge-1-0", "edge-1-1"])

    def test_same_code_can_be_horizontal(self):
        project = example()
        for entity in project["geometry"]:
            handle = entity["handle"]
            if handle.startswith("edge"):
                page, edge = map(int, handle.split("-")[1:])
                offset = 20000 * (page - 1)
                y = 5100 + edge * 80
                entity["points"] = [[offset + 3000, y], [offset + 6000, y]]
            elif handle.startswith("reference"):
                offset = 20000 * (int(handle[-1]) - 1)
                entity["points"] = [[offset + 4500, 5000]]
        row, = member_candidates(project)
        self.assertEqual(row["quantity"], 3)

    def test_different_reference_location_excludes_candidate(self):
        project = example()
        label = next(e for e in project["geometry"] if e["handle"] == "reference-2")
        label["points"][0][0] += 225
        self.assertEqual(member_candidates(project), [])

    def test_shared_outline_and_cross_layer_pair_are_rejected(self):
        project = example()
        other = deepcopy(project["scheduleInventory"][0])
        other["item"] = "T-18"
        project["scheduleInventory"].append(other)
        labels = [deepcopy(e) for e in project["geometry"] if e["handle"].startswith("reference")]
        for label in labels:
            label.update(text="T-18", handle=label["handle"] + "-second")
        project["geometry"].extend(labels)
        self.assertEqual(member_candidates(project), [])

        project = example()
        line = next(e for e in project["geometry"] if e["handle"] == "edge-2-1")
        line["layer"] = "OTHER-MATERIAL"
        self.assertEqual(member_candidates(project), [])

    def test_override_reuses_matched_repeat_as_evidence(self):
        project = example()
        project["planViewOverride"] = "scope-plan-2"
        row, = member_candidates(project)
        self.assertEqual(row["quantity"], 3)
        self.assertEqual(row["scopeId"], "scope-plan-2")
        self.assertEqual(row["lineHandles"], ["edge-2-0", "edge-2-1"])
        self.assertIn("edge-1-0", row["repeatHandles"])

    def test_override_requires_local_geometry_but_allows_a_single_view(self):
        project = example()
        project["scopes"] = [scope for scope in project["scopes"] if scope["id"].endswith("-2")]
        missing = {"edge-2-1"}
        project["geometry"] = [entity for entity in project["geometry"] if entity["handle"] not in missing]
        self.assertEqual(member_candidates(project), [])
        option, = plan_view_options(project)
        self.assertEqual(option["scopeId"], "scope-plan-2")
        project["planViewOverride"] = option["scopeId"]
        self.assertEqual(member_candidates(project), [])
        project["geometry"].append(next(e for e in example()["geometry"] if e["handle"] == "edge-2-1"))
        row, = member_candidates(project)
        self.assertEqual(row["quantity"], 3)
        self.assertEqual(row["repeatHandles"], [])
        self.assertIn("사용자가 선택한 골조 평면도", row["note"])

    def test_renamed_plan_and_sheet_titles_allow_manual_selection(self):
        project = example()
        by_handle = {entity["handle"]: entity for entity in project["geometry"]}
        for scope in project["scopes"]:
            scope["title"] = scope["title"].replace("검증", "프레임")
            scope["kind"] = "detail" if scope["handle"].startswith("sheet") else "plan"
            by_handle[scope["handle"]]["text"] = scope["title"]
        self.assertEqual(len(member_candidates(project)), 1)
        options = plan_view_options(project)
        self.assertEqual([option["scopeId"] for option in options], ["scope-plan-1", "scope-plan-2"])
        project["planViewOverride"] = "scope-plan-2"
        row, = member_candidates(project)
        self.assertEqual((row["scope"], row["quantity"]), ("프레임 평면도", 3))


class PlanViewProjectTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.project_id = "b" * 32
        self.path = self.root / self.project_id
        self.path.mkdir()
        self.store = Projects(self.root, None)
        project = example()
        project["extractionVersion"] = 3
        auto, = member_candidates(project)
        manual = {"id": "reviewed-manual", "status": "approved", "method": "manual-count"}
        project["rows"] = [auto, manual]
        write_json(self.path / "project.json", project)
        # A pre-override legacy project has a reviewed candidate with an edited scope.
        auto.update(status="approved", scope="확인한 시험 범위")
        write_json(self.path / "review.json", [auto, manual])

    def test_mode_changes_preserve_each_views_reviews_and_manual_rows(self):
        selected = self.store.select_plan_view(self.project_id, {"scopeId": "scope-plan-2"})
        active, manual = selected["rows"]
        self.assertEqual((active["scopeId"], active["status"]), ("scope-plan-2", "proposed"))
        self.assertEqual((manual["id"], manual["status"]), ("reviewed-manual", "approved"))
        self.store.review(self.project_id, active["id"], "rejected")
        restarted = Projects(self.root, None)
        self.assertEqual(restarted.get(self.project_id)["planViewOverride"], "scope-plan-2")
        auto = restarted.select_plan_view(self.project_id, {"scopeId": None})
        self.assertIsNone(auto["planViewOverride"])
        self.assertEqual((auto["rows"][0]["status"], auto["rows"][0]["scope"]), ("approved", "확인한 시험 범위"))
        reapplied = restarted.select_plan_view(self.project_id, {"scopeId": "scope-plan-2"})
        self.assertEqual(reapplied["rows"][0]["status"], "rejected")

    def test_invalid_selection_does_not_modify_project(self):
        before = (self.path / "review.json").read_bytes()
        for payload, status in (({}, 400), ({"scopeId": 1}, 400), ({"scopeId": "scope-sheet-1"}, 422)):
            with self.subTest(payload=payload), self.assertRaises(RequestError) as error:
                self.store.select_plan_view(self.project_id, payload)
            self.assertEqual(error.exception.status, status)
        self.assertEqual((self.path / "review.json").read_bytes(), before)

    def test_overlap_rejection_does_not_modify_project(self):
        auto, manual = self.store.get(self.project_id)["rows"]
        manual.update(method="straight-length", lineHandles=["edge-2-0"])
        write_json(self.path / "review.json", [auto, manual])
        before = (self.path / "review.json").read_bytes()
        with self.assertRaises(RequestError) as error:
            self.store.select_plan_view(self.project_id, {"scopeId": "scope-plan-2"})
        self.assertEqual(error.exception.status, 409)
        self.assertEqual((self.path / "review.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
