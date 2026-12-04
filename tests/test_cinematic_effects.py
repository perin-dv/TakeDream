import unittest

from core.cinematic_effects import change_take_effect, look_filters, plan_cinematic_effects
from core.processing import ProcessingError
from renderer.multisource_renderer import MultiSourceRenderer, _input_window, _select_slow_motion_rates


def clip(**overrides):
    return {"start_ms": 1000, "end_ms": 5000, "duration_ms": 4000,
            "source_audio_role": "music_priority", "source_audio_gain": 0.0,
            "story_section": "casal", **overrides}


class CinematicEffectsTests(unittest.TestCase):
    def test_reference_monochrome_is_sparse_and_protects_dialogue_and_finale(self):
        plan = {"style": "Cinematográfico", "clips": [
            clip(source_audio_role="dialogue"), clip(), clip(),
            clip(ending_director_selected=True)]}
        reference = {"reference_semantics": {"samples": [
            {"color_evidence": {"available": True, "monochrome": i < 2, "warmth": 0}}
            for i in range(4)]}}
        result = plan_cinematic_effects(plan, reference)
        self.assertEqual([c["cinematic_look"] for c in result["clips"]],
                         ["natural", "monochrome", "natural", "natural"])
        self.assertNotIn("cinematic_look", plan["clips"][1])

    def test_no_reference_does_not_invent_monochrome(self):
        result = plan_cinematic_effects({"style": "Highlight", "clips": [clip()]})
        self.assertEqual(result["clips"][0]["cinematic_look"], "natural")

    def test_manual_override_does_not_change_source_or_duration(self):
        plan = {"style": "Cinematográfico", "clips": [clip()]}
        result = change_take_effect(plan, 0, "grain", "normal")
        self.assertEqual(result["clips"][0]["cinematic_look"], "grain")
        self.assertEqual(result["clips"][0]["start_ms"], 1000)
        self.assertEqual(result["clips"][0]["duration_ms"], 4000)
        self.assertEqual(_select_slow_motion_rates(result["clips"], [60]), [1.0])
        self.assertEqual(plan_cinematic_effects(result)["clips"][0]["cinematic_look"], "grain")

    def test_special_speed_protects_dialogue_and_low_fps(self):
        with self.assertRaises(ValueError):
            change_take_effect({"clips": [clip(source_audio_role="dialogue")]}, 0, "natural", "slow")
        with self.assertRaises(ProcessingError):
            _select_slow_motion_rates([clip(cinematic_speed="ramp")], [30])

    def test_ramp_preserves_output_budget_and_mutes_source(self):
        item = clip(cinematic_speed="ramp", cinematic_look="monochrome")
        rates = _select_slow_motion_rates([item], [60])
        self.assertEqual(rates, [.75])
        self.assertEqual(_input_window(item, rates[0]), (1500, 3000))
        graph = MultiSourceRenderer(None)._build_graph([item], 640, 360, [True], None,
                                                       slow_motion_rates=rates)
        self.assertIn("5/3-(PTS-STARTPTS)*TB/(3*3.000000)", graph)
        self.assertIn("trim=duration=4.000000", graph)
        self.assertIn("hue=s=0", graph)
        self.assertIn("anullsrc", graph)

    def test_look_filters_are_explicit_and_natural_is_unchanged(self):
        self.assertEqual(look_filters("natural", 4), [])
        self.assertIn("hue=s=0", look_filters("monochrome", 4))
        self.assertIn("noise=alls=5:allf=t", look_filters("grain", 4))
        self.assertTrue(any("color=white" in f for f in look_filters("light_leak", 4)))
        self.assertTrue(any("fade=t=out" in f for f in look_filters("fade", 4)))


if __name__ == "__main__":
    unittest.main()
