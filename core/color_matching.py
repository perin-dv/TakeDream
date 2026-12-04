"""Color matching of selected takes; not camera calibration or a learned LUT."""
from copy import deepcopy
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from core.processing import ProcessingError, ProcessingCancelled, check_cancelled
from core.storage import read_json, write_json

ENGINE = "neutral-color-match-v1"
CACHE_PATH = "analysis/color_matching.json"
CONTROLS = ("temperature", "tint", "exposure", "contrast", "saturation")
SCOPES = {"all", "source", "scene", "selected"}


def _clamp(value, low, high):
    return max(low, min(high, value))


def measure_neutrals(frames):
    """Use only moderately bright, near-neutral pixels; skip unsupported shots."""
    from PIL import Image
    samples = []
    for path in frames:
        with Image.open(path) as source:
            image = source.convert("RGB").resize((64, 64))
            pixels = list(image.getdata())
        neutral = [(r, g, b) for r, g, b in pixels
                   if 65 <= (r+g+b)/3 <= 225 and max(r,g,b)-min(r,g,b) <= 45]
        if len(neutral) < len(pixels)*.12:
            continue
        samples.append({
            "temperature": median(r-b for r,g,b in neutral),
            "tint": median(g-(r+b)/2 for r,g,b in neutral),
            "luma": median((r+g+b)/3 for r,g,b in neutral),
            "scene_luma": median((r+g+b)/3 for r,g,b in pixels),
            "neutral_fraction": len(neutral)/len(pixels),
        })
    if len(samples) < 2:
        return {"available": False}
    # A change of lighting inside a shot is not a reliable neutral reference.
    if max(s["temperature"] for s in samples)-min(s["temperature"] for s in samples) > 20:
        return {"available": False}
    return {"available": True, **{k: round(median(s[k] for s in samples), 4) for k in samples[0]}}


def _scene_group(clip):
    section = clip.get("director_phase") or clip.get("story_section")
    if not section or section == "nao_classificado":
        return None
    e = clip.get("color_evidence") or {}
    if not e.get("available"):
        return None
    # Keep dark and bright environments apart even within the same story section.
    return str(section), int(e["scene_luma"] >= 95)


def _fingerprint(clip):
    p = Path(clip["path"]).resolve()
    stat = p.stat()
    return [str(p), stat.st_size, stat.st_mtime_ns, int(clip["start_ms"]), int(clip["end_ms"])]


def measure_selected_takes(root, plan, ffmpeg_path, *, cancel=None, stage=lambda _: None,
                           progress=lambda _: None, indices=None, extractor=None):
    """Reuse inexpensive measurements; never invalidate or rerun the CLIP cache."""
    from core.visual_semantics import extract_frames
    extractor = extractor or extract_frames
    result = deepcopy(plan)
    path = Path(root)/CACHE_PATH
    try:
        cache = read_json(path)
    except (OSError, ValueError):
        cache = {}
    if not isinstance(cache, dict) or cache.get("engine") != ENGINE:
        cache = {"engine": ENGINE, "entries": {}}
    entries = cache.setdefault("entries", {})
    if not isinstance(entries, dict):
        entries = cache["entries"] = {}
    clips = result["clips"]
    selected = list(range(len(clips))) if indices is None else list(indices)
    for count, index in enumerate(selected):
        check_cancelled(cancel)
        clip = clips[index]
        try:
            fingerprint = _fingerprint(clip)
            key = repr(fingerprint)
            evidence = entries.get(key)
            if not isinstance(evidence, dict):
                stage(f"Equalizando cores: take {count+1}/{len(selected)}")
                with TemporaryDirectory(prefix="takedream-color-") as folder:
                    frames, _ = extractor(clip, folder, ffmpeg_path, cancel=cancel)
                    evidence = measure_neutrals(frames)
                entries[key] = evidence
                write_json(path, cache)
            clip["color_evidence"] = evidence
        except ProcessingCancelled:
            raise
        except (OSError, ValueError, TypeError, ProcessingError, ImportError, KeyError):
            clip["color_evidence"] = {"available": False}
        progress(round((count+1)*100/max(1,len(selected))))
    return result


