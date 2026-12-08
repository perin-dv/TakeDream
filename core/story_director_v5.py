"""Editorial selection for short wedding films, using existing measured evidence.

No new recognition model, no identity claims, and no invented phase labels.
Unmet budgets remain visible rather than being filled with unrelated takes.
"""
from collections import Counter
from math import sqrt
from statistics import median

from core.best_shot_selector import candidate_selection_score, per_asset_limit, source_too_close
from core.deliverables import WEDDING_STORY_WEIGHTS
from core.semantic_signals import scores, quality_risk
from core.wedding_semantics import enrich_story_candidate
from core.wedding_story import STORY_ORDER, STORY_LABELS

ENGINE = "wedding-story-director-v5"
MINIMUM = {"teaser": 1100, "trailer": 1400}
ROLE_SECTIONS = {
    "preparation": "making_of", "details": "making_of",
    "anticipation": "cerimonia", "ceremony": "cerimonia",
    "couple_hero": "casal", "party": "festa", "reception": "recepcao",
    "vows": "votos_falas",
}
CONTENT_TAGS = {
    "making_of": ("bride_prep", "groom_prep", "makeup", "hair", "dress_detail", "shoe_detail", "bouquet_detail", "ring_detail", "invitation_detail"),
    "cerimonia": ("ceremony_wide", "bride_entrance", "groom_waiting", "ring_exchange", "couple_praying", "applause", "ceremony_exit", "officiant", "kiss"),
    "votos_falas": ("vows",),
    "casal": ("couple_portrait", "couple_closeup", "holding_hands", "embrace", "smiling_couple", "kiss"),
    "recepcao": ("decor_detail", "family_moment"),
    "festa": ("party", "dance", "guests_reaction", "children"),
}


def safe_duration(item):
    start, end = int(item["start_ms"]), int(item["end_ms"])
    lo = item.get("motion_safe_start_ms")
    hi = item.get("motion_safe_end_ms")
    return max(0, min(end, int(hi) if hi is not None else end)
               - max(start, int(lo) if lo is not None else start))


def source_key(item):
    return str(item.get("asset_id") or item.get("path") or "")


def dominant_topic(item):
    values = scores(item)
    section = item.get("semantic_story_section") or item.get("story_section")
    tags = CONTENT_TAGS.get(section, ())
    return max(tags, key=lambda tag: values.get(tag, 0)) if tags and max(values.get(tag, 0) for tag in tags) >= .30 else None


def cosine(a, b):
    x = (a.get("visual_semantics") or {}).get("embedding") or []
    y = (b.get("visual_semantics") or {}).get("embedding") or []
    if not x or len(x) != len(y):
        return 0.0
    norm = sqrt(sum(v*v for v in x)*sum(v*v for v in y))
    return sum(v*w for v,w in zip(x,y))/norm if norm else 0.0


def near_duplicate(a, b):
    similarity = cosine(a,b)
    return similarity >= .985 or (similarity >= .96 and dominant_topic(a) is not None
                                 and dominant_topic(a) == dominant_topic(b))


def _reference_evidence(style):
    semantic = (style or {}).get("reference_semantics") or {}
    groups = {}
    for sample in semantic.get("samples") or []:
        # A competing role with similar support is ambiguous, not a label.
        support = sample.get("slot_support") or {}
        by_section = {}
        for role, section in ROLE_SECTIONS.items():
            by_section[section] = max(by_section.get(section, 0), float(support.get(role, 0)))
        ranked = sorted(by_section.items(), key=lambda p:p[1], reverse=True)
        duration = int(sample.get("duration_ms") or 0)
        if not ranked or ranked[0][1] < .35 or duration < 500:
            continue
        if len(ranked)>1 and ranked[0][1]-ranked[1][1] < .12:
            continue
        groups.setdefault(ranked[0][0], []).append(sample)
    return {section: {"sample_count":len(items),
                     "median_shot_ms":round(median(int(s["duration_ms"]) for s in items)),
                     "median_position_ms":round(median((s["start_ms"]+s["end_ms"])/2 for s in items))}
            for section,items in groups.items() if len(items)>=2}


def build_director(deliverable, target_ms, reference_style=None):
    kind = deliverable.get("type", "trailer")
    weights = WEDDING_STORY_WEIGHTS.get(kind, WEDDING_STORY_WEIGHTS["trailer"])
    explicit = (deliverable.get("story_budget") or {}).get("sections") or {}
    budgets = {section: int(explicit[section]*1000) if section in explicit else round(target_ms*weights[section])
               for section in STORY_ORDER}
    budgets["finale"] += target_ms-sum(budgets.values())
    evidence = _reference_evidence(reference_style)
    order = list(STORY_ORDER)
    # Only reorder when reference evidence covers the main chapters; otherwise
    # use the documented wedding narrative instead of claiming learned order.
    learned = all(k in evidence for k in ("making_of","cerimonia","casal","festa"))
    if learned:
        supported = sorted(evidence, key=lambda k:evidence[k]["median_position_ms"])
        order = [k for k in supported if k in STORY_ORDER and k != "finale"]
        for key in STORY_ORDER:
            if key not in order and key != "finale":
                before = next((i for i,k in enumerate(order) if STORY_ORDER.index(k)>STORY_ORDER.index(key)),len(order))
                order.insert(before,key)
        order.append("finale")
    default = 2400 if kind=="teaser" else 3600
    durations = [int(s.get("duration_ms") or 0) for s in (reference_style or {}).get("scenes", [])]
    durations = [d for d in durations if d>=500]
    if durations:
        default = max(1800 if kind=="teaser" else 2400, min(4200, round(median(durations))))
    phases = []
    for key in order:
        shot = (evidence.get(key) or {}).get("median_shot_ms",default)
        shot = max(1600 if kind=="teaser" else 2200,min(6000,shot))
        if key=="finale":
            shot = max(2500, budgets[key])
        phases.append({"key":key,"label":STORY_LABELS[key],"budget_ms":max(0,budgets[key]),
                       "target_shot_ms":shot,"reference_semantic_pacing":evidence.get(key)})
    return {"engine":ENGINE,"phases":phases,"reference_order_learned":learned,
            "reference_evidence":evidence,"target_duration_ms":target_ms,
            "minimum_take_ms":MINIMUM.get(kind,1400),"per_asset_limit":per_asset_limit(kind)}


