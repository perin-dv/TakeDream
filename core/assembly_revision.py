"""Revision of raw assembly decisions. Old rendered bases remain on disk."""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from core.assembly_quality import inspect_assembly
from core.cinematic_effects import change_take_effect
from core.color_matching import apply_color_batch, measure_selected_takes
from core.best_shot_selector import is_usable_wedding_candidate
from core.processing import ProcessingError, check_cancelled
from core.project_manager import ProjectManager
from core.storage import read_json, write_json
from editor.edit_plan import build_assembly_review_plan
from media.ffmpeg_tools import FFmpegTools
from renderer.multisource_renderer import MultiSourceRenderer

PLAN_PATH = "decisions/wedding_assembly_plan.json"
BATCH_PATH = "analysis/batch_visual_analysis.json"


def rebuild_positions(plan):
    cursor = 0
    for clip in plan["clips"]:
        clip["timeline_start_ms"] = cursor
        cursor += int(clip["duration_ms"])
        clip["timeline_end_ms"] = cursor
    plan["estimated_duration_ms"] = cursor
    plan["duration_shortfall_ms"] = max(0, int(plan.get("target_duration_ms") or cursor) - cursor)
    plan["clip_count"] = len(plan["clips"])
    plan["media_count"] = len({c.get("asset_id") for c in plan["clips"]})
    return plan


def reorder_take(plan, index, new_index):
    result = deepcopy(plan)
    clips = result["clips"]
    if not (0 <= index < len(clips) and 0 <= new_index < len(clips)):
        raise ValueError("Posição inválida.")
    if any(clips[i].get("ending_director_selected") or clips[i].get("branding") for i in (index, new_index)):
        raise ValueError("O encerramento reservado precisa permanecer no final.")
    clips.insert(new_index, clips.pop(index))
    return rebuild_positions(result)


def replace_take(plan, index, candidate):
    from core.wedding_assembly import _window
    result = deepcopy(plan)
    clips = result["clips"]
    if not 0 <= index < len(clips):
        raise ValueError("Take inválido.")
    old = clips[index]
    if old.get("ending_director_selected") or old.get("branding"):
        raise ValueError("O encerramento reservado não pode ser substituído por este comando.")
    if not is_usable_wedding_candidate(candidate):
        raise ValueError("Take rejeitado pelo filtro técnico.")
    replacement = _window(candidate, old["duration_ms"])
    if replacement is None or replacement["duration_ms"] != old["duration_ms"]:
        raise ValueError("O take alternativo não possui duração segura suficiente.")
    for key in ("story_section", "director_phase", "director_phase_label", "director_target_duration_ms"):
        replacement[key] = old.get(key)
    # Explicit manual substitution is not evidence of the same event.
    replacement["manual_replacement"] = True
    replacement["semantic_confidence"] = 0.0
    replacement["source_audio_role"] = "music_priority" if old.get("source_audio_role") in ("dialogue", "music_priority") else "original"
    replacement["source_audio_gain"] = 0.0 if replacement["source_audio_role"] == "music_priority" else 1.0
    clips[index] = replacement
    report = inspect_assembly(rebuild_positions(result))
    if not report["passed"]:
        raise ValueError("Substituição conflita com outro take ou com limites de origem.")
    return result


class AssemblyRevisionPipeline:
    def __init__(self, manager=None, tools=None, renderer=None):
        self.manager = manager or ProjectManager()
        self.tools = tools or FFmpegTools()
        self.renderer = renderer or MultiSourceRenderer(self.tools)

    def run(self, project_dir, operation, *, cancel=None, stage=lambda _: None,
            progress=lambda _: None):
        root, project = self.manager.load_project(project_dir)
        plan = read_json(root / PLAN_PATH)
        edit = read_json(root / "decisions/edit_plan.json")
        if any(segment.get("action") != "keep" for segment in edit.get("segments", [])):
            raise ProcessingError("Restaure os cortes manuais antes de editar os takes brutos.")
        if operation["kind"] == "move":
            revised = reorder_take(plan, int(operation["index"]), int(operation["new_index"]))
        elif operation["kind"] == "zoom":
            revised = deepcopy(plan)
            scale = float(operation.get("scale",1))
            if not 1 <= scale <= 1.12:
                raise ValueError("Zoom precisa estar entre 100% e 112%.")
            if operation.get("all"):
                for clip in revised["clips"]:
                    clip["zoom_scale"] = scale
            else:
                revised["clips"][int(operation["index"])]["zoom_scale"] = scale
        elif operation["kind"] == "effect":
            revised = change_take_effect(plan, int(operation["index"]), operation["look"], operation["speed"])
        elif operation["kind"] == "color":
            if operation.get("match", True):
                plan = measure_selected_takes(root, plan, self.tools.ffmpeg_path, cancel=cancel, stage=stage)
            revised = apply_color_batch(plan, operation)
        elif operation["kind"] == "replace":
            batch = read_json(root / BATCH_PATH)
            candidates = batch.get("best_take_candidates") or []
            candidate = candidates[int(operation["candidate_index"])]
            revised = replace_take(plan, int(operation["index"]), candidate)
        else:
            raise ProcessingError("Operação de timeline desconhecida.")
        report = inspect_assembly(revised)
        if not report["passed"]:
            raise ProcessingError("Montagem revisada não passou na validação estrutural.")
        check_cancelled(cancel)
        revision_id = uuid4().hex[:12]
        destination = root / "output" / f"assembly-revision-{revision_id}.mp4"
        stage("Renderizando takes originais na nova ordem...")
        rendered = self.renderer.render(
            revised["clips"], destination,
            target_aspect_ratio=project.get("aspect_ratio", "16:9"),
            audio_settings=(project.get("review_settings") or {}).get("audio_settings"),
            music_path=project.get("music_source_path"),
            event_profile=project.get("profile", "Casamento"),
            cancel=cancel, progress=progress, stage=stage)
        check_cancelled(cancel)
        report = inspect_assembly(revised, self.tools.probe(rendered, cancel=cancel))
        if not report["passed"]:
            raise ProcessingError("A nova montagem não passou na verificação pós-render.")
        relative = rendered.relative_to(root).as_posix()
        new_edit = build_assembly_review_plan(revised, project.get("style", "Highlight"))
        revised["quality_control"] = report
        revised["manual_revision"] = operation
        backup = root / "decisions" / "assembly_history" / revision_id
        backup.mkdir(parents=True, exist_ok=False)
        write_json(backup / "assembly.json", plan)
        write_json(backup / "edit_plan.json", edit)
        write_json(backup / "project.json", project)
        write_json(root / PLAN_PATH, revised)
        write_json(root / "decisions/edit_plan.json", new_edit)
        self.manager.update_processing(
            root, "review_rendered", output_path=relative, review_source_path=relative,
            edit_plan_path="decisions/edit_plan.json",
            wedding_assembly_clip_count=revised["clip_count"],
            wedding_assembly_media_count=revised["media_count"],
            wedding_assembly_duration_ms=revised["estimated_duration_ms"],
            original_duration_ms=revised["estimated_duration_ms"],
            edited_duration_ms=revised["estimated_duration_ms"])
        return {"edit_plan": new_edit, "output_path": relative,
                "review_settings": project.get("review_settings"),
                "assembly_revised": True}
