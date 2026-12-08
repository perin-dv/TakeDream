from collections import Counter
from pathlib import Path
from uuid import uuid4

from core.assembly_quality import inspect_assembly, repair_timeline_metadata
from core.global_edit_planner import fit_story_budget
from core.story_director_v5 import build_director as build_editorial_director, select_story as select_editorial_story
from core.cinematic_effects import plan_cinematic_effects
from core.color_matching import match_colors, measure_selected_takes
from core.debutante_story import build_debutante_director, choose_debutante_ending, select_debutante_story
from core.editorial_quality import measure_render_quality, propose_black_repair
from core.editorial_review import inspect_editorial
from core.editorial_evidence import calibrate_candidate
from core.branding_director import normalize_branding, choose_background, mark_branding
from core.batch_visual_analysis import (
    BATCH_VISUAL_ANALYSIS_PATH,
    MOTION_GATE_SCHEMA,
    BatchVisualAnalysisPipeline,
)
from core.deliverables import normalize_deliverable
from core.best_shot_selector import is_usable_wedding_candidate, source_too_close, wedding_rejection_reason
from core.ending_director import EndingDirector
from core.visual_semantics import VisualSemanticsPipeline, candidate_key
from core.semantic_signals import build_semantic_director
from core.media_library import asset_from_path, load_media_library
from core.music_pipeline import MusicAnalysisPipeline
from core.processing import ProcessingCancelled, ProcessingError, check_cancelled
from core.project_manager import ProjectManager
from core.reference_pipeline import ReferenceAnalysisPipeline
from core.reference_story_director import (
    arrange_candidates_by_reference,
    build_reference_story_director,
)
from core.storage import read_json, write_json
from core.wedding_story import (
    STORY_LABELS,
    STORY_ORDER,
    build_story_candidate_plan,
)
from editor.edit_plan import build_assembly_review_plan
from editor.reference_mapping import map_reference_timing
from media.ffmpeg_tools import FFmpegTools
from media.visual_analyzer import SCENE_ENGINE
from profiles import get_style_preset
from renderer.multisource_renderer import MultiSourceRenderer


WEDDING_ASSEMBLY_PLAN_PATH = "decisions/wedding_assembly_plan.json"
WEDDING_ASSEMBLY_OUTPUT = "output/wedding_assembly_base.mp4"
REFERENCE_TIMING_PATH = "decisions/reference_timing.json"
REFERENCE_STORY_DIRECTOR_PATH = "decisions/reference_story_director.json"


def _max_clips(deliverable_type):
    return {
        "teaser": 60,
        "trailer": 140,
        "film": 260,
        "custom": 180,
    }.get(deliverable_type, 140)


def _base_clip_ms(deliverable):
    average = float(deliverable.get("average_shot_seconds", 2.8) or 2.8)
    multiplier = 1.8 if deliverable.get("preserve_long_form") else 1.6
    return max(1200, int(round(average * multiplier * 1000)))


def _safe_motion_bounds(candidate, raw_start, raw_end):
    safe_start = candidate.get("motion_safe_start_ms")
    safe_end = candidate.get("motion_safe_end_ms")
    try:
        safe_start = int(safe_start)
    except (TypeError, ValueError):
        safe_start = raw_start
    try:
        safe_end = int(safe_end)
    except (TypeError, ValueError):
        safe_end = raw_end

    safe_start = max(raw_start, min(safe_start, raw_end))
    safe_end = max(raw_start, min(safe_end, raw_end))
    if safe_end - safe_start < 500:
        # A short safe window must never restore known unsafe edges.
        return safe_start, safe_start
    return safe_start, safe_end


def _window(candidate, wanted_ms):
    raw_start = int(candidate.get("start_ms", 0) or 0)
    raw_end = int(candidate.get("end_ms", raw_start) or raw_start)
    safe_start, safe_end = _safe_motion_bounds(candidate, raw_start, raw_end)

    start = safe_start
    end = safe_end
    available = max(0, end - start)
    wanted = max(0, min(int(wanted_ms), available))
    if wanted <= 0:
        return None

    if wanted < available:
        offset = int((available - wanted) / 2)
        start += offset
        end = start + wanted

    trim_start_ms = max(0, safe_start - raw_start)
    trim_end_ms = max(0, raw_end - safe_end)

    return {
        "asset_id": candidate.get("asset_id"),
        "filename": candidate.get("filename"),
        "path": candidate.get("path"),
        "category_hint": candidate.get("category_hint") or "nao_classificado",
        "story_section": candidate.get("story_section") or "nao_classificado",
        "semantic_story_section": candidate.get("semantic_story_section"),
        "semantic_confidence": candidate.get("semantic_confidence", 0.0),
        "semantic_evidence": list(candidate.get("semantic_evidence") or []),
        "visual_semantics": candidate.get("visual_semantics"),
        "editorial_evidence": candidate.get("editorial_evidence"),
        "semantic_slot": candidate.get("semantic_slot"),
        "ending_director_selected": candidate.get("ending_director_selected", False),
        "scene_id": candidate.get("scene_id"),
        "raw_source_start_ms": raw_start,
        "raw_source_end_ms": raw_end,
        "source_start_ms": safe_start,
        "source_end_ms": safe_end,
        "start_ms": start,
        "end_ms": end,
        "duration_ms": end - start,
        "source_duration_ms": available,
        "score": float(candidate.get("score", 0) or 0),
        "quality_label": candidate.get("quality_label"),
        "audio_present": candidate.get("audio_present"),
        "motion_gate_applied": bool(trim_start_ms or trim_end_ms),
        "motion_classification": candidate.get("motion_classification"),
        "motion_confidence": float(candidate.get("motion_confidence", 0.0) or 0.0),
        "motion_trim_start_ms": trim_start_ms,
        "motion_trim_end_ms": trim_end_ms,
        "motion_trim_total_ms": trim_start_ms + trim_end_ms,
        "motion_median": candidate.get("motion_median"),
        "motion_peak": candidate.get("motion_peak"),
        "director_phase": candidate.get("director_phase"),
        "director_phase_label": candidate.get("director_phase_label"),
        "director_target_duration_ms": candidate.get("director_target_duration_ms"),
        "director_reference_semantic_pacing": candidate.get("director_reference_semantic_pacing"),
        "director_audio_intent": candidate.get("director_audio_intent"),
        "director_reference_energy": candidate.get("director_reference_energy"),
        "zoom_scale": 1.0,
    }


