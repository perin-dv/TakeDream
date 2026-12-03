import unittest
from pathlib import Path

from core.assembly_quality import repair_timeline_metadata
from core.global_edit_planner import fit_story_budget
from core.review_pipeline import _resolve_source as review_source
from core.export_pipeline import _resolve_source as export_source
from editor.edit_plan import build_assembly_review_plan
from editor.review import remove_segment, restore_cut


def clip(phase, index, duration=4000):
    return {
        "path": f"camera-{index}.mp4", "filename": f"camera-{index}.mp4",
        "start_ms": 1000, "end_ms": 1000 + duration, "duration_ms": duration,
        "source_start_ms": 0, "source_end_ms": 10000,
        "director_phase": phase, "score": 80,
        "timeline_start_ms": index * duration,
        "timeline_end_ms": (index + 1) * duration,
    }


class GlobalEditPlannerTests(unittest.TestCase):
    def test_budget_preserves_late_story_phases(self):
        clips = [clip(phase, i) for i, phase in enumerate(
            ["opening", "opening", "preparation", "ceremony", "couple"])]
        selected, report = fit_story_budget(clips, 10000)
        self.assertEqual(sum(c["duration_ms"] for c in selected), 10000)
        self.assertEqual({c["director_phase"] for c in selected},
                         {"opening", "preparation", "ceremony", "couple"})
        self.assertEqual(clips[0]["duration_ms"], 4000)
        self.assertEqual(report["trimmed_ms"], 10000)
        self.assertTrue(all(1000 <= c["start_ms"] < c["end_ms"] <= 5000
                            for c in selected))

    def test_shortfall_does_not_invent_footage(self):
        clips = [clip("opening", 0)]
        selected, report = fit_story_budget(clips, 10000)
        self.assertEqual(selected, clips)
        self.assertEqual(report["trimmed_ms"], 0)


class AssemblyTimelineTests(unittest.TestCase):
    def test_take_segments_are_independently_removable_and_restorable(self):
        assembly = {"profile": "Casamento", "estimated_duration_ms": 12000,
                    "clips": [clip("opening", 0), clip("ceremony", 1), clip("couple", 2)]}
        plan = build_assembly_review_plan(assembly)
        self.assertEqual(len(plan["segments"]), 3)
        self.assertEqual(plan["source_kind"], "assembly_base")
        revised = remove_segment(plan, 1)
        self.assertEqual(revised["stats"]["estimated_duration_ms"], 8000)
        restored = restore_cut(revised, 1)
        self.assertEqual(restored["stats"]["estimated_duration_ms"], 12000)
        self.assertEqual(plan["segments"][1]["action"], "keep")

    def test_review_and_export_use_base_montage(self):
        root = Path("project")
        project = {"source": {"original_path": "camera.mp4"},
                   "review_source_path": "output/wedding_assembly_base.mp4",
                   "output_path": "output/edited-review.mp4"}
        for resolve in (review_source, export_source):
            self.assertEqual(resolve(root, project),
                             root / "output/wedding_assembly_base.mp4")
            self.assertEqual(resolve(root, {"source": project["source"]}),
                             root / "camera.mp4")

    def test_safe_metadata_repair_and_refusal_of_unsafe_source(self):
        a, b = clip("opening", 0), clip("couple", 1)
        b["timeline_start_ms"] = 123
        plan = {"clips": [a, b], "estimated_duration_ms": 7000,
                "target_duration_ms": 8000}
        fixed, repairs = repair_timeline_metadata(plan)
        self.assertTrue(repairs)
        self.assertEqual(fixed["clips"][1]["timeline_start_ms"], 4000)
        self.assertEqual(fixed["estimated_duration_ms"], 8000)
        self.assertEqual(plan["clips"][1]["timeline_start_ms"], 123)
        b["end_ms"] = 11000
        unchanged, repairs = repair_timeline_metadata(plan)
        self.assertEqual(unchanged, plan)
        self.assertEqual(repairs, [])


if __name__ == "__main__":
    unittest.main()
