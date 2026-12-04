"""Reserve a stable, emotionally meaningful last shot before duration trimming."""
from core.best_shot_selector import candidate_selection_score, is_usable_wedding_candidate
from core.semantic_signals import BAD_ENDING, COUPLE, quality_risk, scores, strongest


class EndingDirector:
    def choose(self, candidates):
        analyzed = [item for item in candidates if item.get("visual_semantics")]
        if not analyzed:
            return {"candidate":None,"reason":"semantic_analysis_unavailable","fallback":True}
        ranked = []
        for item in analyzed:
            if not is_usable_wedding_candidate(item):
                continue
            values = scores(item)
            risk = quality_risk(item)
            couple = strongest(values, COUPLE)
            symbol = strongest(values, ("holding_hands", "ring_detail", "ring_exchange", "ceremony_exit", "bouquet_detail"))
            bad = strongest(values, BAD_ENDING)
            start, end = int(item["start_ms"]), int(item["end_ms"])
            safe_start = item.get("motion_safe_start_ms")
            safe_end = item.get("motion_safe_end_ms")
            available = min(end, int(safe_end) if safe_end is not None else end) - max(start, int(safe_start) if safe_start is not None else start)
            if available < 1500:
                continue
            positive = max(couple,symbol)
            safe = risk < 0.55 and positive >= 0.30 and bad < max(0.45, positive * 0.85) and available >= 2500
            closing = float((item["visual_semantics"].get("roles") or {}).get("closing_score",0))
            priority = 1.0 if couple >= 0.30 else 0.6 if symbol >= 0.30 else 0.0
            score = closing * 100 + priority * 18 + candidate_selection_score(item) * 0.12 - bad*55 - risk*80 + min(available,6000)/600
            ranked.append((safe,score,item,available))
        if not ranked:
            return {"candidate":None,"reason":"no_usable_shot","fallback":True}
        safe_pool = [row for row in ranked if row[0]]
        supported = [row for row in ranked if max(strongest(scores(row[2]), COUPLE), strongest(scores(row[2]), ("ring_detail", "holding_hands", "ceremony_exit", "bouquet_detail"))) >= .30 and strongest(scores(row[2]), BAD_ENDING) < .55]
        chosen = max(safe_pool or supported or ranked,key=lambda row:row[1])
        copy = dict(chosen[2])
        copy.update(story_section="finale",director_phase="finale",director_phase_label="Encerramento emocional",
                    semantic_slot="closing",ending_director_selected=True)
        return {"candidate":copy,"reason":"stable_couple_or_symbol" if safe_pool else "extreme_material_shortage",
                "fallback":not bool(safe_pool),"score":round(chosen[1],3),
                "hold_ms":min(6000,chosen[3]),"safe_candidate_count":len(safe_pool)}