def match_colors(plan, indices=None, enabled=True):
    result = deepcopy(plan)
    clips = result["clips"]
    groups = {}
    for i, clip in enumerate(clips):
        key = _scene_group(clip)
        if key is not None:
            groups.setdefault(key, []).append(i)
    selected = set(range(len(clips))) if indices is None else set(indices)
    corrected = 0
    for i, clip in enumerate(clips):
        if i not in selected:
            continue
        clip["color_match_enabled"] = bool(enabled)
        clip["color_match"] = {}
        group = groups.get(_scene_group(clip), [])
        if not enabled or len(group) < 2:
            continue
        e = clip["color_evidence"]
        target = {k: median(clips[j]["color_evidence"][k] for j in group)
                  for k in ("temperature", "tint", "luma")}
        # Small corrections only, since scene colors are not a known gray card.
        clip["color_match"] = {
            "temperature": round(_clamp((target["temperature"]-e["temperature"])/255, -.06, .06), 4),
            "tint": round(_clamp((target["tint"]-e["tint"])/255, -.04, .04), 4),
            "exposure": round(_clamp((target["luma"]-e["luma"])/255, -.035, .035), 4),
        }
        corrected += 1
    result["color_matching"] = {"engine": ENGINE, "matched_takes": sum(bool(c.get("color_match")) for c in clips),
                                "last_matched_takes": corrected,
                                "scope": "same_story_section_and_light_band",
                                "measured_takes": sum(bool((c.get("color_evidence") or {}).get("available")) for c in clips)}
    return result


def scope_indices(plan, scope, index=0):
    clips = plan["clips"]
    if scope not in SCOPES or not 0 <= index < len(clips):
        raise ValueError("Escopo ou take inválido.")
    if scope == "all":
        return list(range(len(clips)))
    if scope == "selected":
        return [index]
    anchor = clips[index]
    if scope == "source":
        # Never infer camera identity from a filename.
        field = "camera_id" if anchor.get("camera_id") else "path"
        value = anchor.get(field)
        return [i for i,c in enumerate(clips) if i == index or (value and c.get(field) == value)]
    phase = anchor.get("director_phase") or anchor.get("story_section")
    if not phase or phase == "nao_classificado":
        return [index]
    return [i for i,c in enumerate(clips)
            if (c.get("director_phase") or c.get("story_section")) == phase]


def apply_color_batch(plan, operation):
    from core.cinematic_effects import LOOKS
    indices = scope_indices(plan, operation["scope"], int(operation.get("index", 0)))
    look = operation.get("look", "keep")
    if look != "keep" and look not in LOOKS:
        raise ValueError("Estilo de cor inválido.")
    values = {k: int(_clamp(int((operation.get("controls") or {}).get(k, 0)), -100, 100))
              for k in CONTROLS}
    result = match_colors(plan, indices, bool(operation.get("match", True)))
    for i in indices:
        c = result["clips"][i]
        c["color_manual"] = dict(values)
        if look != "keep":
            c.update(cinematic_look=look, cinematic_manual=True, cinematic_reason="batch_color")
    result["color_matching"]["last_scope_count"] = len(indices)
    return result


def color_filters(clip):
    auto = clip.get("color_match") or {} if clip.get("color_match_enabled", True) else {}
    manual = clip.get("color_manual") or {}
    temp = _clamp(float(auto.get("temperature", 0)) + float(manual.get("temperature", 0))*.0012, -.18, .18)
    tint = _clamp(float(auto.get("tint", 0)) + float(manual.get("tint", 0))*.0008, -.12, .12)
    brightness = _clamp(float(auto.get("exposure", 0)) + float(manual.get("exposure", 0))*.001, -.14, .14)
    contrast = _clamp(1 + float(manual.get("contrast", 0))*.003, .7, 1.3)
    saturation = _clamp(1 + float(manual.get("saturation", 0))*.006, .4, 1.6)
    filters = []
    if abs(temp) > .0001 or abs(tint) > .0001:
        filters.append(f"colorbalance=rs={temp/2:.5f}:bs={-temp/2:.5f}:gs={tint:.5f}:rm={temp/2:.5f}:bm={-temp/2:.5f}:gm={tint:.5f}")
    if abs(brightness) > .0001 or abs(contrast-1) > .0001 or abs(saturation-1) > .0001:
        filters.append(f"eq=brightness={brightness:.5f}:contrast={contrast:.5f}:saturation={saturation:.5f}")
    return filters
