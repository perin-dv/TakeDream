import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from core.branding_director import choose_background, normalize_branding
from core.processing import ProcessingError
from core.wedding_assembly import build_wedding_assembly_plan
from renderer.multisource_renderer import MultiSourceRenderer, _select_slow_motion_rates


def shot(asset, tag):
    return {"asset_id":asset,"path":asset+".mp4","filename":asset+".mp4",
            "scene_id":1,"start_ms":0,"end_ms":6000,"duration_ms":6000,
            "score":80,"quality_label":"boa","motion_classification":"stable",
            "motion_safe_start_ms":0,"motion_safe_end_ms":6000,
            "visual_semantics":{"tags":[{"name":tag,"score":.9}],"quality":{},
                                "roles":{"closing_score":.8 if tag=="embrace" else .1}}}


class BrandingTests(unittest.TestCase):
    def test_disabled_is_empty(self):
        self.assertEqual(normalize_branding(None),{})
        self.assertEqual(normalize_branding({"intro":{"logo_path":""}}),{})

    def test_requires_actual_png(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"fake.png"
            path.write_bytes(b"not an image")
            with self.assertRaises(ValueError):
                normalize_branding({"intro":{"logo_path":str(path)}})

    def test_background_requires_matching_subject_and_duration(self):
        prefs={"seconds":3,"preference":"details"}
        self.assertEqual(choose_background([shot("party","party"),shot("bouquet","bouquet_detail")],prefs)["asset_id"],"bouquet")
        with self.assertRaises(ProcessingError):
            choose_background([shot("party","party")],prefs)

    def test_reserved_bookends_preserve_sixty_seconds(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"logo.png"
            Image.new("RGBA",(100,40),(255,255,255,128)).save(path)
            tags=["makeup","dress_detail","bride_entrance","ceremony_wide","vows",
                  "couple_portrait","embrace","family_moment","party","dance"]
            items=[shot(f"{tag}-{i}",tag) for tag in tags for i in range(8)]
            plan=build_wedding_assembly_plan({"profile":"Casamento","style":"Emocional",
                     "deliverable":{"type":"teaser","target_seconds":60},
                     "branding":{"intro":{"logo_path":str(path),"seconds":3,"preference":"details"},
                                 "outro":{"logo_path":str(path),"seconds":4,"preference":"couple"}}},
                     {"assets":[]},{"best_take_candidates":items})
            self.assertEqual(plan["estimated_duration_ms"],60000)
            self.assertEqual(plan["clips"][0]["branding"]["slot"],"intro")
            self.assertEqual(plan["clips"][0]["duration_ms"],3000)
            self.assertEqual(plan["clips"][-1]["branding"]["slot"],"outro")
            self.assertEqual(plan["clips"][-1]["duration_ms"],4000)
            self.assertTrue(plan["clips"][-1]["ending_director_selected"])
            self.assertEqual(plan["clips"][0]["source_audio_gain"],0.0)

    def test_overlay_input_index_and_fades(self):
        clip={"path":"source.mp4","start_ms":0,"end_ms":3000,"duration_ms":3000,
              "source_audio_role":"music_priority","source_audio_gain":0,
              "branding":{"logo_path":"logo.png","slot":"intro"}}
        renderer=MultiSourceRenderer(SimpleNamespace(ffmpeg_path="ffmpeg"))
        graph=renderer._build_graph([clip],640,360,[True],None,music_path="music.mp3")
        self.assertIn("[2:v:0]scale=",graph)
        self.assertIn("alpha=1",graph)
        self.assertIn("[basev0][logo0]overlay=",graph)
        cmd=renderer._command([clip],"graph.txt","out.mp4",[],music_path="music.mp3")
        self.assertIn("-loop",cmd)
        self.assertTrue(any(str(a).endswith("logo.png") for a in cmd))

    def test_branding_prefers_native_slow_only_when_fps_allows(self):
        clip={"duration_ms":3000,"branding":{"slot":"outro"},"ending_director_selected":True,
              "source_audio_role":"music_priority","cinematic_speed":"auto"}
        self.assertEqual(_select_slow_motion_rates([clip],[60]),[.6])
        self.assertEqual(_select_slow_motion_rates([clip],[30]),[1.0])


if __name__=="__main__":
    unittest.main()
