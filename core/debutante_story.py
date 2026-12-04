"""Event-specific semantic narrative for 15 Anos; no wedding tag assumptions."""
from core.best_shot_selector import candidate_selection_score, is_usable_wedding_candidate, source_too_close
from core.semantic_signals import scores, quality_risk, repetition_penalty

PHASES = (
    ("preparacao", "Preparação", ("debutante_prep",), .18),
    ("detalhes", "Detalhes", ("debutante_details",), .10),
    ("entrada", "Entrada", ("debutante_entrance",), .16),
    ("familia", "Família e homenagens", ("debutante_family",), .18),
    ("valsa", "Valsa", ("debutante_waltz",), .18),
    ("festa", "Festa e bolo", ("debutante_party", "debutante_cake"), .15),
    ("finale", "Encerramento", ("debutante_portrait", "debutante_family", "debutante_cake"), .05),
)


def _support(item, tags):
    values = scores(item)
    support = max((values.get(tag, 0.0) for tag in tags), default=0.0)
    frames = (item.get("visual_semantics") or {}).get("frame_scores") or []
    if frames:
        persistence = sum(max((frame.get(tag, 0.0) for tag in tags), default=0.0) >= .30
                          for frame in frames) / len(frames)
        support *= .65 + .35 * persistence
    return support


def build_debutante_director(target_ms, average_shot_ms=3500, reference_style=None):
    from core.reference_semantics import reference_slot_pacing
    phases = []
    cursor = 0
    for index, (key, label, tags, weight) in enumerate(PHASES):
        end = target_ms if index == len(PHASES) - 1 else cursor + int(target_ms * weight)
        budget = max(0, end - cursor)
        evidence = reference_slot_pacing(reference_style or {}, key, cursor / max(1, target_ms), end / max(1, target_ms))
        shot_ms = max(1500, min(8000, evidence["median_shot_ms"])) if evidence else average_shot_ms
        phases.append({"key": key, "label": label, "tags": tags,
                       "budget_ms": budget, "start_ms": cursor, "end_ms": end,
                       "target_shot_ms": shot_ms, "reference_semantic_pacing": evidence,
                       "desired_shots": max(1, round(budget / max(850, shot_ms)))})
        cursor = end
    return {"engine": "debutante-story-director-v1", "phases": phases}


def choose_debutante_ending(candidates):
    tags = PHASES[-1][2]
    ranked = []
    for item in candidates:
        if not is_usable_wedding_candidate(item) or not item.get("visual_semantics"):
            continue
        support = _support(item, tags)
        guests = scores(item).get("debutante_guests", 0)
        risk = quality_risk(item)
        if support >= .30 and support > guests and risk < .55:
            ranked.append((support * 100 - risk * 70 + candidate_selection_score(item) * .12, item))
    if not ranked:
        return {"candidate": None, "reason": "debutante_ending_unconfirmed", "fallback": True}
    item = dict(max(ranked, key=lambda pair: pair[0])[1])
    item.update(story_section="finale", director_phase="finale",
                director_phase_label="Encerramento", ending_director_selected=True)
    return {"candidate": item, "reason": "debutante_or_family_visual_support",
            "fallback": False, "hold_ms": 6000}


def select_debutante_story(candidates, director, max_clips, reserved=None):
    selected = []
    used = []
    if reserved:
        used.append(reserved)
    for phase in director["phases"]:
        if phase["key"] == "finale":
            continue
        for _ in range(phase["desired_shots"]):
            if len(selected) >= max_clips:
                break
            pool = [item for item in candidates if is_usable_wedding_candidate(item)
                    and not source_too_close(item, used, minimum_gap_ms=0)
                    and item not in used and _support(item, phase["tags"]) >= .30]
            if not pool:
                break
            best = max(pool, key=lambda item: _support(item, phase["tags"]) * 100
                       + candidate_selection_score(item)
                       - repetition_penalty(item, selected))
            selected.append({**best, "story_section": phase["key"],
                             "director_phase": phase["key"], "director_phase_label": phase["label"],
                             "director_target_duration_ms": phase["target_shot_ms"],
                             "semantic_confidence": round(_support(best, phase["tags"]), 3)})
            used.append(best)
    # Missing visual support is explicit; never fabricate an entrance or waltz.
    if not selected:
        for item in sorted(candidates, key=lambda x: (str(x.get("path")), int(x["start_ms"]))):
            if len(selected) >= max_clips:
                break
            if not is_usable_wedding_candidate(item) or item in used or source_too_close(item, used, minimum_gap_ms=0):
                continue
            selected.append({**item, "story_section": "nao_classificado",
                             "director_phase": "nao_classificado", "director_phase_label": "Não classificado"})
            used.append(item)
    return selected
