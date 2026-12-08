"""Measured output checks and conservative candidate replacement.

A sampled CLIP tag is not evidence of exact identity or action. Automatic
replacement requires shared event-role evidence and matching duration.
"""
import re
from copy import deepcopy

from core.assembly_revision import replace_take
from core.best_shot_selector import is_usable_wedding_candidate, candidate_selection_score
from core.processing import check_cancelled
from core.semantic_signals import scores, quality_risk
from media.process import run_media

_BLACK = re.compile(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)")
_VOLUME = re.compile(r"(mean_volume|max_volume):\s*(-?(?:[0-9.]+|inf))\s*dB")


def parse_render_quality(text):
    intervals = [{"start_ms": round(float(a)*1000), "end_ms": round(float(b)*1000),
                  "duration_ms": round(float(d)*1000)} for a,b,d in _BLACK.findall(text)]
    volume = {key: float(value) if value != "-inf" else -100.0
              for key,value in _VOLUME.findall(text)}
    return {"status": "measured", "black_intervals": intervals,
            "black_duration_ms": sum(i["duration_ms"] for i in intervals),
            "audio_volume_dbfs": volume,
            "scope": "black_frames_and_pcm_peak_mean_not_subjective_quality"}


def measure_render_quality(ffmpeg_path, source, *, audio_present=True, cancel=None, runner=run_media):
    command = [str(ffmpeg_path), "-hide_banner", "-nostdin", "-v", "info",
               "-i", str(source), "-map", "0:v:0",
               "-vf", "scale=320:-2,blackdetect=d=0.5:pix_th=0.08:pic_th=0.98"]
    if audio_present:
        command += ["-map", "0:a:0", "-af", "volumedetect"]
    else:
        command += ["-an"]
    command += ["-f", "null", "-"]
    check_cancelled(cancel)
    stdout, stderr = runner(command, cancel=cancel, timeout=900)
    return parse_render_quality(stdout + "\n" + stderr)


def propose_black_repair(plan, measurement, candidates):
    """At most one replacement; preserve dialogue, closing and intentional edge fades."""
    if measurement.get("status") != "measured":
        return None
    intervals = measurement.get("black_intervals") or []
    for index, clip in enumerate(plan.get("clips") or []):
        if clip.get("branding") or clip.get("ending_director_selected") or clip.get("source_audio_role") == "dialogue":
            continue
        if not any(clip["timeline_start_ms"] + 250 <= item["start_ms"]
                   and item["end_ms"] <= clip["timeline_end_ms"] - 250
                   and item["duration_ms"] >= 700 for item in intervals):
            continue
        values = scores(clip)
        # Require shared supported content tags, not generic technical labels.
        allowed = {key for key,value in values.items() if value >= .35
                   and not any(part in key for part in (
                       "risk", "shaky", "whip", "blur", "low_value", "accidental",
                       "reposition", "transition", "repeated", "candidate", "guests"))}
        if not allowed:
            continue
        alternatives = []
        for candidate in candidates:
            if not is_usable_wedding_candidate(candidate) or quality_risk(candidate) >= .35:
                continue
            if candidate.get("asset_id") == clip.get("asset_id"):
                continue
            tags = scores(candidate)
            match = max((tags.get(tag, 0.0) for tag in allowed), default=0.0)
            if match < .35:
                continue
            alternatives.append((match * 100 + candidate_selection_score(candidate), candidate))
        for _, candidate in sorted(alternatives, key=lambda pair: pair[0], reverse=True):
            try:
                revised = replace_take(plan, index, candidate)
            except (ValueError, KeyError, TypeError):
                continue
            changed = revised["clips"][index]
            changed.pop("manual_replacement", None)
            changed["automatic_replacement"] = True
            return {"plan": revised, "clip_index": index, "reason": "measured_internal_black_frames",
                    "original_asset": clip.get("asset_id"), "replacement_asset": changed.get("asset_id")}
    return None