def _reference_durations(reference_timing):
    if not isinstance(reference_timing, dict):
        return []
    shots = reference_timing.get("shots")
    if not isinstance(shots, list):
        return []
    values = []
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        try:
            duration = int(shot.get("duration_ms", 0))
        except (TypeError, ValueError):
            continue
        if duration >= 500:
            values.append(duration)
    return values


def _reference_wanted_ms(timing_durations, index, fallback_ms):
    if not timing_durations:
        return fallback_ms
    return timing_durations[index % len(timing_durations)]


def _fallback_candidates(library):
    candidates = []
    for asset in library.get("assets", []):
        seconds = asset.get("duration_seconds")
        if not isinstance(seconds, (int, float)) or seconds <= 0:
            continue
        duration_ms = int(round(seconds * 1000))
        candidates.append(
            {
                "asset_id": asset.get("id"),
                "filename": asset.get("filename"),
                "path": asset.get("path"),
                "category_hint": asset.get("category_hint"),
                "audio_present": asset.get("audio_present"),
                "scene_id": 0,
                "start_ms": 0,
                "end_ms": duration_ms,
                "duration_ms": duration_ms,
                "score": float(asset.get("quality_average") or 60.0),
                "quality_label": "fallback",
            }
        )
    return candidates


def _valid_candidates(batch_summary, library):
    raw = batch_summary.get("best_take_candidates", []) if isinstance(batch_summary, dict) else []
    candidates = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        start = item.get("start_ms")
        end = item.get("end_ms")
        if not path or type(start) is not int or type(end) is not int or end - start < 500:
            continue
        candidates.append(dict(item))
    return candidates or _fallback_candidates(library)


def _story_section_summary(story, final_clips):
    stats = []
    source_stats = {
        item.get("key"): dict(item)
        for item in story.get("section_stats", [])
        if isinstance(item, dict) and item.get("key")
    }
    actual = {}
    counts = {}
    for clip in final_clips:
        section = clip.get("story_section") or "nao_classificado"
        actual[section] = actual.get(section, 0) + int(clip.get("duration_ms", 0) or 0)
        counts[section] = counts.get(section, 0) + 1

    for section in STORY_ORDER:
        item = source_stats.get(
            section,
            {
                "key": section,
                "label": STORY_LABELS.get(section, section),
                "budget_ms": 0,
                "candidate_count": 0,
                "selected_count": 0,
            },
        )
        item["actual_ms"] = actual.get(section, 0)
        item["clip_count"] = counts.get(section, 0)
        stats.append(item)

    if actual.get("nao_classificado", 0) > 0:
        stats.append(
            {
                "key": "nao_classificado",
                "label": STORY_LABELS["nao_classificado"],
                "budget_ms": 0,
                "estimated_ms": 0,
                "candidate_count": story.get("unclassified_candidates", 0),
                "selected_count": counts.get("nao_classificado", 0),
                "actual_ms": actual.get("nao_classificado", 0),
                "clip_count": counts.get("nao_classificado", 0),
            }
        )
    return stats


def _director_phase_summary(director, final_clips):
    if not isinstance(director, dict):
        return []
    totals = {}
    counts = {}
    for clip in final_clips:
        key = clip.get("director_phase") or "sem_fase"
        totals[key] = totals.get(key, 0) + int(clip.get("duration_ms", 0) or 0)
        counts[key] = counts.get(key, 0) + 1
    result = []
    for phase in director.get("phases", []) or []:
        key = phase.get("key")
        result.append(
            {
                "key": key,
                "label": phase.get("label"),
                "budget_ms": phase.get("budget_ms", 0),
                "actual_ms": totals.get(key, 0),
                "clip_count": counts.get(key, 0),
                "target_shot_ms": phase.get("target_shot_ms"),
                "reference_energy": phase.get("reference_energy"),
                "reference_semantic_pacing": phase.get("reference_semantic_pacing"),
            }
        )
    if totals.get("chronology_fill"):
        result.append(
            {
                "key": "chronology_fill",
                "label": "Complemento cronológico",
                "budget_ms": 0,
                "actual_ms": totals["chronology_fill"],
                "clip_count": counts.get("chronology_fill", 0),
            }
        )
    return result


def _apply_source_audio_policy(clips, project):
    """Só deixa a trilha abaixar quando existe evidência real de fala."""
    has_music = bool(project.get("music_source_path"))
    for clip in clips:
        if not has_music:
            clip["source_audio_gain"] = 1.0
            clip["source_audio_role"] = "original"
            continue

        section = clip.get("story_section") or "nao_classificado"
        evidence = " ".join(
            str(item).lower() for item in (clip.get("semantic_evidence") or [])
        )
        has_speech_evidence = (
            "fala/transcrição" in evidence
            or "fala/transcricao" in evidence
            or section == "votos_falas"
        )
        if project.get("profile") == "15 Anos":
            has_speech_evidence = False
        if has_speech_evidence:
            clip["source_audio_gain"] = 1.0
            clip["source_audio_role"] = "dialogue"
        else:
            clip["source_audio_gain"] = 0.0
            clip["source_audio_role"] = "music_priority"


