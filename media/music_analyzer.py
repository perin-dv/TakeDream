from __future__ import annotations

import math
import tempfile
import wave
from array import array
from pathlib import Path
from statistics import median

from core.processing import ProcessingError, check_cancelled
from media.process import run_media


MUSIC_ENGINE = "local-music-structure-v2"


def _rhythm_structure(energies, positions_ms, duration_ms):
    """Estimate a pulse from actual energy attacks; never synthesize beats."""
    if len(energies) < 10 or max(energies, default=0.0) < 0.002:
        return {"onsets_ms": [], "beat_points_ms": [], "beat_confidence": 0.0,
                "beat_tempo_bpm": None, "phrase_candidates_ms": [],
                "meter": None, "downbeats_ms": []}

    peak = max(energies)
    flux = [0.0] + [max(0.0, b - a) / peak
                    for a, b in zip(energies, energies[1:])]
    threshold = max(0.075, median(flux) * 4.0)
    attacks = []
    for i in range(1, len(flux)):
        if flux[i] < threshold or flux[i] < flux[i - 1]:
            continue
        if i + 1 < len(flux) and flux[i] < flux[i + 1]:
            continue
        point = positions_ms[i]
        if attacks and point - attacks[-1][0] < 100:
            if flux[i] > attacks[-1][1]:
                attacks[-1] = (point, flux[i])
            continue
        attacks.append((point, flux[i]))
    onsets = [point for point, _ in attacks if 0 < point < duration_ms]
    intervals = [b - a for a, b in zip(onsets, onsets[1:])]
    plausible = [x for x in intervals if 333 <= x <= 1000]
    tempo = None
    confidence = 0.0
    beats = []
    if len(plausible) >= 3:
        period = median(plausible)
        matches = [abs(x - period) <= max(45, period * 0.10) for x in intervals]
        confidence = sum(matches) / max(1, len(intervals))
        if confidence >= 0.65:
            tempo = round(60000.0 / period, 1)
            beats = sorted({p for i, good in enumerate(matches) if good
                            for p in (onsets[i], onsets[i + 1])})

    # Sparse sustained energy shifts, not asserted bars/downbeats.
    step = max(1, int(round(1500 / max(1, positions_ms[1] - positions_ms[0]))))
    prefix = [0.0]
    for value in energies:
        prefix.append(prefix[-1] + value / peak)
    changes = []
    for i in range(step, len(energies) - step, max(1, step // 5)):
        before = (prefix[i] - prefix[i - step]) / step
        after = (prefix[i + step] - prefix[i]) / step
        if abs(after - before) >= 0.14:
            changes.append((positions_ms[i], abs(after - before)))
    phrases = []
    for point, strength in sorted(changes, key=lambda row: -row[1]):
        if 4000 <= point <= duration_ms - 4000 and all(
                abs(point - old) >= 6000 for old in phrases):
            phrases.append(point)
    return {"onsets_ms": onsets, "beat_points_ms": beats,
            "beat_confidence": round(confidence, 3), "beat_tempo_bpm": tempo,
            "phrase_candidates_ms": sorted(phrases), "meter": None,
            "downbeats_ms": []}


class MusicAnalyzer:
    """Local music structure analyzer used by wedding/reference editing.

    V1 extracts a mono PCM WAV with FFmpeg and measures energy peaks and
    transitions. `tempo_bpm_estimate` is deliberately labelled as an estimate;
    it is not intended to replace a dedicated musical beat tracker.
    """

    def __init__(self, ffmpeg_path=None, runner=run_media):
        self.ffmpeg_path = ffmpeg_path
        self.runner = runner

    def analyze(
        self,
        source,
        *,
        cancel=None,
        stage=lambda text: None,
        progress=lambda value: None,
    ):
        source = Path(source).expanduser().resolve()
        if not source.exists():
            raise ProcessingError("A musica selecionada nao foi encontrada.")

        check_cancelled(cancel)
        stage("Preparando audio para analisar ritmo...")
        progress(5)

        if source.suffix.lower() == ".wav":
            try:
                result = self.analyze_wav(source, cancel=cancel)
            except (wave.Error, EOFError):
                result = None
            if result is not None:
                progress(100)
                stage("Analise musical concluida.")
                return result

        if not self.ffmpeg_path:
            raise ProcessingError(
                "FFmpeg nao encontrado para analisar a musica selecionada."
            )

        with tempfile.TemporaryDirectory(prefix="takedream-music-") as temporary:
            wav_path = Path(temporary) / "music-analysis.wav"
            command = [
                self.ffmpeg_path,
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(source),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "22050",
                "-c:a",
                "pcm_s16le",
                "-y",
                str(wav_path),
            ]
            self.runner(command, cancel=cancel, timeout=600)
            check_cancelled(cancel)
            progress(35)
            result = self.analyze_wav(wav_path, cancel=cancel)

        progress(100)
        stage("Analise musical concluida.")
        return result

    @staticmethod
    def analyze_wav(path, *, cancel=None, frame_ms=100):
        path = Path(path)
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            total_frames = handle.getnframes()

            if sample_width != 2:
                raise ProcessingError(
                    "A analise musical V1 espera audio PCM de 16 bits."
                )
            if sample_rate <= 0 or total_frames <= 0:
                raise ProcessingError("Audio invalido para analise musical.")

            samples_per_window = max(1, int(sample_rate * frame_ms / 1000))
            bytes_per_window = samples_per_window * channels * sample_width
            energies = []
            positions_ms = []
            rhythm_energies = []
            rhythm_positions = []
            rhythm_window = max(1, int(sample_rate * 0.020))
            frame_cursor = 0

            while True:
                check_cancelled(cancel)
                raw = handle.readframes(samples_per_window)
                if not raw:
                    break
                values = array("h")
                values.frombytes(raw[: bytes_per_window])
                if not values:
                    break

                if channels > 1:
                    mono = []
                    for index in range(0, len(values) - channels + 1, channels):
                        mono.append(
                            sum(values[index:index + channels]) / channels
                        )
                    values_for_rms = mono
                else:
                    values_for_rms = values

                for offset in range(0, len(values_for_rms), rhythm_window):
                    part = values_for_rms[offset:offset + rhythm_window]
                    rhythm_energies.append(math.sqrt(sum(float(v) * float(v) for v in part) / len(part)) / 32768.0)
                    rhythm_positions.append(int(round((frame_cursor + offset) * 1000 / sample_rate)))

                square_sum = sum(float(value) * float(value) for value in values_for_rms)
                rms = math.sqrt(square_sum / max(1, len(values_for_rms))) / 32768.0
                energies.append(max(0.0, min(1.0, rms)))
                positions_ms.append(int(round(frame_cursor * 1000 / sample_rate)))
                frame_cursor += len(raw) // (channels * sample_width)

        duration_ms = int(round(total_frames * 1000 / sample_rate))
        if not energies:
            raise ProcessingError("Nao foi possivel medir a energia da musica.")

        maximum = max(energies) or 1.0
        normalized = [value / maximum for value in energies]
        baseline = median(normalized)
        threshold = max(0.22, min(0.78, baseline * 1.45))

        peaks = []
        last_peak_ms = -1000
        for index in range(1, len(normalized) - 1):
            value = normalized[index]
            if value < threshold:
                continue
            if value < normalized[index - 1] or value < normalized[index + 1]:
                continue
            position = positions_ms[index]
            if position - last_peak_ms < 280:
                if peaks and value > peaks[-1]["strength"]:
                    peaks[-1] = {"time_ms": position, "strength": round(value, 4)}
                    last_peak_ms = position
                continue
            peaks.append({"time_ms": position, "strength": round(value, 4)})
            last_peak_ms = position

        intervals = [
            peaks[index]["time_ms"] - peaks[index - 1]["time_ms"]
            for index in range(1, len(peaks))
            if 280 <= peaks[index]["time_ms"] - peaks[index - 1]["time_ms"] <= 1800
        ]
        tempo = None
        if intervals:
            interval = median(intervals)
            if interval > 0:
                tempo = 60000.0 / interval
                while tempo < 60:
                    tempo *= 2
                while tempo > 180:
                    tempo /= 2
                tempo = round(tempo, 1)

        transitions = []
        for index in range(2, len(normalized)):
            before = sum(normalized[max(0, index - 3):index]) / min(3, index)
            after_slice = normalized[index:min(len(normalized), index + 3)]
            if not after_slice:
                continue
            after = sum(after_slice) / len(after_slice)
            delta = after - before
            if abs(delta) >= 0.22:
                position = positions_ms[index]
                if not transitions or position - transitions[-1]["time_ms"] >= 800:
                    transitions.append(
                        {
                            "time_ms": position,
                            "direction": "up" if delta > 0 else "down",
                            "strength": round(abs(delta), 4),
                        }
                    )

        section_count = 8
        energy_sections = []
        for section in range(section_count):
            start_index = int(len(normalized) * section / section_count)
            end_index = int(len(normalized) * (section + 1) / section_count)
            values = normalized[start_index:max(start_index + 1, end_index)]
            energy_sections.append(
                {
                    "index": section,
                    "start_ms": int(duration_ms * section / section_count),
                    "end_ms": int(duration_ms * (section + 1) / section_count),
                    "energy": round(sum(values) / max(1, len(values)), 4),
                }
            )

        strongest = sorted(peaks, key=lambda item: item["strength"], reverse=True)[:24]
        edit_points = sorted(
            {
                int(item["time_ms"])
                for item in strongest + transitions
                if 0 < int(item["time_ms"]) < duration_ms
            }
        )

        check_cancelled(cancel)
        rhythm = _rhythm_structure(rhythm_energies, rhythm_positions, duration_ms)
        check_cancelled(cancel)
        return {
            "schema_version": "0.2",
            "engine": MUSIC_ENGINE,
            **rhythm,
            "duration_ms": duration_ms,
            "sample_rate": sample_rate,
            "analysis_window_ms": int(frame_ms),
            "tempo_bpm_estimate": rhythm["beat_tempo_bpm"] or tempo,
            "energy_average": round(sum(normalized) / len(normalized), 4),
            "energy_peak_count": len(peaks),
            "energy_peaks": peaks,
            "transitions": transitions,
            "energy_sections": energy_sections,
            "edit_points_ms": edit_points,
        }
