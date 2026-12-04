from __future__ import annotations

import hashlib
from pathlib import Path

from core.processing import ProcessingCancelled, ProcessingError, check_cancelled
from core.reference_semantics import REFERENCE_SEMANTIC_ENGINE, analyze_reference_semantics
from media.semantic_vision import CLIPVisionModel, compatible_vision_identity
from core.project_manager import ProjectManager
from core.storage import read_json, write_json
from editor.reference_style import build_reference_style_profile
from media.ffmpeg_tools import FFmpegTools
from media.music_analyzer import MUSIC_ENGINE, MusicAnalyzer
from media.visual_analyzer import SCENE_ENGINE, VisualAnalyzer


REFERENCE_STYLE_PATH = "analysis/reference_style.json"
REFERENCE_MUSIC_PATH = "analysis/reference_music.json"
REFERENCE_MANIFEST_PATH = "analysis/reference_manifest.json"


def _fingerprint(path):
    path = Path(path).expanduser().resolve()
    stat = path.stat()
    raw = f"{path}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class ReferenceAnalysisPipeline:
    """Extract editing rhythm + audio-energy structure from a reference video."""

    def __init__(self, manager=None, tools=None):
        self.manager = manager or ProjectManager()
        self.tools = tools or FFmpegTools()

    def run(
        self,
        project_dir,
        reference_video,
        *,
        cancel=None,
        stage=lambda text: None,
        progress=lambda value: None,
        force=False,
    ):
        root, project = self.manager.load_project(project_dir)
        reference = Path(reference_video).expanduser().resolve()
        if not reference.exists() or not reference.is_file():
            raise ProcessingError("O video de referencia nao foi encontrado.")

        semantic_model = CLIPVisionModel(profile=project.get("profile")) if project.get("profile") in ("Casamento", "15 Anos") else None
        fingerprint = _fingerprint(reference)
        manifest_path = root / REFERENCE_MANIFEST_PATH
        style_path = root / REFERENCE_STYLE_PATH
        music_path = root / REFERENCE_MUSIC_PATH

        if not force and manifest_path.exists() and style_path.exists():
            try:
                manifest = read_json(manifest_path)
                cached_style = read_json(style_path)
                cached_music = read_json(music_path) if music_path.exists() else None
            except (OSError, ValueError):
                manifest = None
                cached_style = None
                cached_music = None
            if (
                isinstance(manifest, dict)
                and manifest.get("fingerprint") == fingerprint
                and isinstance(cached_style, dict)
                and cached_style.get("engine") == "reference-rhythm-v2"
                and cached_style.get("scene_engine") == SCENE_ENGINE
                and isinstance(cached_music, dict)
                and cached_music.get("engine") == MUSIC_ENGINE
                and (semantic_model is None or (
                    (cached_style.get("reference_semantics") or {}).get("engine") == REFERENCE_SEMANTIC_ENGINE
                    and (cached_style.get("reference_semantics") or {}).get("available") is True
                    and compatible_vision_identity((cached_style.get("reference_semantics") or {}).get("model"), semantic_model.identity)
                ))
            ):
                progress(100)
                stage("Referencia ja analisada. Reutilizando DNA de edicao V2.")
                return {
                    "reference_style": cached_style,
                    "reference_music": cached_music,
                    "reused": True,
                }

        if not self.tools.ffmpeg_path:
            raise ProcessingError("FFmpeg nao encontrado para analisar a referencia.")

        stage("Lendo video de referencia...")
        progress(5)
        metadata = self.tools.probe(reference, cancel=cancel)
        duration_seconds = metadata.get("container", {}).get("duration_seconds")
        if not isinstance(duration_seconds, (int, float)) or duration_seconds <= 0:
            raise ProcessingError("A referencia nao possui duracao valida.")
        duration_ms = int(round(duration_seconds * 1000))

        check_cancelled(cancel)
        stage("Aprendendo ritmo, fases e padrao de cortes da referencia...")
        progress(18)
        visual = VisualAnalyzer(self.tools.ffmpeg_path)
        cut_times = visual.detect_scene_changes(
            reference,
            duration_ms,
            threshold=0.28,
            cancel=cancel,
        )
        style_profile = build_reference_style_profile(cut_times, duration_ms)
        style_profile["scene_engine"] = SCENE_ENGINE
        style_profile["source_filename"] = reference.name
        style_profile["source_path"] = str(reference)

        check_cancelled(cancel)
        stage("Mapeando energia e pontos musicais da referencia...")
        progress(58)
        music_profile = None
        try:
            music_profile = MusicAnalyzer(self.tools.ffmpeg_path).analyze(
                reference,
                cancel=cancel,
                stage=stage,
                progress=lambda value: progress(58 + int(max(0, min(100, value)) * 0.17)),
            )
        except ProcessingError as error:
            music_profile = {
                "schema_version": "0.1",
                "engine": MUSIC_ENGINE,
                "available": False,
                "error": str(error),
            }

        if semantic_model is not None:
            stage("Aprendendo os momentos e a cadência visual da referência...")
            try:
                style_profile["reference_semantics"] = analyze_reference_semantics(
                    reference, style_profile, self.tools.ffmpeg_path,
                    model=semantic_model, cancel=cancel,
                    progress=lambda value: progress(75 + int(value * 0.24)),
                )
            except ProcessingCancelled:
                raise
            except ProcessingError as error:
                style_profile["reference_semantics"] = {
                    "engine": REFERENCE_SEMANTIC_ENGINE, "available": False,
                    "model": semantic_model.identity, "error": str(error),
                }
                stage("Semântica da referência indisponível; usando ritmo medido.")
        check_cancelled(cancel)
        write_json(style_path, style_profile)
        write_json(music_path, music_profile)
        manifest = {
            "schema_version": "0.2",
            "path": str(reference),
            "filename": reference.name,
            "fingerprint": fingerprint,
            "size_bytes": reference.stat().st_size,
            "style_path": REFERENCE_STYLE_PATH,
            "music_path": REFERENCE_MUSIC_PATH,
            "reference_engine": style_profile.get("engine"),
        }
        write_json(manifest_path, manifest)

        current_status = project.get("status", "created")
        self.manager.update_processing(
            root,
            current_status,
            reference_video_path=str(reference),
            reference_manifest_path=REFERENCE_MANIFEST_PATH,
            reference_style_path=REFERENCE_STYLE_PATH,
            reference_music_path=REFERENCE_MUSIC_PATH,
            reference_fingerprint=fingerprint,
        )

        progress(100)
        stage("DNA da referencia pronto para o Reference Story Director.")
        return {
            "reference_style": style_profile,
            "reference_music": music_profile,
            "reused": False,
        }