def select_story(candidates, director, body_target_ms, max_clips, reserved=None):
    floor = director["minimum_take_ms"]
    cap = director["per_asset_limit"]
    pools = {p["key"]:[] for p in director["phases"] if p["key"]!="finale"}
    for raw in candidates:
        item = enrich_story_candidate(raw)
        section = item["semantic_story_section"]
        # A ceremony exit belongs to ceremony if not reserved as closing.
        if section=="finale":
            section="cerimonia"
        if section not in pools or safe_duration(item)<floor:
            continue
        item["story_section"] = section
        pools[section].append(item)

    used = [reserved] if reserved else []
    assets = Counter(source_key(c) for c in used)
    buckets = {key:[] for key in pools}
    times = Counter()
    total = 0
    phases = [p for p in director["phases"] if p["key"]!="finale"]

    def pick(phase, room):
        nonlocal total
        key = phase["key"]
        if room < floor or len(used) >= max_clips:
            return False
        available = []
        for item in pools[key]:
            asset = source_key(item)
            if assets[asset]>=cap or source_too_close(item,used,minimum_gap_ms=1200):
                continue
            if any(near_duplicate(item,old) for old in used):
                continue
            if any(source_key(item)==source_key(old) and item["start_ms"]==old["start_ms"] and item["end_ms"]==old["end_ms"] for old in used):
                continue
            topic = dominant_topic(item)
            topic_count = sum(dominant_topic(old)==topic for old in buckets[key]) if topic else 0
            # One moment should not dominate a phase even across camera files.
            if topic=="vows" and topic_count >= (2 if floor==1100 else 5):
                continue
            previous = buckets[key][-1] if buckets[key] else None
            diversity = 18*assets[asset] + 12*topic_count
            if previous and source_key(previous)==asset:
                diversity += 28
            if previous:
                diversity += max(0,cosine(item,previous)-.82)*120
            # Repetition can occur across chapters and camera files, not only
            # between adjacent shots. Penalize resemblance rather than throwing
            # away otherwise usable footage at another rigid threshold.
            if used:
                similarity = max(cosine(item, old) for old in used)
                diversity += max(0, similarity-.86)*160
            residual_spikes = max(0, int(item.get("motion_internal_spike_samples") or 0))
            motion_penalty = min(25, 8*residual_spikes)
            if item.get("motion_classification") == "unstable_preserved":
                motion_penalty += 18
            value = candidate_selection_score(item)-diversity-25*quality_risk(item)-motion_penalty
            length = min(room, safe_duration(item), phase["target_shot_ms"])
            if 0 < room-length < floor:
                length = min(room, safe_duration(item), round(phase["target_shot_ms"]*1.35))
            if length>=floor:
                available.append((value,length,item))
        if not available:
            return False
        _,length,item = max(available,key=lambda row:(row[0],row[1]))
        chosen = {**item,"director_phase":key,"director_phase_label":phase["label"],
                  "director_target_duration_ms":length,"director_reference_target_duration_ms":phase["target_shot_ms"],
                  "director_reference_semantic_pacing":phase.get("reference_semantic_pacing")}
        buckets[key].append(chosen)
        used.append(chosen)
        assets[source_key(chosen)]+=1
        times[key]+=length
        total+=length
        return True

    # Allocate in rounds so preparation cannot consume the entire source pool.
    while total<body_target_ms:
        changed=False
        for phase in phases:
            room=min(body_target_ms-total,phase["budget_ms"]-times[phase["key"]])
            changed=pick(phase,room) or changed
        if not changed:
            break
    # Limited redistribution, never mislabel or repeat an unsafe shot to fill time.
    while body_target_ms-total>=floor:
        changed=False
        for phase in sorted(phases,key=lambda p:times[p["key"]]/max(1,p["budget_ms"])):
            room=min(body_target_ms-total,round(phase["budget_ms"]*1.25)-times[phase["key"]])
            changed=pick(phase,room) or changed
        if not changed:
            break
    # If diversity limits exhaust the pool, allow existing stable shots to
    # breathe a little longer, within source handles and chapter ceilings.
    # Never stretch playback or duplicate a take just to fill the target.
    while total<body_target_ms:
        changed=False
        for phase in phases:
            key=phase["key"]
            room=min(body_target_ms-total,round(phase["budget_ms"]*1.25)-times[key])
            if room<=0:
                continue
            for item in buckets[key]:
                current=item["director_target_duration_ms"]
                ceiling=min(safe_duration(item),round(phase["target_shot_ms"]*1.35))
                extra=min(room,ceiling-current,500)
                if extra<=0:
                    continue
                item["director_target_duration_ms"]+=extra
                times[key]+=extra
                total+=extra
                room-=extra
                changed=True
                if room<=0:
                    break
        if not changed:
            break
    output=[item for p in phases for item in buckets[p["key"]]]
    return output, {"engine":ENGINE,"eligible_by_section":{k:len(v) for k,v in pools.items()},
                    "allocated_ms":dict(times),"body_shortfall_ms":max(0,body_target_ms-total),
                    "source_limit":cap,"minimum_take_ms":floor,
                    "reference_order_learned":director["reference_order_learned"]}
