"""Editorial evidence from the actual assembly decisions, not a quality guarantee."""
from collections import Counter
from statistics import median

from core.story_director_v5 import dominant_topic, near_duplicate, source_key


def inspect_editorial(plan):
    clips = plan.get("clips") or []
    selection = plan.get("editorial_selection")
    target = int(plan.get("target_duration_ms") or 0)
    duration = sum(int(c["duration_ms"]) for c in clips)
    durations = [int(c["duration_ms"]) for c in clips]
    source_counts = Counter(source_key(c) for c in clips)
    section_ms = Counter()
    for clip in clips:
        section_ms[clip.get("story_section") or "nao_classificado"] += int(clip["duration_ms"])
    issues = []
    if not selection:
        return {"engine":"editorial-review-v1","status":"not_applicable",
                "reason":"semantic_wedding_teaser_or_trailer_required"}
    floor = int(selection["minimum_take_ms"])
    limit = int(selection["source_limit"])
    short = [i for i,d in enumerate(durations) if d < floor]
    if short:
        issues.append({"code":"short_takes","indices":short})
    overused = {k:v for k,v in source_counts.items() if v>limit}
    if overused:
        issues.append({"code":"source_repetition","counts":overused})
    repeated = [(i,j) for i,c in enumerate(clips) for j in range(i)
                if near_duplicate(c,clips[j])]
    if repeated:
        issues.append({"code":"similar_composition","pairs":repeated})
    if not clips or not clips[-1].get("ending_director_selected") or durations[-1]<2500 or (plan.get("ending_director") or {}).get("fallback"):
        issues.append({"code":"ending_needs_review"})
    if target-duration>max(1500,target*.05):
        issues.append({"code":"editorial_shortfall","missing_ms":target-duration})
    for p in plan.get("reference_story_phases") or []:
        key = p.get("key")
        budget = int(p.get("budget_ms") or 0)
        actual = section_ms[key]
        if budget>=2500 and actual<budget*.5:
            issues.append({"code":"chapter_shortfall","section":key,"planned_ms":budget,"actual_ms":actual})
    # A repeated section in separate blocks can be deliberate in a reference;
    # V5 uses one block per section, so report deviations instead of relabeling.
    closed = set()
    previous = None
    for c in clips:
        section = c.get("story_section")
        if section != previous:
            if section in closed:
                issues.append({"code":"noncontiguous_chapter","section":section})
            if previous is not None:
                closed.add(previous)
            previous = section
    return {"engine":"editorial-review-v1","status":"needs_review" if issues else "no_detected_issues",
            "scope":"decision_based_heuristics_not_human_approval",
            "issues":issues,"duration_ms":duration,"source_count":len(source_counts),
            "median_take_ms":round(median(durations)) if durations else None,
            "short_take_count":len(short),"section_ms":dict(section_ms),
            "reference_order_learned":selection.get("reference_order_learned",False)}
