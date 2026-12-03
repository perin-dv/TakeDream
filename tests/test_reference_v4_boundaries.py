import unittest

from core.wedding_assembly import _snap_selected_boundaries


def clip(start=1000, end=3000, **extra):
    return {"start_ms": start, "end_ms": end, "duration_ms": end - start,
            "source_start_ms": 500, "source_end_ms": 4000, **extra}


class ReferenceV4BoundariesTests(unittest.TestCase):
    def test_align_preserves_duration_and_rebuilds_timeline(self):
        clips = [clip(), clip()]
        count = _snap_selected_boundaries(
            clips, {"music_snap_enabled": True, "cut_points_ms": [2200]})
        self.assertEqual(count, 1)
        self.assertEqual(clips[0]["end_ms"], 3200)
        self.assertEqual(clips[1]["start_ms"], 1200)
        self.assertEqual(clips[1]["timeline_start_ms"], 2200)
        self.assertEqual(clips[1]["timeline_end_ms"], 4000)

    def test_no_extension_outside_safe_source(self):
        clips = [clip(source_end_ms=3000), clip()]
        self.assertEqual(_snap_selected_boundaries(
            clips, {"music_snap_enabled": True, "cut_points_ms": [2200]}), 0)
        self.assertEqual(clips[0]["end_ms"], 3000)

    def test_reserved_ending_is_not_moved(self):
        clips = [clip(), clip(ending_director_selected=True)]
        self.assertEqual(_snap_selected_boundaries(
            clips, {"music_snap_enabled": True, "cut_points_ms": [2200]}), 0)


if __name__ == "__main__":
    unittest.main()
