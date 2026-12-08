"""Optional branding bookends. Never invent footage or extend target duration."""
from pathlib import Path

from core.processing import ProcessingError
from core.semantic_signals import scores, strongest, quality_risk
from core.story_director_v5 import safe_duration, source_key
from core.best_shot_selector import source_too_close, candidate_selection_score

DETAILS = ("decor_detail", "bouquet_detail", "ring_detail", "dress_detail",
           "shoe_detail", "invitation_detail", "perfume_detail")
COUPLE = ("couple_portrait", "couple_closeup", "holding_hands", "embrace", "kiss", "smiling_couple")


def normalize_branding(settings):
    from PIL import Image
    result = {}
    for slot in ("intro", "outro"):
        item = (settings or {}).get(slot) or {}
        if not item.get("logo_path"):
            continue
        path = Path(item["logo_path"]).expanduser().resolve()
        if path.suffix.lower() != ".png" or not path.is_file():
            raise ValueError("Escolha uma logo PNG existente.")
        try:
            with Image.open(path) as image:
                if image.format != "PNG":
                    raise ValueError("A logo precisa ser PNG.")
                image.verify()
        except OSError as error:
            raise ValueError("A logo PNG não pôde ser aberta.") from error
        seconds = int(item.get("seconds", 3 if slot == "intro" else 4))
        if not 2 <= seconds <= 6:
            raise ValueError("A duração da logo deve ser de 2 a 6 segundos.")
        preference = item.get("preference", "details" if slot == "intro" else "couple")
        if preference not in ("details", "couple", "mixed"):
            raise ValueError("Preferência de fundo inválida.")
        result[slot] = {"logo_path":str(path), "seconds":seconds,
                        "preference":preference}
    return result


def choose_background(candidates, settings, reserved=()):
    duration = settings["seconds"] * 1000
    preference = settings["preference"]
    tags = DETAILS if preference == "details" else COUPLE if preference == "couple" else DETAILS+COUPLE
    ranked = []
    for item in candidates:
        if safe_duration(item) < duration or source_too_close(item, reserved, minimum_gap_ms=1200):
            continue
        if any(source_key(item) == source_key(old) for old in reserved):
            continue
        values = scores(item)
        positive = strongest(values, tags)
        bad = strongest(values, ("vows","officiant","children","party","dance",
                                 "accidental_floor","accidental_ceiling","camera_reposition"))
        risk = quality_risk(item)
        if (positive < .35 or bad >= max(.45, positive*.9) or risk >= .52
                or item.get("motion_classification") in ("internal_whip","unstable_preserved","unknown")):
            continue
        # Strong evidence of the requested visual subject takes precedence.
        value = 120*positive - 80*risk - 40*bad + .15*candidate_selection_score(item)
        ranked.append((value, item))
    if not ranked:
        raise ProcessingError("Branding: não encontrei um take seguro com o fundo e a duração escolhidos. Altere a preferência, reduza a duração ou desative a logo.")
    return dict(max(ranked,key=lambda row:row[0])[1])


def mark_branding(clip, slot, settings):
    clip["branding"] = {"slot":slot, **settings}
    clip["source_audio_role"] = "music_priority"
    clip["source_audio_gain"] = 0.0
    if slot == "intro":
        clip["story_section"] = "branding_intro"
        clip["director_phase"] = "branding_intro"
        clip["director_phase_label"] = "Abertura com logo"
    return clip
