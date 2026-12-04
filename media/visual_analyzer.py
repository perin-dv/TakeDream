import re
import tempfile
from pathlib import Path

from core.processing import ProcessingError, check_cancelled
from media.process import run_media, run_media_progress


PTS_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
YAVG_RE = re.compile(r"lavfi\.signalstats\.YAVG=([0-9]+(?:\.[0-9]+)?)")
BLUR_RE = re.compile(r"blur mean:\s*([0-9]+(?:\.[0-9]+)?)", re.I)


SCENE_ENGINE = "scene-detection-v2"


def _is_flash_triplet(before, middle, after):
    """Only discard a brief excursion if the image actually returns."""
    if not before or len(before) != len(middle) or len(before) != len(after):
        return False
    n = len(before)
    mean = lambda a: sum(a) / n
    distance = lambda a, b: sum(abs(x-y) for x, y in zip(a, b)) / n
    return (distance(before, after) <= 12
            and abs(mean(before) - mean(after)) <= 8
            and mean(middle) - max(mean(before), mean(after)) >= 35
            and min(distance(before, middle), distance(middle, after)) >= 35)


def build_scene_ranges(cut_times_ms, duration_ms, minimum_scene_ms=250):
    duration_ms = max(1, int(duration_ms))
    boundaries = [0]

    for value in sorted(set(int(item) for item in cut_times_ms)):
        if value <= 0 or value >= duration_ms:
            continue
        if value - boundaries[-1] < minimum_scene_ms:
            continue
        boundaries.append(value)

    if duration_ms - boundaries[-1] < minimum_scene_ms and len(boundaries) > 1:
        boundaries.pop()

    boundaries.append(duration_ms)

    return [
        {
            "id": index,
            "start_ms": start,
            "end_ms": end,
            "duration_ms": end - start,
        }
        for index, (start, end) in enumerate(zip(boundaries, boundaries[1:]))
        if end > start
    ]


def score_visual_sample(*, yavg=None, blur=None, duration_ms=1000):
    if yavg is None:
        exposure_score = 65.0
    else:
        exposure_score = max(0.0, 100.0 - abs(float(yavg) - 110.0) * 1.15)

    if blur is None:
        sharpness_score = 65.0
    else:
        # FFmpeg blurdetect reports blur width, not a normalized fraction.
        # At the 320px sampling scale use a conservative ranking heuristic:
        # wider blurred edges reduce sharpness gradually; this is not a
        # calibrated measure of perceptual focus.
        sharpness_score = max(0.0, min(100.0, (1.0 - float(blur) / 20.0) * 100.0))

    duration_score = max(25.0, min(100.0, float(duration_ms) / 25.0))
    total = (
        sharpness_score * 0.55
        + exposure_score * 0.35
        + duration_score * 0.10
    )
    total = round(max(0.0, min(100.0, total)), 1)

    if total >= 82:
        label = "excelente"
    elif total >= 68:
        label = "boa"
    elif total >= 52:
        label = "utilizavel"
    else:
        label = "fraca"

    return {
        "score": total,
        "label": label,
        "sharpness_score": round(sharpness_score, 1),
        "quality_metric": "blurdetect-pixel-v2",
        "exposure_score": round(exposure_score, 1),
        "duration_score": round(duration_score, 1),
        "yavg": None if yavg is None else round(float(yavg), 3),
        "blur": None if blur is None else round(float(blur), 5),
    }


def _sample_indices(total, limit):
    if total <= 0:
        return []
    if total <= limit:
        return list(range(total))
    if limit <= 1:
        return [0]

    return sorted({
        int(round(index * (total - 1) / (limit - 1)))
        for index in range(limit)
    })