def _expand_selected_clips(selected, target_ms, director_applied):
    accumulated = sum(int(clip["duration_ms"]) for clip in selected)
    if accumulated >= target_ms:
        return accumulated

    remaining = target_ms - accumulated
    for clip in selected:
        available_extra = max(0, clip["source_duration_ms"] - clip["duration_ms"])
        if available_extra <= 0:
            continue

        if director_applied:
            target = int(clip.get("director_target_duration_ms", 0) or clip["duration_ms"])
            max_duration = min(
                clip["source_duration_ms"],
                max(clip["duration_ms"], int(target * 1.35)),
            )
            available_extra = min(
                available_extra,
                max(0, max_duration - clip["duration_ms"]),
            )
            if available_extra <= 0:
                continue

        extra = min(available_extra, remaining)
        source_start = clip["source_start_ms"]
        source_end = clip["source_end_ms"]
        wanted = clip["duration_ms"] + extra
        offset = max(0, int((clip["source_duration_ms"] - wanted) / 2))
        clip["start_ms"] = source_start + offset
        clip["end_ms"] = min(source_end, clip["start_ms"] + wanted)
        actual_extra = (clip["end_ms"] - clip["start_ms"]) - clip["duration_ms"]
        clip["duration_ms"] = clip["end_ms"] - clip["start_ms"]
        accumulated += max(0, actual_extra)
        remaining = max(0, target_ms - accumulated)
        if remaining <= 0:
            break
    return accumulated


def _snap_selected_boundaries(clips, timing, minimum_ms=850):
    """Move adjacent cuts within safe source handles, preserving total duration."""
    if not isinstance(timing, dict) or not timing.get("music_snap_enabled"):
        return 0
    markers = timing.get("music_edit_points_ms", timing.get("cut_points_ms", []))
    points = sorted({int(p) for p in markers if isinstance(p, (int, float))})
    if not points:
        return 0
    phrases = [int(p) for p in timing.get("music_phrase_points_ms", []) if isinstance(p, (int,float))]
    cursor = 0
    count = 0
    for left, right in zip(clips, clips[1:]):
        cursor += int(left["duration_ms"])
        # Protect the reserved ending and any planned dialogue window.
        if (left.get("branding") or right.get("branding") or left.get("ending_director_selected") or right.get("ending_director_selected")
                or left.get("source_audio_role") == "dialogue"
                or right.get("source_audio_role") == "dialogue"):
            continue
        nearby_phrases = [p for p in phrases if abs(p-cursor) <= 450] if left.get("director_phase") != right.get("director_phase") else []
        point = min(nearby_phrases or points, key=lambda p: abs(p - cursor))
        delta = point - cursor
        if not delta or abs(delta) > 450:
            continue
        left_duration = int(left["duration_ms"]) + delta
        right_duration = int(right["duration_ms"]) - delta
        if min(left_duration, right_duration) < minimum_ms:
            continue
        left_end = int(left["end_ms"]) + delta
        right_start = int(right["start_ms"]) + delta
        if left_end > int(left["source_end_ms"]) or right_start < int(right["source_start_ms"]):
            continue
        left.update(end_ms=left_end, duration_ms=left_duration)
        right.update(start_ms=right_start, duration_ms=right_duration)
        cursor += delta
        count += 1
    cursor = 0
    for clip in clips:
        clip["timeline_start_ms"] = cursor
        cursor += int(clip["duration_ms"])
        clip["timeline_end_ms"] = cursor
    return count


