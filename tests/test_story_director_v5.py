import unittest
from collections import Counter

from core.best_shot_selector import wedding_rejection_reason
from core.editorial_review import inspect_editorial
from core.ending_director import EndingDirector
from core.story_director_v5 import build_director, select_story, near_duplicate
from core.wedding_assembly import build_wedding_assembly_plan


def candidate(asset, tag, scene=0, duration=5000, embedding=None, score=80):
    start = scene*10000
    return {"asset_id":asset,"path":asset+".mp4","filename":asset+".mp4",
            "scene_id":scene,"start_ms":start,"end_ms":start+duration,
            "duration_ms":duration,"score":score,"quality_label":"boa",
            "visual_semantics":{"tags":[{"name":tag,"score":.9}],
                "quality":{},"roles":{"closing_score":.8 if tag=="embrace" else .1},
                "embedding":embedding or []}}


def fixture():
    tags = ["makeup","dress_detail","bride_entrance","ceremony_wide",
            "vows","couple_portrait","embrace","family_moment","party","dance"]
    return [candidate(f"asset-{tag}-{i}",tag) for tag in tags for i in range(6)]


class EditorialV5Tests(unittest.TestCase):
    def test_limits_global_source_and_duplicate_composition(self):
        items=fixture()+[candidate("repeat","vows",i,embedding=[1,0],score=100) for i in range(15)]
        director=build_director({"type":"teaser"},60000)
        selected,report=select_story(items,director,57000,60)
        self.assertTrue(selected)
        self.assertLessEqual(max(Counter(c["asset_id"] for c in selected).values()),2)
        self.assertLessEqual(sum(c["asset_id"]=="repeat" for c in selected),1)
        self.assertTrue(all(c["director_target_duration_ms"]>=1100 for c in selected))
        self.assertTrue(all(c["director_phase"]==c["story_section"] for c in selected))
        self.assertLessEqual(sum(c["director_target_duration_ms"] for c in selected),57000)

    def test_different_files_can_be_near_duplicates(self):
        a=candidate("A","vows",embedding=[1,0])
        b=candidate("B","vows",embedding=[.999,.001])
        self.assertTrue(near_duplicate(a,b))
        self.assertFalse(near_duplicate(a,candidate("C","makeup",embedding=[0,1])))

    def test_short_final_never_beats_sustained_couple(self):
        short=candidate("short","embrace",duration=517,score=100)
        long=candidate("long","embrace",duration=4000,score=60)
        result=EndingDirector().choose([short,long])
        self.assertEqual(result["candidate"]["asset_id"],"long")
        self.assertGreaterEqual(result["hold_ms"],3000)
        self.assertIsNone(EndingDirector().choose([short])["candidate"])

    def test_missing_chapters_are_not_faked(self):
        director=build_director({"type":"teaser"},60000)
        selected,report=select_story([candidate("party","party",i) for i in range(10)],
                                     director,57000,60)
        self.assertTrue(all(c["story_section"]=="festa" for c in selected))
        self.assertGreater(report["body_shortfall_ms"],0)

    def test_reference_ambiguous_roles_are_not_learned(self):
        style={"scenes":[{"duration_ms":84},{"duration_ms":3000}],
               "reference_semantics":{"samples":[{"start_ms":0,"end_ms":3000,"duration_ms":3000,
                   "slot_support":{"preparation":.9,"ceremony":.9}}]*5}}
        director=build_director({"type":"teaser"},60000,style)
        self.assertFalse(director["reference_order_learned"])
        self.assertFalse(director["reference_evidence"])
        self.assertEqual(director["phases"][0]["target_shot_ms"],3000)

    def test_assembly_respects_diversity_and_closing(self):
        items=fixture()
        plan=build_wedding_assembly_plan({"profile":"Casamento","style":"Emocional",
                 "deliverable":{"type":"teaser","target_seconds":60}}, {"assets":[]},
                 {"best_take_candidates":items})
        self.assertEqual(plan["story_builder"],"wedding-story-director-v5")
        self.assertTrue(plan["clips"][-1]["ending_director_selected"])
        self.assertGreaterEqual(plan["clips"][-1]["duration_ms"],3000)
        self.assertLessEqual(plan["estimated_duration_ms"],60000)
        self.assertGreaterEqual(plan["estimated_duration_ms"],54000)
        self.assertGreaterEqual(sum(c["duration_ms"] for c in plan["clips"] if c["story_section"]=="casal"),10000)
        self.assertTrue(all(c["duration_ms"]>=1100 for c in plan["clips"]))
        self.assertEqual(inspect_editorial(plan)["status"],"no_detected_issues")

    def test_critic_detects_failed_ending_and_repeats(self):
        a={**candidate("a","vows",duration=517,embedding=[1,0]),"story_section":"votos_falas"}
        report=inspect_editorial({"clips":[a,a,a],"target_duration_ms":60000,
             "editorial_selection":{"minimum_take_ms":1100,"source_limit":2}})
        self.assertEqual(report["status"],"needs_review")
        self.assertTrue({"short_takes","source_repetition","similar_composition","ending_needs_review","editorial_shortfall"}.issubset({i["code"] for i in report["issues"]}))

    def test_gate_diagnostic_keeps_rejection(self):
        item=candidate("unsafe","party")
        item.update(motion_classification="internal_whip",motion_confidence=.9)
        self.assertEqual(wedding_rejection_reason(item),"internal_whip")


if __name__=="__main__":
    unittest.main()
