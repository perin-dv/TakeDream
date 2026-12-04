"""Reinterpret cached visual evidence without rerunning CLIP or restoring unsafe handles.

CLIP image similarity scores are relative support, not calibrated probabilities of
temporal motion. A trimmed edge event must not be counted twice. Legacy
blurdetect scores were incorrectly mapped from an unbounded scale to [0,1].
"""
from statistics import median

from core.semantic_signals import BAD_ENDING, COUPLE, DETAILS, PREPARATION, quality_risk, scores, strongest

ENGINE = "editorial-evidence-v2"


def calibrate_candidate(raw):
    semantic = raw.get("visual_semantics") or {}
    frames = semantic.get("frame_scores") or []
    # Only calibrate real sampled records. Leave synthetic/older records without
    # frame and motion evidence under the existing conservative gates.
    if not frames or not isinstance(semantic.get("quality"), dict):
        return raw
    item = dict(raw)
    visual = dict(semantic)
    old = dict(semantic["quality"])
    values = scores(raw)

    def persistent(tag):
        return median(float(frame.get(tag, 0) or 0) for frame in frames)

    motion = str(item.get("motion_classification") or "")
    start, end = int(item["start_ms"]), int(item["end_ms"])
    lo, hi = item.get("motion_safe_start_ms"), item.get("motion_safe_end_ms")
    available = min(end, int(hi) if hi is not None else end) - max(start, int(lo) if lo is not None else start)
    trimmed_start = int(item.get("motion_trim_start_ms") or 0) > 0 and lo is not None and int(lo) > start
    trimmed_end = int(item.get("motion_trim_end_ms") or 0) > 0 and hi is not None and int(hi) < end
    trimmed = ((motion == "entry_whip" and trimmed_start)
               or (motion == "exit_whip" and trimmed_end)
               or (motion == "edge_whip_both" and trimmed_start and trimmed_end))
    corroborated = ((motion in ("stable", "continuous_motion") or trimmed)
                    and item.get("motion_internal_spike_samples") == 0
                    and available >= 1100)
    legacy = (item.get("quality_sampled") is True
              and item.get("sharpness_score") == 0
              and item.get("quality_metric") != "blurdetect-pixel-v2")
    if legacy:
        # The old score contains 55% sharpness, which was clamped to zero.
        # Keep exposure/duration contributions and substitute only the existing
        # neutral *unknown* estimate; this is not measured sharpness.
        item["original_quality_score"] = item.get("score")
        item["original_sharpness_score"] = 0
        item["score"] = min(100, round(float(item.get("score") or 0) + .55 * 65, 1))
        item["quality_sampled"] = False
        item["sharpness_score"] = 65.0
        score = item["score"]
        item["quality_label"] = "excelente" if score >= 82 else "boa" if score >= 68 else "utilizavel" if score >= 52 else "fraca"

    adjusted = dict(old)
    if corroborated:
        # Preserve residual uncertainty in ranking; internal spikes and
        # untrimmed edge events do not receive this relief.
        adjusted["whip_score"] = min(.54, persistent("whip_pan") * .65)
        adjusted["shake_score"] = persistent("shaky_camera") * .8
    sharpness = item.get("sharpness_score")
    measured_blur = max(0.0, 1 - float(sharpness)/100) if item.get("quality_sampled") and sharpness is not None else 0.0
    adjusted["motion_blur_score"] = max(persistent("motion_blur") * .85, measured_blur)
    for tag in ("accidental_floor", "accidental_ceiling", "camera_reposition", "operator_transition"):
        adjusted[tag+"_score"] = persistent(tag)
    adjusted["composition_risk_score"] = max(
        persistent("low_value_frame"), persistent("operator_transition"),
        persistent("camera_reposition"), float(old.get("accidental_floor_score") or 0),
        float(old.get("accidental_ceiling_score") or 0),
        max(0.0, float(semantic.get("background_score") or 0)-.18))
    visual["quality"] = adjusted
    item["visual_semantics"] = visual
    risk = quality_risk(item)
    couple = strongest(values, COUPLE)
    symbol = strongest(values, ("ring_detail", "holding_hands", "ceremony_exit", "bouquet_detail"))
    bad = strongest(values, BAD_ENDING)
    opening = max(strongest(values, DETAILS + PREPARATION + ("ceremony_wide",)),
                  couple, values.get("strong_opening_candidate",0))
    visual["roles"] = {
        "opening_score": max(0, opening*(1-risk)-bad*.35),
        "highlight_score": max(couple,values.get("emotional_reaction",0),values.get("kiss",0))*(1-risk),
        "closing_score": max(0,max(couple,symbol)*(1-risk)-bad*.7),
        "hero_score": couple*(1-risk),
    }
    item["editorial_evidence"] = {"engine":ENGINE,"motion_corroborated":corroborated,
                                  "legacy_sharpness_unknown":legacy,
                                  "original_quality":old}
    return item