def build_wedding_assembly_plan(
    project,
    library,
    batch_summary,
    reference_timing=None,
    reference_story_director=None,
    reference_style=None,
):
    profile = project.get("profile", "Casamento")
    debutante = profile == "15 Anos"
    deliverable = project.get("deliverable")
    if not isinstance(deliverable, dict):
        deliverable = normalize_deliverable(
            profile,
            project.get("deliverable_type"),
            project.get("target_duration_seconds"),
        )

    target_ms = max(1000, int(deliverable["target_seconds"]) * 1000)
    deliverable_type = deliverable.get("type", "trailer")
    base_clip_ms = _base_clip_ms(deliverable)
    max_clips = _max_clips(deliverable_type)
    timing_durations = _reference_durations(reference_timing)

    raw_candidates = _valid_candidates(batch_summary, library)
    rejection_counts = Counter()
    calibration_counts = Counter()
    candidates = []
    for raw in raw_candidates:
        item = calibrate_candidate(raw) if not debutante and deliverable_type in ("teaser", "trailer") else raw
        evidence = item.get("editorial_evidence") or {}
        if evidence:
            calibration_counts["reinterpreted"] += 1
            calibration_counts["motion_corroborated"] += int(evidence["motion_corroborated"])
            calibration_counts["legacy_sharpness_unknown"] += int(evidence["legacy_sharpness_unknown"])
        reason = wedding_rejection_reason(item)
        if reason:
            rejection_counts[reason] += 1
        else:
            candidates.append(item)
    if not candidates:
        raise ProcessingError("Não há takes utilizáveis para montar o casamento.")

    selection_clip_ms = base_clip_ms
    if timing_durations:
        reference_average = max(
            500,
            int(round(sum(timing_durations) / len(timing_durations))),
        )
        selection_clip_ms = min(
            reference_average,
            max(base_clip_ms, int(base_clip_ms * 1.35)),
        )

    story = {"engine": "debutante-story-director-v1", "story_order": [], "section_stats": []} if debutante else build_story_candidate_plan(
        candidates,
        library.get("assets", []),
        deliverable,
        target_ms=target_ms,
        base_clip_ms=selection_clip_ms,
        max_clips=max_clips,
    )

    editorial_v5 = (not debutante and deliverable_type in ("teaser", "trailer")
                    and any(item.get("visual_semantics") for item in candidates))
    try:
        branding = normalize_branding(project.get("branding"))
    except ValueError as error:
        raise ProcessingError(str(error)) from error
    if branding and not editorial_v5:
        raise ProcessingError("Branding V1 exige teaser ou trailer de casamento com análise semântica.")
    intro_candidate = None
    intro_clip = None
    editorial_report = None
    director_applied = isinstance(reference_story_director, dict)
    if editorial_v5:
        reference_story_director = build_editorial_director(deliverable, target_ms, reference_style)
        director_applied = True
        selected_candidates = []  # Reserve the ending before allocating the body.
    elif debutante:
        reference_story_director = reference_story_director or build_debutante_director(target_ms, base_clip_ms, reference_style)
        director_applied = True
        ending = choose_debutante_ending(candidates)
        selected_candidates = select_debutante_story(candidates, reference_story_director, max_clips, reserved=ending.get("candidate"))
        story["story_order"] = [p["key"] for p in reference_story_director["phases"]]
    elif director_applied:
        selected_candidates = arrange_candidates_by_reference(
            candidates,
            library.get("assets", []),
            reference_story_director,
            max_clips,
        )
    elif any(item.get("visual_semantics") for item in candidates):
        selected_candidates = arrange_candidates_by_reference(
            candidates,
            library.get("assets", []),
            build_semantic_director(target_ms),
            max_clips,
        )
    else:
        selected_candidates = story.get("selected_candidates", [])[:max_clips]

    if not debutante:
        ending = EndingDirector().choose(candidates)
    if branding.get("outro"):
        branded_end = choose_background(candidates, branding["outro"])
        branded_end.update(story_section="finale", director_phase="finale",
                           director_phase_label="Encerramento com logo",
                           semantic_slot="closing", ending_director_selected=True)
        ending = {"candidate":branded_end,"reason":"branding_background","fallback":False,
                  "hold_ms":branding["outro"]["seconds"]*1000}
    closing_candidate = ending.get("candidate")
    closing_clip = None
    body_target_ms = target_ms
    if closing_candidate:
        selected_candidates = [
            item
            for item in selected_candidates
            if candidate_key(item) != candidate_key(closing_candidate)
            and not source_too_close(item, [closing_candidate], minimum_gap_ms=0)
        ]
        hold_ms = min(int(ending["hold_ms"]), target_ms)
        if isinstance(reference_timing, dict) and not editorial_v5:
            phrases = reference_timing.get("music_phrases") or []
            if phrases:
                hold_ms = min(
                    hold_ms,
                    max(1500, int(phrases[-1].get("duration_ms", hold_ms))),
                )
        if editorial_v5:
            final_phase = next(p for p in reference_story_director["phases"] if p["key"] == "finale")
            hold_ms = min(hold_ms, max(3000, final_phase["budget_ms"]))
        if branding.get("outro"):
            hold_ms = branding["outro"]["seconds"]*1000
        closing_clip = _window(closing_candidate, hold_ms)
        if closing_clip and branding.get("outro"):
            mark_branding(closing_clip, "outro", branding["outro"])
        if closing_clip is not None:
            body_target_ms -= closing_clip["duration_ms"]

    if branding.get("intro"):
        intro_candidate = choose_background(candidates, branding["intro"], [closing_candidate] if closing_clip else [])
        intro_clip = mark_branding(_window(intro_candidate, branding["intro"]["seconds"]*1000), "intro", branding["intro"])
        body_target_ms -= intro_clip["duration_ms"]
    if editorial_v5:
        if branding:
            phases = [p for p in reference_story_director["phases"] if p["key"] != "finale"]
            original = sum(p["budget_ms"] for p in phases)
            if original > 0:
                for p in phases:
                    p["budget_ms"] = round(p["budget_ms"] * body_target_ms / original)
                phases[-1]["budget_ms"] += body_target_ms - sum(p["budget_ms"] for p in phases)
            next(p for p in reference_story_director["phases"] if p["key"]=="finale")["budget_ms"] = closing_clip["duration_ms"] if closing_clip else 0
        pool = [c for c in candidates if not intro_candidate or c.get("asset_id") != intro_candidate.get("asset_id")]
        selected_candidates, editorial_report = select_editorial_story(
            pool, reference_story_director, body_target_ms, max_clips-int(bool(intro_clip)), reserved=closing_candidate if closing_clip else None)
        # Do not hide a classification shortage behind unrelated chapter labels.
        if not selected_candidates and not closing_clip:
            raise ProcessingError("Não há takes classificados com duração e diversidade suficientes para a montagem editorial.")
    selected = []
    for index, candidate in enumerate(selected_candidates):
        director_target = candidate.get("director_target_duration_ms")
        if director_target:
            wanted = int(director_target)
        else:
            wanted = _reference_wanted_ms(timing_durations, index, base_clip_ms)
            if candidate.get("director_reference_semantic_pacing"):
                phase_target = int(candidate.get("director_reference_target_duration_ms") or wanted)
                wanted = round((wanted + phase_target) / 2) if timing_durations else phase_target
        duration = int(candidate.get("duration_ms", 0) or 0)
        clip = _window(candidate, min(wanted, duration))
        if clip is not None:
            selected.append(clip)

    if not selected and not closing_clip:
        raise ProcessingError("O Wedding Story Builder não encontrou takes suficientes.")

    if not editorial_v5:
        _expand_selected_clips(selected, body_target_ms, director_applied)
    planner_report = {"removed_takes": 0, "trimmed_ms": 0}
    if not editorial_v5 and (director_applied or any(clip.get("director_phase") for clip in selected)):
        phases = (reference_story_director or {}).get("phases", [])
        selected, planner_report = fit_story_budget(selected, body_target_ms, phases)

    timeline_ms = 0
    final_clips = []
    for clip in selected:
        if timeline_ms >= body_target_ms:
            break
        remaining = body_target_ms - timeline_ms
        if clip["duration_ms"] > remaining and remaining >= 500:
            clip = dict(clip)
            clip["duration_ms"] = remaining
            clip["end_ms"] = clip["start_ms"] + remaining
        elif remaining < 500:
            break
        clip["timeline_start_ms"] = timeline_ms
        timeline_ms += clip["duration_ms"]
        clip["timeline_end_ms"] = timeline_ms
        final_clips.append(clip)

    if intro_clip:
        intro_clip["timeline_start_ms"] = 0
        intro_clip["timeline_end_ms"] = intro_clip["duration_ms"]
        for clip in final_clips:
            clip["timeline_start_ms"] += intro_clip["duration_ms"]
            clip["timeline_end_ms"] += intro_clip["duration_ms"]
        final_clips.insert(0, intro_clip)
        timeline_ms += intro_clip["duration_ms"]
    if closing_clip:
        closing_clip["timeline_start_ms"] = timeline_ms
        timeline_ms += closing_clip["duration_ms"]
        closing_clip["timeline_end_ms"] = timeline_ms
        final_clips.append(closing_clip)

    if not final_clips:
        raise ProcessingError("A seleção automática não encontrou takes suficientes.")

    _apply_source_audio_policy(final_clips, project)
    for clip in final_clips:
        if clip.get("branding"):
            clip["source_audio_role"] = "music_priority"
            clip["source_audio_gain"] = 0.0
    snapped_boundaries = _snap_selected_boundaries(final_clips, reference_timing, minimum_ms=reference_story_director["minimum_take_ms"]) if editorial_v5 else _snap_selected_boundaries(final_clips, reference_timing)

    settings = project.get("review_settings") if isinstance(project.get("review_settings"), dict) else {}
    if settings.get("auto_zoom"):
        preset = get_style_preset(project.get("style", "Highlight"))
        zoom_scale = max(1.025, float(preset.zoom_scale))
        zoom_gap_ms = max(8000, min(int(preset.zoom_gap_ms), 24000))
        next_zoom_ms = 0
        for clip in final_clips:
            if clip["timeline_start_ms"] >= next_zoom_ms:
                clip["zoom_scale"] = zoom_scale
                next_zoom_ms = clip["timeline_start_ms"] + zoom_gap_ms

    motion_trimmed = [clip for clip in final_clips if clip.get("motion_gate_applied")]
    motion_trimmed_ms = sum(
        int(clip.get("motion_trim_total_ms", 0) or 0) for clip in motion_trimmed
    )
    continuous_motion = sum(
        1
        for clip in final_clips
        if clip.get("motion_classification") == "continuous_motion"
    )

    return {
        "schema_version": "0.9" if editorial_v5 else "0.8",
        "editorial_selection": editorial_report,
        "branding": branding,
        "editorial_director": reference_story_director if editorial_v5 else None,
        "candidate_gate": {"input_count": len(raw_candidates), "usable_count": len(candidates), "rejected_count": len(raw_candidates)-len(candidates), "reasons": dict(rejection_counts), "calibration": dict(calibration_counts)},
        "global_edit_planner": {"engine": "phase-budget-v1", **planner_report},
        "ending_director": {key: value for key, value in ending.items() if key != "candidate"},
        "visual_semantics_applied": any(clip.get("visual_semantics") for clip in final_clips),
        "profile": profile,
        "style": project.get("style", "Highlight"),
        "deliverable": deliverable,
        "target_duration_ms": target_ms,
        "estimated_duration_ms": timeline_ms,
        "duration_shortfall_ms": max(0, target_ms - timeline_ms),
        "media_count": len({clip.get("asset_id") for clip in final_clips}),
        "clip_count": len(final_clips),
        "story_builder": "wedding-story-director-v5" if editorial_v5 else story.get("engine", "wedding-story-builder-v1"),
        "story_builder_applied": True,
        "story_order": [p["key"] for p in reference_story_director["phases"]] if editorial_v5 else story.get("story_order", list(STORY_ORDER)),
        "story_sections": (_director_phase_summary(reference_story_director, final_clips) if debutante else _story_section_summary(story, final_clips)),
        "classified_candidates": story.get("classified_candidates", 0),
        "unclassified_candidates": story.get("unclassified_candidates", 0),
        "reference_story_director": (
            reference_story_director.get("engine") if director_applied else None
        ),
        "reference_story_director_applied": director_applied,
        "reference_story_phases": _director_phase_summary(
            reference_story_director,
            final_clips,
        ),
        "cold_open_applied": bool(
            director_applied
            and any(clip.get("director_phase") == "cold_open" for clip in final_clips)
        ),
        "motion_gate_engine": "motion-gate-v1",
        "motion_gate_schema": MOTION_GATE_SCHEMA,
        "motion_gate_applied": bool(motion_trimmed),
        "motion_trimmed_clip_count": len(motion_trimmed),
        "motion_trimmed_total_ms": motion_trimmed_ms,
        "continuous_motion_preserved_count": continuous_motion,
        "reference_timing_applied": bool(timing_durations),
        "music_snapped_boundaries": snapped_boundaries,
        "reference_rhythm": (
            reference_timing.get("reference_rhythm")
            if isinstance(reference_timing, dict)
            else None
        ),
        "music_snap_enabled": bool(
            isinstance(reference_timing, dict)
            and reference_timing.get("music_snap_enabled")
        ),
        "reference_audio_used": False,
        "source_audio_policy": (
            "dialogue_only_with_music"
            if project.get("music_source_path")
            else "original_audio"
        ),
        "clips": final_clips,
    }


