"""Sample the reference's actual visuals without copying its media into output."""
from tempfile import TemporaryDirectory
from statistics import median

from core.processing import ProcessingError, check_cancelled
from core.semantic_signals import SLOT_TAGS, strongest
from core.debutante_story import PHASES
from core.cinematic_effects import frame_color_evidence
from core.visual_semantics import extract_frames
from media.semantic_vision import CLIPVisionModel

REFERENCE_SEMANTIC_ENGINE = "reference-semantic-v4"


def analyze_reference_semantics(path, style, ffmpeg_path, *, model=None,
                                frame_extractor=extract_frames, cancel=None,
                                progress=lambda value: None, limit=48):
    model = model or CLIPVisionModel()
    # Very short detections may be flashes/transitions; do not use them as
    # evidence of narrative cadence. Preserve original cut data elsewhere.
    scenes = [scene for scene in (style.get("scenes") or [])
              if int(scene.get("duration_ms") or 0) >= 500]
    count = min(len(scenes), max(1, int(limit)))
    if count == 0:
        raise ProcessingError("A referência não tem cenas para amostrar.")
    indexes = sorted({round(i * (len(scenes) - 1) / max(1, count - 1))
                      for i in range(count)})
    samples = []
    for index in indexes:
        check_cancelled(cancel)
        scene = scenes[index]
        item = {**scene, "path": str(path)}
        with TemporaryDirectory(prefix="takedream-reference-") as directory:
            frames, times = frame_extractor(item, directory, ffmpeg_path, cancel=cancel)
            result = model.analyze(frames, cancel=cancel)
            try:
                color_evidence = frame_color_evidence(frames)
            except (OSError, ImportError, TypeError, ValueError):
                color_evidence = {"available": False}
        values = result.get("scores") or {}
        slots = {key: tags for key, _, tags, _ in PHASES} if getattr(model, "profile", "Casamento") == "15 Anos" else SLOT_TAGS
        if getattr(model, "profile", "Casamento") != "15 Anos":
            slots = {**slots, "party": ("party","dance"), "reception": ("decor_detail","family_moment"), "vows": ("vows",)}
        support = {slot: round(strongest(values, tags), 4)
                   for slot, tags in slots.items()}
        samples.append({
            "start_ms": int(scene["start_ms"]), "end_ms": int(scene["end_ms"]),
            "duration_ms": int(scene["duration_ms"]), "frame_times_ms": times,
            "slot_support": support, "color_evidence": color_evidence,
        })
        progress(round(len(samples) * 100 / len(indexes)))
    return {"engine": REFERENCE_SEMANTIC_ENGINE, "available": True,
            "model": model.identity, "sample_count": len(samples),
            "total_scenes": len(style.get("scenes") or []), "eligible_scenes": len(scenes), "samples": samples,
            "scope": "sampled_visual_support_not_action_or_identity"}


def reference_slot_pacing(style, slot, start_ratio, end_ratio):
    """Only infer role-specific cadence from at least two supported samples."""
    semantic = style.get("reference_semantics") or {}
    if not semantic.get("available"):
        return None
    duration = int(style.get("duration_ms") or 0)
    if duration <= 0:
        return None
    matched = []
    for sample in semantic.get("samples") or []:
        midpoint = (sample["start_ms"] + sample["end_ms"]) / (2 * duration)
        support = float((sample.get("slot_support") or {}).get(slot) or 0)
        if start_ratio <= midpoint < end_ratio and support >= 0.30:
            matched.append(sample["duration_ms"])
    if len(matched) < 2:
        return None
    return {"sample_count": len(matched), "median_shot_ms": round(median(matched))}
