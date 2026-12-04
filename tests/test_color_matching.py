import unittest
from core.color_matching import apply_color_batch, color_filters, match_colors, scope_indices
from renderer.multisource_renderer import MultiSourceRenderer


def clip(path, phase="cerimonia", temp=0, light=140, **extra):
    return {"path": path, "duration_ms": 3000, "story_section": phase,
            "color_evidence": {"available": True, "temperature": temp,
            "tint": 0, "luma": light, "scene_luma": light}, **extra}


class ColorMatchingTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"clips": [clip("a.mp4", temp=20), clip("b.mp4", temp=-20),
                               clip("a.mp4", light=40), clip("c.mp4", phase="festa", light=40)]}

    def test_matching_is_bounded_and_does_not_mix_light_bands(self):
        result = match_colors(self.plan)
        self.assertEqual(result["clips"][0]["color_match"]["temperature"], -.06)
        self.assertEqual(result["clips"][1]["color_match"]["temperature"], .06)
        self.assertEqual(result["clips"][2]["color_match"], {})
        self.assertEqual(result["clips"][3]["color_match"], {})
        self.assertNotIn("color_match", self.plan["clips"][0])

    def test_no_evidence_never_fabricates_correction(self):
        self.plan["clips"][1]["color_evidence"] = {"available": False}
        result = match_colors(self.plan)
        self.assertEqual(result["clips"][0]["color_match"], {})
        self.assertEqual(result["clips"][1]["color_match"], {})

    def test_scope_all_source_scene_and_selected(self):
        self.assertEqual(scope_indices(self.plan, "all", 0), [0,1,2,3])
        self.assertEqual(scope_indices(self.plan, "source", 0), [0,2])
        self.assertEqual(scope_indices(self.plan, "scene", 0), [0,1,2])
        self.assertEqual(scope_indices(self.plan, "selected", 1), [1])

    def test_verified_camera_id_groups_separate_files(self):
        self.plan["clips"][0]["camera_id"] = "A"
        self.plan["clips"][1]["camera_id"] = "A"
        self.assertEqual(scope_indices(self.plan, "source", 0), [0,1])

    def test_batch_look_preserves_other_takes_and_duration(self):
        result = apply_color_batch(self.plan, {"scope":"source", "index":0,
                    "match":True, "look":"warm", "controls":{"temperature":47,"saturation":500}})
        for i in (0,2):
            self.assertEqual(result["clips"][i]["cinematic_look"], "warm")
            self.assertEqual(result["clips"][i]["color_manual"]["temperature"], 47)
            self.assertEqual(result["clips"][i]["color_manual"]["saturation"], 100)
            self.assertEqual(result["clips"][i]["duration_ms"], 3000)
        self.assertNotIn("color_manual", result["clips"][1])
        self.assertNotIn("color_manual", self.plan["clips"][0])

    def test_disable_matching_and_reset_is_identity(self):
        result = apply_color_batch(self.plan, {"scope":"all", "match":False,
                    "look":"natural", "controls":{}})
        self.assertTrue(all(color_filters(c) == [] for c in result["clips"]))
        self.assertTrue(all(c["cinematic_look"] == "natural" for c in result["clips"]))

    def test_color_correction_precedes_creative_look(self):
        item = clip("a.mp4", cinematic_look="monochrome", color_manual={"temperature":47})
        graph = MultiSourceRenderer(None)._build_graph([item], 640, 360, [False], None)
        self.assertIn("colorbalance=", graph)
        self.assertIn("hue=s=0", graph)
        self.assertLess(graph.index("colorbalance="), graph.index("hue=s=0"))
        self.assertIn("trim=duration=3.000000", graph)


if __name__ == "__main__":
    unittest.main()