class WeddingAssemblyPipeline:
    def __init__(self, manager=None, tools=None, renderer=None):
        self.manager = manager or ProjectManager()
        self.tools = tools or FFmpegTools()
        self.renderer = renderer or MultiSourceRenderer(self.tools)

    def run(
        self,
        project_dir,
        *,
        cancel=None,
        stage=lambda text: None,
        progress=lambda value: None,
    ):
        root, project = self.manager.load_project(project_dir)
        library = load_media_library(root)
        if not library or len(library.get("assets", [])) <= 1:
            raise ProcessingError("A montagem multi-vídeo exige pelo menos duas mídias.")

        batch_path = root / BATCH_VISUAL_ANALYSIS_PATH
        batch_summary = None
        if batch_path.exists():
            try:
                batch_summary = read_json(batch_path)
            except (OSError, ValueError):
                batch_summary = None

        source_changed = any(
            Path(asset.get("path", "")).is_file()
            and asset_from_path(asset["path"])["fingerprint"] != asset.get("fingerprint")
            for asset in library.get("assets", [])
        )
        motion_cache_stale = (
            project.get("profile") in ("Casamento", "15 Anos")
            and isinstance(batch_summary, dict)
            and str(batch_summary.get("motion_gate_schema") or "") != MOTION_GATE_SCHEMA
        )
        scene_cache_stale = isinstance(batch_summary, dict) and batch_summary.get("scene_engine") != SCENE_ENGINE
        if not isinstance(batch_summary, dict) or source_changed or motion_cache_stale or scene_cache_stale:
            if motion_cache_stale and not source_changed:
                stage("Atualizando Motion Gate para localizar chicotes internos...")
            else:
                stage("Fazendo análise rápida da biblioteca antes da montagem...")
            batch_summary = BatchVisualAnalysisPipeline(
                manager=self.manager,
                tools=self.tools,
            ).run(
                root,
                cancel=cancel,
                stage=stage,
                progress=lambda value: progress(int(max(0, min(100, value)) * 0.28)),
            )

        check_cancelled(cancel)
        semantic_result = VisualSemanticsPipeline(manager=self.manager, tools=self.tools).run(
            root,
            _valid_candidates(batch_summary, library),
            cancel=cancel,
            stage=stage,
            progress=lambda value: progress(28 + int(value * 0.04)),
        )
        batch_summary = {
            **batch_summary,
            "best_take_candidates": semantic_result["candidates"],
        }
        reference_style = None
        reference_music = None
        music_analysis = None
        reference_video = project.get("reference_video_path")
        music_source = project.get("music_source_path")

        if reference_video:
            stage("Aprendendo estrutura, ritmo e energia do casamento de referência...")
            result = ReferenceAnalysisPipeline(
                manager=self.manager,
                tools=self.tools,
            ).run(
                root,
                reference_video,
                cancel=cancel,
                stage=stage,
                progress=lambda value: progress(32 + int(max(0, min(100, value)) * 0.06)),
            )
            reference_style = result.get("reference_style")
            reference_music = result.get("reference_music")

        if music_source:
            stage("Analisando a nova trilha e seus pontos fortes...")
            result = MusicAnalysisPipeline(
                manager=self.manager,
                tools=self.tools,
            ).run(
                root,
                music_source,
                cancel=cancel,
                stage=stage,
                progress=lambda value: progress(38 + int(max(0, min(100, value)) * 0.06)),
            )
            music_analysis = result.get("music_analysis")

        reference_timing = None
        reference_story_director = None
        if isinstance(reference_style, dict):
            deliverable = project.get("deliverable")
            if not isinstance(deliverable, dict):
                deliverable = normalize_deliverable(
                    project.get("profile", "Casamento"),
                    project.get("deliverable_type"),
                    project.get("target_duration_seconds"),
                )
            target_ms = int(deliverable["target_seconds"]) * 1000
            if project.get("profile") == "15 Anos":
                reference_story_director = build_debutante_director(target_ms, _base_clip_ms(deliverable), reference_style)
            else:
                reference_story_director = build_reference_story_director(reference_style, reference_music, target_ms)
            write_json(root / REFERENCE_STORY_DIRECTOR_PATH, reference_story_director)
            reference_timing = map_reference_timing(
                reference_style,
                target_ms,
                music_analysis=music_analysis,
            )
            write_json(root / REFERENCE_TIMING_PATH, reference_timing)

        check_cancelled(cancel)
        stage("Dirigindo a história pelo trailer de referência e aplicando Motion Gate...")
        progress(45)
        library = load_media_library(root) or library
        plan = build_wedding_assembly_plan(
            project,
            library,
            batch_summary,
            reference_timing=reference_timing,
            reference_story_director=reference_story_director,
            reference_style=reference_style,
        )
        if plan.get("editorial_director"):
            reference_story_director = plan["editorial_director"]
            write_json(root / REFERENCE_STORY_DIRECTOR_PATH, reference_story_director)
        plan["editorial_review"] = inspect_editorial(plan)
        write_json(root / "analysis/editorial_review.json", plan["editorial_review"])
        if plan.get("editorial_selection") and plan["duration_shortfall_ms"] > max(1500, plan["target_duration_ms"] * .05):
            write_json(root / "decisions/wedding_assembly_attempt.json", plan)
            raise ProcessingError(f"Montagem incompleta: {plan['estimated_duration_ms']/1000:.1f}s de {plan['target_duration_ms']/1000:.1f}s. Consulte analysis/editorial_review.json; o vídeo anterior foi preservado.")
        plan = plan_cinematic_effects(plan, reference_style)
        if getattr(self.tools, 'ffmpeg_path', None):
            plan = measure_selected_takes(root, plan, self.tools.ffmpeg_path, cancel=cancel, stage=stage)
            plan = match_colors(plan)
        quality_path = root / "analysis/assembly_quality.json"
        plan, repairs = repair_timeline_metadata(plan)
        plan["automatic_repairs"] = repairs
        quality = inspect_assembly(plan)
        plan["quality_control"] = quality
        write_json(quality_path, quality)
        write_json(root / WEDDING_ASSEMBLY_PLAN_PATH, plan)
        if not quality["passed"]:
            codes = ", ".join(sorted({item["code"] for item in quality["errors"]}))
            raise ProcessingError(f"Montagem inválida antes de renderizar: {codes}")

        destination = root / WEDDING_ASSEMBLY_OUTPUT
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            destination = destination.with_name(f"assembly-{uuid4().hex[:12]}.mp4")

        stage(
            f"Montando {plan['clip_count']} takes de {plan['media_count']} mídias "
            "na estrutura aprendida da referência..."
        )
        rendered = self.renderer.render(
            plan["clips"],
            destination,
            target_aspect_ratio=project.get("aspect_ratio", "16:9"),
            audio_settings=(project.get("review_settings") or {}).get("audio_settings"),
            music_path=music_source,
            **({"event_profile": "15 Anos"} if project.get("profile") == "15 Anos" else {}),
            cancel=cancel,
            progress=lambda value: progress(48 + int(max(0, min(100, value)) * 0.52)),
            stage=stage,
        )

        # Renderer pode centralizar um take no trecho exato de votos. Regrava o
        # plano depois do render para Review/cache refletirem o que saiu no MP4.
        plan["slow_motion_count"] = int(
            getattr(self.renderer, "last_slow_motion_count", 0) or 0
        )
        plan["dialogue_focus_count"] = int(
            getattr(self.renderer, "last_dialogue_focus_count", 0) or 0
        )
        plan["dialogue_focus_text"] = getattr(
            self.renderer,
            "last_dialogue_text",
            None,
        )
        plan["dialogue_director_reason"] = getattr(
            self.renderer,
            "last_dialogue_director_reason",
            None,
        )
        check_cancelled(cancel)
        try:
            rendered_metadata = self.tools.probe(rendered, cancel=cancel)
        except ProcessingCancelled:
            raise
        except Exception as error:
            rendered_metadata = None
            probe_error = str(error)
        else:
            probe_error = None
        quality = inspect_assembly(plan, rendered_metadata)
        if probe_error:
            quality["warnings"].append({"code": "render_probe_failed", "reason": probe_error})
        # The actual MP4, not the source analysis alone, provides black-frame
        # and audio level evidence. At most one conservative second render.
        if quality["passed"] and rendered_metadata and getattr(self.tools, "ffmpeg_path", None):
            stage("Verificando imagem e áudio do vídeo montado...")
            try:
                measurement = measure_render_quality(
                    self.tools.ffmpeg_path, rendered,
                    audio_present=bool((rendered_metadata.get("audio") or {}).get("present")),
                    cancel=cancel)
                quality["audiovisual"] = measurement
                proposal = propose_black_repair(plan, measurement, batch_summary.get("best_take_candidates") or [])
                if proposal:
                    alternate = proposal["plan"]
                    stage("Testando substituição de take com quadros pretos internos...")
                    trial = self.renderer.render(
                        alternate["clips"], destination.with_name(f"assembly-repair-{uuid4().hex[:12]}.mp4"),
                        target_aspect_ratio=project.get("aspect_ratio", "16:9"),
                        audio_settings=(project.get("review_settings") or {}).get("audio_settings"),
                        music_path=music_source,
                        **({"event_profile": "15 Anos"} if project.get("profile") == "15 Anos" else {}),
                        cancel=cancel, progress=lambda value: progress(95 + int(max(0, min(100, value)) * .04)),
                        stage=stage)
                    trial_meta = self.tools.probe(trial, cancel=cancel)
                    trial_quality = inspect_assembly(alternate, trial_meta)
                    trial_measurement = measure_render_quality(
                        self.tools.ffmpeg_path, trial,
                        audio_present=bool((trial_meta.get("audio") or {}).get("present")), cancel=cancel)
                    trial_quality["audiovisual"] = trial_measurement
                    repair = {k:v for k,v in proposal.items() if k != "plan"}
                    repair["before_black_ms"] = measurement["black_duration_ms"]
                    repair["after_black_ms"] = trial_measurement["black_duration_ms"]
                    repair["accepted"] = (trial_quality["passed"]
                        and trial_measurement["black_duration_ms"] < measurement["black_duration_ms"]
                        and bool((trial_meta.get("audio") or {}).get("present")) == bool((rendered_metadata.get("audio") or {}).get("present")))
                    if repair["accepted"]:
                        plan, rendered, quality = alternate, trial, trial_quality
                        plan["slow_motion_count"] = int(getattr(self.renderer, "last_slow_motion_count", 0) or 0)
                        plan["dialogue_focus_count"] = int(getattr(self.renderer, "last_dialogue_focus_count", 0) or 0)
                        plan["dialogue_focus_text"] = getattr(self.renderer, "last_dialogue_text", None)
                        plan["dialogue_director_reason"] = getattr(self.renderer, "last_dialogue_director_reason", None)
                    plan.setdefault("automatic_repairs", []).append(repair)
            except ProcessingCancelled:
                raise
            except Exception as error:
                quality["warnings"].append({"code": "audiovisual_qc_unavailable", "reason": str(error)})
        plan["editorial_review"] = inspect_editorial(plan)
        write_json(root / "analysis/editorial_review.json", plan["editorial_review"])
        quality["editorial"] = plan["editorial_review"]
        plan["quality_control"] = quality
        write_json(quality_path, quality)
        write_json(root / WEDDING_ASSEMBLY_PLAN_PATH, plan)
        if not quality["passed"]:
            codes = ", ".join(sorted({item["code"] for item in quality["errors"]}))
            raise ProcessingError(f"Controle de qualidade identificou problemas: {codes}")

        check_cancelled(cancel)
        duration_ms = int(plan["estimated_duration_ms"])
        edit_plan = build_assembly_review_plan(plan, project.get("style", "Highlight"))
        write_json(root / "decisions/edit_plan.json", edit_plan)

        relative_output = str(rendered.relative_to(root)).replace("\\", "/")
        self.manager.update_processing(
            root,
            "rendered",
            edit_plan_path="decisions/edit_plan.json",
            output_path=relative_output,
            review_source_path=relative_output,
            wedding_assembly_plan_path=WEDDING_ASSEMBLY_PLAN_PATH,
            wedding_assembly_clip_count=plan["clip_count"],
            wedding_assembly_media_count=plan["media_count"],
            wedding_assembly_duration_ms=duration_ms,
            wedding_story_builder=plan["story_builder"],
            wedding_editorial_review_path="analysis/editorial_review.json",
            wedding_editorial_review_status=plan["editorial_review"]["status"],
            wedding_story_sections=plan["story_sections"],
            wedding_source_audio_policy=plan["source_audio_policy"],
            wedding_motion_gate=plan.get("motion_gate_engine"),
            wedding_motion_gate_schema=plan.get("motion_gate_schema"),
            wedding_motion_trimmed_clip_count=plan.get("motion_trimmed_clip_count", 0),
            wedding_motion_trimmed_total_ms=plan.get("motion_trimmed_total_ms", 0),
            wedding_slow_motion_count=plan.get("slow_motion_count", 0),
            wedding_dialogue_focus_count=plan.get("dialogue_focus_count", 0),
            wedding_dialogue_focus_text=plan.get("dialogue_focus_text"),
            wedding_dialogue_director_reason=plan.get("dialogue_director_reason"),
            reference_story_director_path=(
                REFERENCE_STORY_DIRECTOR_PATH if reference_story_director else None
            ),
            reference_story_director_applied=plan.get(
                "reference_story_director_applied",
                False,
            ),
            reference_story_phases=plan.get("reference_story_phases", []),
            reference_audio_used=False,
            reference_timing_path=(REFERENCE_TIMING_PATH if reference_timing else None),
            reference_timing_applied=plan["reference_timing_applied"],
            music_snap_enabled=plan["music_snap_enabled"],
            edited_duration_ms=duration_ms,
            original_duration_ms=duration_ms,
            render_encoder=getattr(
                getattr(self.renderer, "last_encoder", None),
                "label",
                "Desconhecido",
            ),
        )

        progress(100)
        shortfall = int(plan.get("duration_shortfall_ms", 0) or 0)
        motion_count = int(plan.get("motion_trimmed_clip_count", 0) or 0)
        slow_count = int(plan.get("slow_motion_count", 0) or 0)
        voice_count = int(plan.get("dialogue_focus_count", 0) or 0)
        director_text = (
            " • Story Director ativo"
            if plan.get("reference_story_director_applied")
            else ""
        )
        emotion_text = ""
        if slow_count:
            emotion_text += f" • {slow_count} slow motion(s)"
        if voice_count:
            emotion_text += f" • {voice_count} momento(s) de voz"
        if plan["editorial_review"]["status"] == "needs_review":
            emotion_text += " • Revisão editorial necessária"
        if shortfall > 1500:
            stage(
                f"História pronta com {plan['clip_count']} takes. "
                f"Motion Gate ajustou {motion_count} borda(s){director_text}{emotion_text}. "
                f"Faltaram {shortfall / 1000:.1f}s para a duração alvo."
            )
        else:
            stage(
                f"História pronta: {plan['clip_count']} takes, "
                f"{duration_ms / 1000:.1f}s{director_text}{emotion_text}."
            )
        return {
            "audio_path": None,
            "transcript": None,
            "silences": None,
            "errors": [],
            "edit_errors": [],
            "edit_plan": edit_plan,
            "output_path": relative_output,
            "reused_output": False,
            "render_encoder": getattr(
                getattr(self.renderer, "last_encoder", None),
                "label",
                "Desconhecido",
            ),
            "wedding_assembly": plan,
            "reference_timing": reference_timing,
            "reference_story_director": reference_story_director,
            "music_analysis": music_analysis,
            "review_settings": project.get("review_settings", {}),
        }
