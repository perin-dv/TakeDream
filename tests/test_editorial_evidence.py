import unittest

from core.best_shot_selector import wedding_rejection_reason
from core.editorial_evidence import calibrate_candidate
from core.wedding_assembly import build_wedding_assembly_plan
from media.visual_analyzer import score_visual_sample


def shot(asset, tag, *, motion="entry_whip", spikes=0, trimmed=True):
    frames = [{tag:.9,"whip_pan":.42,"shaky_camera":.35,"motion_blur":.35,
               "low_value_frame":.15,"operator_transition":.2,
               "camera_reposition":.05,"accidental_floor":.05,"accidental_ceiling":.05} for _ in range(3)]
    return {"asset_id":asset,"path":asset+".mp4","filename":asset+".mp4",
            "scene_id":0,"start_ms":0,"end_ms":5500,"duration_ms":5500,
            "score":37.5,"quality_label":"fraca","quality_sampled":True,"sharpness_score":0,
            "motion_classification":motion,"motion_confidence":.95,
            "motion_internal_spike_samples":spikes,
            "motion_safe_start_ms":500 if trimmed else 0,"motion_safe_end_ms":5500,
            "motion_trim_start_ms":500 if trimmed else 0,"motion_trim_end_ms":0,
            "visual_semantics":{"tags":[{"name":tag,"score":.9}],
                "frame_scores":frames,"quality":{"whip_score":.95,"motion_blur_score":1,
                "shake_score":.35,"composition_risk_score":.2},
                "roles":{"closing_score":0},"embedding":[]}}


class EvidenceRegressionTests(unittest.TestCase):
    def test_pixel_width_is_not_normalized_probability(self):
        sharp=score_visual_sample(yavg=110,blur=4.15,duration_ms=3000)
        blurred=score_visual_sample(yavg=110,blur=16.4,duration_ms=3000)
        self.assertGreater(sharp["sharpness_score"],70)
        self.assertGreater(sharp["sharpness_score"],blurred["sharpness_score"])
        self.assertEqual(sharp["quality_metric"],"blurdetect-pixel-v2")

    def test_trimmed_edge_not_counted_twice_and_old_zero_is_unknown(self):
        raw=shot("edge","makeup")
        self.assertEqual(wedding_rejection_reason(raw),"visual_whip")
        corrected=calibrate_candidate(raw)
        self.assertIsNone(wedding_rejection_reason(corrected))
        self.assertEqual(corrected["motion_safe_start_ms"],500)
        self.assertTrue(corrected["editorial_evidence"]["legacy_sharpness_unknown"])
        self.assertFalse(corrected["quality_sampled"])
        self.assertEqual(raw["sharpness_score"],0)
        self.assertEqual(raw["visual_semantics"]["quality"]["whip_score"],.95)

    def test_confirmed_internal_whip_still_rejected(self):
        item=calibrate_candidate(shot("internal","makeup",motion="internal_whip",spikes=3))
        self.assertEqual(wedding_rejection_reason(item),"internal_whip")

    def test_untrimmed_edge_and_residual_spike_remain_rejected(self):
        for raw in (shot("untrimmed","makeup",trimmed=False),shot("spike","makeup",spikes=2)):
            self.assertEqual(wedding_rejection_reason(calibrate_candidate(raw)),"visual_whip")

    def test_new_measured_zero_is_not_replaced_by_legacy_estimate(self):
        raw=shot("new","makeup")
        raw["quality_metric"]="blurdetect-pixel-v2"
        corrected=calibrate_candidate(raw)
        self.assertFalse(corrected["editorial_evidence"]["legacy_sharpness_unknown"])
        self.assertEqual(corrected["sharpness_score"],0)
        self.assertEqual(wedding_rejection_reason(corrected),"visual_blur")

    def test_single_frame_floor_evidence_is_not_erased(self):
        raw=shot("floor","makeup")
        raw["visual_semantics"]["quality"]["accidental_floor_score"]=.92
        self.assertEqual(wedding_rejection_reason(calibrate_candidate(raw)),"visual_composition")

    def test_cached_candidate_recovery_fills_sixty_second_plan(self):
        tags=["makeup","dress_detail","bride_entrance","ceremony_wide","vows",
              "couple_portrait","embrace","family_moment","party","dance"]
        items=[shot(f"{tag}-{i}",tag) for tag in tags for i in range(6)]
        items.append(shot("internal","embrace",motion="internal_whip",spikes=4))
        project={"profile":"Casamento","style":"Emocional",
                 "deliverable":{"type":"teaser","target_seconds":60}}
        plan=build_wedding_assembly_plan(project,{"assets":[]},{"best_take_candidates":items})
        self.assertEqual(plan["estimated_duration_ms"],60000)
        self.assertEqual(plan["candidate_gate"]["reasons"]["internal_whip"],1)
        self.assertEqual(plan["candidate_gate"]["calibration"]["legacy_sharpness_unknown"],61)
        self.assertTrue(all(c["start_ms"]>=500 for c in plan["clips"]))
        self.assertTrue(all(c["asset_id"]!="internal" for c in plan["clips"]))
        self.assertTrue(plan["clips"][-1]["ending_director_selected"])


if __name__=="__main__":
    unittest.main()
