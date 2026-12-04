"""Bounded visual effects; no external assets or fabricated reference evidence."""
from copy import deepcopy
from statistics import median

LOOKS = {
    "natural": "Natural / sem filtro",
    "monochrome": "Preto e branco",
    "warm": "Cinematográfico quente",
    "cool": "Cinematográfico frio",
    "soft": "Suave / contraste reduzido",
    "grain": "Película / film grain",
    "light_leak": "Entrada de luz suave",
    "fade": "Fade cinematográfico",
}
SPEEDS = {"auto": "Velocidade automática", "normal": "Velocidade normal",
          "slow": "Slow motion", "ramp": "Speed ramp suave"}


def frame_color_evidence(paths):
    """Conservative chroma and temperature cues from existing sampled frames."""
    from PIL import Image
    samples = []
    for path in paths:
        with Image.open(path) as image:
            rgb = image.convert("RGB").resize((48, 48))
            pixels = list(rgb.getdata())
        visible = [(r,g,b) for r,g,b in pixels if 30 < (r+g+b)/3 < 225]
        if len(visible) < 100:
            continue
        chroma = median(max(p)-min(p) for p in visible)
        warmth = median(r-b for r,g,b in visible)
        samples.append({"chroma": round(chroma, 2), "warmth": round(warmth, 2)})
    if len(samples) < 2:
        return {"available": False}
    return {"available": True, "sample_count": len(samples),
            "monochrome": all(s["chroma"] <= 5 for s in samples),
            "warmth": round(median(s["warmth"] for s in samples), 2)}


def plan_cinematic_effects(plan, reference_style=None):
    """Keep most takes natural. Monochrome needs actual reference evidence."""
    result = deepcopy(plan)
    clips = result.get("clips") or []
    semantic = (reference_style or {}).get("reference_semantics") or {}
    samples = [s for s in semantic.get("samples") or []
               if (s.get("color_evidence") or {}).get("available")]
    mono = sum(bool(s["color_evidence"].get("monochrome")) for s in samples)
    warmth = median(s["color_evidence"]["warmth"] for s in samples) if samples else 0
    style = result.get("style", "")
    eligible = []
    for i, clip in enumerate(clips):
        clip.setdefault("cinematic_look", "natural")
        clip.setdefault("cinematic_speed", "auto")
        phase = clip.get("story_section") or ""
        if (clip.get("ending_director_selected") or clip.get("source_audio_role") == "dialogue"
                or int(clip.get("duration_ms", 0)) < 1800):
            continue
        if phase in ("casal", "making_of", "familia", "preparacao", "valsa", "detalhes"):
            eligible.append(i)
    # Sparse accents rather than unrelated filters scattered through the montage.
    chosen = []
    if eligible and style in ("Cinematográfico", "Emocional", "Highlight"):
        budget = max(1, len(clips)//12)
        for i in eligible:
            if len(chosen) >= budget:
                break
            if chosen and i-chosen[-1] < 5:
                continue
            if len(samples) >= 4 and mono >= 2 and mono/len(samples) >= .25:
                look, reason = "monochrome", "reference_sampled_monochrome"
            elif len(samples) >= 4 and warmth >= 12:
                look, reason = "warm", "reference_sampled_warmth"
            elif len(samples) >= 4 and warmth <= -12:
                look, reason = "cool", "reference_sampled_coolness"
            elif not samples and style == "Cinematográfico":
                look, reason = "warm", "subtle_style_preset"
            elif not samples and style == "Emocional":
                look, reason = "soft", "subtle_style_preset"
            else:
                continue
            if not clips[i].get("cinematic_manual"):
                clips[i].update(cinematic_look=look, cinematic_reason=reason)
                chosen.append(i)
    result["cinematic_effects"] = {"engine": "cinematic-effects-v1",
                                  "reference_color_samples": len(samples),
                                  "reference_monochrome_samples": mono,
                                  "automatic_look_count": len(chosen)}
    return result


def look_filters(look, duration_s):
    """FFmpeg filters at output-time coordinates; duration is unchanged."""
    if look == "monochrome":
        return ["hue=s=0", "eq=contrast=1.04"]
    if look == "warm":
        return ["colorbalance=rs=0.025:bs=-0.025:rm=0.02:bm=-0.02", "eq=saturation=1.04:contrast=1.025"]
    if look == "cool":
        return ["colorbalance=rs=-0.025:bs=0.025:rm=-0.02:bm=0.02", "eq=saturation=0.96:contrast=1.025"]
    if look == "soft":
        return ["eq=contrast=0.96:saturation=0.92:brightness=0.012"]
    if look == "grain":
        return ["noise=alls=5:allf=t"]
    if look == "light_leak":
        # A brief white fade is an approximation, not an optical light leak.
        return [f"fade=t=in:st=0:d={min(.35,duration_s/4):.3f}:color=white"]
    if look == "fade":
        length = min(.35, duration_s/4)
        return [f"fade=t=in:st=0:d={length:.3f}",
                f"fade=t=out:st={max(0,duration_s-length):.3f}:d={length:.3f}"]
    return []


def change_take_effect(plan, index, look, speed):
    if look not in LOOKS or speed not in SPEEDS:
        raise ValueError("Efeito ou velocidade inválidos.")
    if not 0 <= index < len(plan["clips"]):
        raise ValueError("Take inválido.")
    result = deepcopy(plan)
    clip = result["clips"][index]
    if speed in ("slow", "ramp") and (clip.get("source_audio_role") != "music_priority"
                                      or clip.get("ending_director_selected")):
        raise ValueError("A velocidade especial exige um take sem fala, com trilha musical e fora do encerramento.")
    clip.update(cinematic_look=look, cinematic_speed=speed, cinematic_manual=True,
                cinematic_reason="manual")
    return result
