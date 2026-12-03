"""Allocate a finite editing budget without sacrificing all late story phases."""
from collections import OrderedDict
from copy import deepcopy


def _duration(clip):
    return int(clip["duration_ms"])


def _center_trim(clip, duration):
    start = int(clip["start_ms"]) + (_duration(clip) - duration) // 2
    clip.update(start_ms=start, end_ms=start + duration, duration_ms=duration)


def fit_story_budget(clips, target_ms, phases=(), minimum_ms=850):
    """Preserve chronological order, protect phase coverage, and shorten safely.

    Returns a new list; never extends outside existing windows. Phase budgets
    influence reductions only when the assembled material exceeds the target.
    """
    clips = deepcopy(clips)
    target_ms = max(0, int(target_ms))
    if not target_ms:
        return [], {"removed_takes": len(clips), "trimmed_ms": sum(map(_duration, clips))}
    original_ms = sum(map(_duration, clips))
    if original_ms <= target_ms:
        return clips, {"removed_takes": 0, "trimmed_ms": 0}
    budgets = {p.get("key"): max(0, int(p.get("budget_ms") or 0))
               for p in phases if isinstance(p, dict)}
    groups = OrderedDict()
    for index, clip in enumerate(clips):
        key = clip.get("director_phase") or clip.get("story_section") or "body"
        groups.setdefault(key, []).append(index)
    active = set(range(len(clips)))

    def floor(i):
        return min(_duration(clips[i]), minimum_ms)

    # Retain at least one clip in each phase if the budget permits.
    while sum(floor(i) for i in active) > target_ms and len(active) > 1:
        eligible = [i for ids in groups.values() for i in ids if i in active
                    and sum(j in active for j in ids) > 1]
        if not eligible:
            eligible = list(active)
        victim = min(eligible, key=lambda i: (
            clips[i].get("source_audio_role") == "dialogue",
            float(clips[i].get("score") or 0), -i))
        active.remove(victim)

    sizes = {i: _duration(clips[i]) for i in active}
    excess = sum(sizes.values()) - target_ms
    # Reduce the most overrepresented phase first, without changing ordering.
    while excess > 0:
        available = []
        for key, indexes in groups.items():
            members = [i for i in indexes if i in active and sizes[i] > floor(i)]
            if not members:
                continue
            total = sum(sizes[i] for i in indexes if i in active)
            desired = budgets.get(key) or target_ms / max(1, len(groups))
            available.append((total / max(1, desired), members))
        if not available:
            break
        _, members = max(available, key=lambda pair: pair[0])
        i = max(members, key=lambda j: (sizes[j] - floor(j), -j))
        reduction = min(excess, sizes[i] - floor(i), 250)
        sizes[i] -= reduction
        excess -= reduction
    # A very short remainder can require a single shorter take.
    if excess > 0 and len(active) == 1:
        i = next(iter(active))
        sizes[i] = max(1, sizes[i] - excess)

    output = []
    for i, clip in enumerate(clips):
        if i not in active:
            continue
        if sizes[i] < _duration(clip):
            _center_trim(clip, sizes[i])
        output.append(clip)
    return output, {"removed_takes": len(clips) - len(output),
                    "trimmed_ms": original_ms - sum(map(_duration, output))}