class VisualAnalyzer:
    def __init__(self, ffmpeg_path, runner=run_media):
        self.ffmpeg_path = ffmpeg_path
        self.runner = runner

    def analyze(
        self,
        source,
        duration_ms,
        *,
        cancel=None,
        scene_threshold=0.30,
        max_quality_samples=36,
        stage=lambda text: None,
        progress=lambda value: None,
    ):
        if not self.ffmpeg_path:
            raise ProcessingError("FFmpeg não encontrado para análise visual.")

        source = Path(source).expanduser().resolve()
        if not source.exists():
            raise ProcessingError("O vídeo não foi encontrado para análise visual.")

        stage("Detectando mudanças de cena...")
        progress(5)

        def scene_progress(value):
            value = max(0, min(100, int(value)))
            progress(5 + int(value * 0.55))

        cuts = self.detect_scene_changes(
            source,
            duration_ms,
            threshold=scene_threshold,
            cancel=cancel,
            progress=scene_progress,
        )
        scenes = build_scene_ranges(cuts, duration_ms)

        stage("Avaliando qualidade dos takes...")
        progress(60)
        sample_indices = _sample_indices(len(scenes), max_quality_samples)
        sampled_indices = set(sample_indices)
        sampled = 0

        for position, scene_index in enumerate(sample_indices):
            scene = scenes[scene_index]
            scene["sample_ms"] = int((scene["start_ms"] + scene["end_ms"]) / 2)
            try:
                metrics = self.sample_quality(
                    source,
                    scene["sample_ms"],
                    scene["duration_ms"],
                    cancel=cancel,
                )
            except ProcessingError:
                metrics = score_visual_sample(duration_ms=scene["duration_ms"])
                metrics["degraded"] = True

            measured = not metrics.get("degraded") and (metrics.get("yavg") is not None or metrics.get("blur") is not None)
            metrics["sampled"] = measured
            metrics["estimated"] = not measured
            scene["quality"] = metrics
            sampled += int(measured)
            quality_percent = int((position + 1) * 100 / max(1, len(sample_indices)))
            progress(60 + int(quality_percent * 0.35))

        for index, scene in enumerate(scenes):
            if index in sampled_indices:
                continue
            metrics = score_visual_sample(duration_ms=scene["duration_ms"])
            metrics["sampled"] = False
            metrics["estimated"] = True
            scene["sample_ms"] = int((scene["start_ms"] + scene["end_ms"]) / 2)
            scene["quality"] = metrics

        ranked = sorted(
            (scene for scene in scenes if isinstance(scene.get("quality"), dict)),
            key=lambda item: item["quality"]["score"],
            reverse=True,
        )
        average = (
            round(sum(item["quality"]["score"] for item in ranked) / len(ranked), 1)
            if ranked
            else None
        )

        progress(100)
        stage("Análise visual concluída.")
        return {
            "schema_version": "0.2",
            "engine": SCENE_ENGINE,
            "scene_threshold": float(scene_threshold),
            "scenes": scenes,
            "summary": {
                "scene_count": len(scenes),
                "quality_samples": sampled,
                "estimated_quality_scenes": max(0, len(scenes) - sampled),
                "average_quality": average,
                "best_scene_ids": [item["id"] for item in ranked[:12]],
            },
        }

    def detect_scene_changes(
        self,
        source,
        duration_ms,
        *,
        threshold=0.30,
        cancel=None,
        progress=lambda value: None,
    ):
        filter_expr = (
            "scale=320:-2:flags=fast_bilinear,"
            f"select=gt(scene\\,{float(threshold):.3f}),showinfo"
        )
        command = [
            self.ffmpeg_path,
            "-hide_banner",
            "-nostdin",
            "-v",
            "info",
            "-i",
            str(source),
            "-vf",
            filter_expr,
            "-an",
            "-sn",
            "-dn",
            "-f",
            "null",
            "-",
        ]

        if self.runner is run_media:
            _, stderr = run_media_progress(
                command,
                duration_ms=max(1, int(duration_ms)),
                progress=progress,
                cancel=cancel,
                timeout=300,
            )
        else:
            progress(5)
            _, stderr = self.runner(command, cancel=cancel, timeout=300)
            progress(100)

        values = []
        for match in PTS_RE.finditer(stderr):
            milliseconds = int(round(float(match.group(1)) * 1000))
            if 0 < milliseconds < int(duration_ms):
                values.append(milliseconds)
        cuts = sorted(set(values))
        # Short adjacent detections may be flashes. Verify the actual pixels;
        # a short genuine shot must not be discarded merely for being short.
        remove = set()
        checked = 0
        for first, second in zip(cuts, cuts[1:]):
            if first in remove or second - first > 200 or first < 100:
                continue
            if second + 120 >= duration_ms or checked >= 40:
                continue
            check_cancelled(cancel)
            checked += 1
            try:
                frames = [self._gray_sample(source, t, cancel=cancel)
                          for t in (first - 100, (first + second) // 2, second + 100)]
            except ProcessingError:
                continue
            if _is_flash_triplet(*frames):
                remove.update((first, second))
        return [cut for cut in cuts if cut not in remove]

    def _gray_sample(self, source, time_ms, *, cancel=None):
        with tempfile.TemporaryDirectory(prefix="takedream-flash-") as directory:
            destination = Path(directory) / "sample.raw"
            self.runner([
                self.ffmpeg_path, "-hide_banner", "-nostdin", "-v", "error",
                "-ss", f"{time_ms / 1000:.3f}", "-i", str(source),
                "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=32:18,format=gray",
                "-f", "rawvideo", "-y", str(destination),
            ], cancel=cancel, timeout=30)
            if not destination.is_file():
                return b""
            data = destination.read_bytes()
            return data if len(data) == 32 * 18 else b""

    def sample_quality(self, source, sample_ms, duration_ms, *, cancel=None):
        seconds = max(0.0, float(sample_ms) / 1000.0)
        filters = (
            "scale=320:-2:flags=bilinear,"
            "signalstats,"
            "metadata=print:key=lavfi.signalstats.YAVG,"
            "blurdetect=block_width=32:block_height=32:block_pct=80"
        )
        command = [
            self.ffmpeg_path,
            "-hide_banner",
            "-nostdin",
            "-v",
            "info",
            "-ss",
            f"{seconds:.3f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            filters,
            "-an",
            "-f",
            "null",
            "-",
        ]
        stdout, stderr = self.runner(command, cancel=cancel, timeout=60)
        text = stdout + "\n" + stderr

        yavg_match = YAVG_RE.search(text)
        blur_match = BLUR_RE.search(text)
        yavg = float(yavg_match.group(1)) if yavg_match else None
        blur = float(blur_match.group(1)) if blur_match else None

        return score_visual_sample(
            yavg=yavg,
            blur=blur,
            duration_ms=duration_ms,
        )
