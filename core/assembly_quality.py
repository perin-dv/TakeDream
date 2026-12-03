"""Deterministic preflight and post-render evidence for automatic assemblies.

This verifies structural invariants, not subjective cinematic quality.
"""
from collections import defaultdict
from statistics import median


def inspect_assembly(plan, rendered_metadata=None):
    clips = plan.get("clips") or []
    errors, warnings = [], []
    cursor = 0
    durations = []
    sources = defaultdict(list)
    for index, clip in enumerate(clips):
        try:
            start = int(clip["start_ms"])
            end = int(clip["end_ms"])
            duration = int(clip["duration_ms"])
            lower = int(clip["source_start_ms"])
            upper = int(clip["source_end_ms"])
            timeline_start = int(clip["timeline_start_ms"])
            timeline_end = int(clip["timeline_end_ms"])
        except (KeyError, TypeError, ValueError):
            errors.append({"code": "invalid_clip_fields", "clip": index})
            continue
        if not (0 <= lower <= start < end <= upper) or end - start != duration:
            errors.append({"code": "unsafe_source_window", "clip": index})
        if duration <= 0 or timeline_start != cursor or timeline_end != cursor + duration:
            errors.append({"code": "invalid_timeline", "clip": index})
        cursor += duration
        durations.append(duration)
        source = str(clip.get("path") or clip.get("asset_id") or "")
        if not source:
            errors.append({"code": "missing_source", "clip": index})
        else:
            for old_start, old_end, old_index in sources[source]:
                if min(end, old_end) > max(start, old_start):
                    errors.append({"code": "overlapping_source", "clip": index,
                                   "other_clip": old_index})
            sources[source].append((start, end, index))
        if duration < 850:
            warnings.append({"code": "short_take", "clip": index, "duration_ms": duration})
        if clip.get("motion_classification") == "internal_whip" and float(
                clip.get("motion_confidence") or 0) >= 0.42:
            errors.append({"code": "internal_whip", "clip": index})

    if not clips:
        errors.append({"code": "empty_timeline"})
    if cursor != int(plan.get("estimated_duration_ms", -1)):
        errors.append({"code": "duration_mismatch"})
    target = int(plan.get("target_duration_ms") or 0)
    if target and cursor > target:
        errors.append({"code": "target_overrun"})
    if target and target - cursor > max(1500, target * 0.05):
        warnings.append({"code": "material_shortfall", "duration_ms": target - cursor})
    ending = plan.get("ending_director") or {}
    if ending.get("fallback"):
        warnings.append({"code": "ending_not_confirmed", "reason": ending.get("reason")})
    elif ending and clips and not clips[-1].get("ending_director_selected"):
        errors.append({"code": "reserved_ending_missing"})

    rendered = {"status": "not_checked"}
    if isinstance(rendered_metadata, dict):
        seconds = (rendered_metadata.get("container") or {}).get("duration_seconds")
        video = rendered_metadata.get("video") or {}
        if isinstance(seconds, (int, float)) and seconds > 0:
            duration_ms = round(seconds * 1000)
            rendered = {"status": "checked", "duration_ms": duration_ms,
                        "delta_ms": duration_ms - cursor,
                        "width": video.get("width"), "height": video.get("height")}
            if abs(duration_ms - cursor) > max(500, cursor * 0.01):
                errors.append({"code": "render_duration_mismatch", "delta_ms": duration_ms - cursor})
            if not video.get("width") or not video.get("height"):
                errors.append({"code": "render_missing_video"})
        else:
            warnings.append({"code": "render_probe_incomplete"})

    return {
        "engine": "assembly-quality-v1",
        "passed": not errors,
        "scope": "structural_only",
        "errors": errors, "warnings": warnings,
        "clip_count": len(clips), "source_count": len(sources),
        "duration_ms": cursor,
        "median_take_ms": round(median(durations)) if durations else None,
        "short_take_count": sum(value < 850 for value in durations),
        "rendered": rendered,
    }


def repair_timeline_metadata(plan):
    """Repair derived positions only. Never replace or invent footage."""
    from copy import deepcopy

    result = deepcopy(plan)
    clips = result.get("clips") or []
    cursor = 0
    changes = []
    for index, clip in enumerate(clips):
        try:
            start, end = int(clip["start_ms"]), int(clip["end_ms"])
            lower, upper = int(clip["source_start_ms"]), int(clip["source_end_ms"])
        except (KeyError, TypeError, ValueError):
            return deepcopy(plan), []
        if not (0 <= lower <= start < end <= upper):
            return deepcopy(plan), []
        duration = end - start
        expected = {"duration_ms": duration, "timeline_start_ms": cursor,
                    "timeline_end_ms": cursor + duration}
        changed = {key: value for key, value in expected.items() if clip.get(key) != value}
        if changed:
            changes.append({"clip": index, "fields": list(changed)})
            clip.update(changed)
        cursor += duration
    target = int(result.get("target_duration_ms") or 0)
    if not clips or (target and cursor > target):
        return deepcopy(plan), []
    if result.get("estimated_duration_ms") != cursor:
        result["estimated_duration_ms"] = cursor
        changes.append({"field": "estimated_duration_ms"})
    if changes:
        result["duration_shortfall_ms"] = max(0, target - cursor)
    return result, changes
