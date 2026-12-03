import unittest

from core.assembly_quality import inspect_assembly
from core.reference_semantics import analyze_reference_semantics, reference_slot_pacing
from core.reference_story_director import arrange_candidates_by_reference
from media.visual_analyzer import _is_flash_triplet


def clip(start=0, end=2000, timeline=0, path="a.mp4", **extra):
    duration = end - start
    return {"path": path, "asset_id": path, "start_ms": start, "end_ms": end,
            "duration_ms": duration, "source_start_ms": 0, "source_end_ms": 10000,
            "timeline_start_ms": timeline, "timeline_end_ms": timeline + duration,
            **extra}


class SceneV2Tests(unittest.TestCase):
    def test_flash_returns_to_original_image(self):
        before = bytes([50, 100, 80, 110] * 144)
        after = bytes([53, 103, 83, 113] * 144)
        middle = bytes([200] * 576)
        self.assertTrue(_is_flash_triplet(before, middle, after))

    def test_bright_real_cut_is_retained(self):
        before = bytes([50, 100, 80, 110] * 144)
        after = bytes([150, 100, 20, 30] * 144)
        middle = bytes([200] * 576)
        self.assertFalse(_is_flash_triplet(before, middle, after))
        self.assertFalse(_is_flash_triplet(b"", middle, after))


class ReferenceSemanticTests(unittest.TestCase):
    def test_role_cadence_requires_multiple_actual_samples(self):
        class Model:
            identity = {"name": "test"}
            def analyze(self, frames, cancel=None):
                return {"scores": {"makeup": 0.8}}
        def extract(item, directory, ffmpeg_path, cancel=None):
            return ["fixture"], [item["start_ms"]]
        style = {"duration_ms": 9000, "scenes": [
            {"start_ms": 0, "end_ms": 3000, "duration_ms": 3000},
            {"start_ms": 3000, "end_ms": 9000, "duration_ms": 6000},
        ]}
        result = analyze_reference_semantics("fixture.mp4", style, None,
                                             model=Model(), frame_extractor=extract)
        style["reference_semantics"] = result
        self.assertEqual(result["sample_count"], 2)
        self.assertEqual(reference_slot_pacing(style, "preparation", 0, 1),
                         {"sample_count": 2, "median_shot_ms": 4500})
        self.assertIsNone(reference_slot_pacing(style, "ceremony", 0, 1))


class QualityControlTests(unittest.TestCase):
    def test_valid_plan_and_render(self):
        plan = {"clips": [clip(), clip(path="b.mp4", timeline=2000)],
                "estimated_duration_ms": 4000, "target_duration_ms": 4000}
        report = inspect_assembly(plan, {"container": {"duration_seconds": 4},
                                        "video": {"width": 1920, "height": 1080}})
        self.assertTrue(report["passed"])
        self.assertEqual(report["rendered"]["status"], "checked")

    def test_invalid_bounds_overlap_and_render_are_reported(self):
        plan = {"clips": [clip(), clip(1000, 3000, timeline=2000, source_end_ms=2500)],
                "estimated_duration_ms": 4000, "target_duration_ms": 4000}
        report = inspect_assembly(plan, {"container": {"duration_seconds": 3},
                                        "video": {"width": 1920, "height": 1080}})
        self.assertFalse(report["passed"])
        codes = {item["code"] for item in report["errors"]}
        self.assertTrue({"unsafe_source_window", "overlapping_source",
                         "render_duration_mismatch"}.issubset(codes))

    def test_reference_selector_rejects_internal_whip_and_overlaps(self):
        def candidate(start, end, scene, score, **extra):
            return {**clip(start, end), "scene_id": scene, "score": score,
                    "quality_label": "boa", **extra}
        candidates = [
            candidate(0, 3000, 0, 99, motion_classification="internal_whip",
                      motion_confidence=0.9),
            candidate(0, 3000, 1, 80),
            candidate(1000, 4000, 2, 79),
            candidate(4000, 7000, 3, 78),
        ]
        director = {"phases": [{"key": "preparation", "desired_shots": 3,
                                 "topic_repeat_limit": 3}]}
        result = arrange_candidates_by_reference(candidates, [{"id": "a.mp4"}],
                                                 director, 3)
        self.assertEqual({item["scene_id"] for item in result}, {1, 3})


if __name__ == "__main__":
    unittest.main()
