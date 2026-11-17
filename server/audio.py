"""Deterministic WAV assembly utilities."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf


TARGET_SAMPLE_RATE = 24_000


class AudioError(RuntimeError):
    """Raised for invalid or undecodable audio."""


def read_mono(path: Path) -> tuple[np.ndarray, int]:
    """Read an audio file as mono float32 and return its original sample rate."""
    try:
        data, sample_rate = sf.read(path, dtype="float32", always_2d=True)
    except Exception as exc:
        raise AudioError(f"cannot decode audio: {path.name}") from exc
    if data.size == 0:
        raise AudioError("audio contains no samples")
    return data.mean(axis=1, dtype=np.float32), int(sample_rate)


def resample_mono(samples: np.ndarray, source_rate: int, target_rate: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    """Resample mono audio with linear interpolation, adequate for short TTS turns."""
    if source_rate == target_rate:
        return samples.astype(np.float32, copy=False)
    if source_rate <= 0 or target_rate <= 0:
        raise AudioError("invalid sample rate")
    target_length = max(1, round(len(samples) * target_rate / source_rate))
    source_positions = np.arange(len(samples), dtype=np.float64)
    target_positions = np.linspace(0, len(samples) - 1, target_length, dtype=np.float64)
    resampled = np.interp(target_positions, source_positions, samples)
    return resampled.astype(np.float32)


def trim_samples(samples: np.ndarray, duration_ms: int, sample_rate: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    """Trim a segment to a millisecond boundary."""
    sample_count = max(0, round(duration_ms * sample_rate / 1000))
    return samples[:sample_count]


def write_dual_track(
    output_dir: Path,
    *,
    duration_ms: int,
    user_segments: list[tuple[int, np.ndarray]],
    assistant_segments: list[tuple[int, np.ndarray]],
) -> dict[str, Any]:
    """Mix scheduled user and assistant segments into mono tracks and a stereo mix."""
    output_dir.mkdir(parents=True, exist_ok=True)
    sample_count = max(1, round(duration_ms * TARGET_SAMPLE_RATE / 1000))
    user_track = np.zeros(sample_count, dtype=np.float32)
    assistant_track = np.zeros(sample_count, dtype=np.float32)

    def place(target: np.ndarray, start_ms: int, samples: np.ndarray) -> None:
        start = max(0, round(start_ms * TARGET_SAMPLE_RATE / 1000))
        end = min(sample_count, start + len(samples))
        if end > start:
            target[start:end] += samples[: end - start]

    for start_ms, samples in user_segments:
        place(user_track, start_ms, samples)
    for start_ms, samples in assistant_segments:
        place(assistant_track, start_ms, samples)

    mix = np.stack((assistant_track, user_track), axis=1)
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 0.96:
        mix = mix * (0.96 / peak)

    user_path = output_dir / "user.wav"
    assistant_path = output_dir / "assistant.wav"
    mix_path = output_dir / "mix.wav"
    sf.write(user_path, np.clip(user_track, -1.0, 1.0), TARGET_SAMPLE_RATE, subtype="PCM_16")
    sf.write(
        assistant_path,
        np.clip(assistant_track, -1.0, 1.0),
        TARGET_SAMPLE_RATE,
        subtype="PCM_16",
    )
    sf.write(mix_path, np.clip(mix, -1.0, 1.0), TARGET_SAMPLE_RATE, subtype="PCM_16")

    return {
        "duration_ms": duration_ms,
        "sample_rate": TARGET_SAMPLE_RATE,
        "tracks": {
            "user": _file_info(user_path),
            "assistant": _file_info(assistant_path),
            "mix": _file_info(mix_path),
        },
    }


def normalize_to_wav(
    source: Path,
    target: Path,
    sample_rate: int = TARGET_SAMPLE_RATE,
) -> Path:
    """Transcode an uploaded browser recording to mono PCM WAV."""
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(source),
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=120)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise AudioError("uploaded audio could not be converted") from exc
    if not target.exists() or target.stat().st_size == 0:
        raise AudioError("normalized audio is empty")
    return target


def mix_uploaded_tracks(
    output_dir: Path,
    user_path: Path | None,
    assistant_path: Path | None,
) -> dict[str, Any]:
    """Create temporary silence for a missing channel and write a stereo mix."""
    user_samples = np.array([], dtype=np.float32)
    assistant_samples = np.array([], dtype=np.float32)
    if user_path and user_path.exists():
        user_samples, source_rate = read_mono(user_path)
        user_samples = resample_mono(user_samples, source_rate)
    if assistant_path and assistant_path.exists():
        assistant_samples, source_rate = read_mono(assistant_path)
        assistant_samples = resample_mono(assistant_samples, source_rate)
    if not len(user_samples) and not len(assistant_samples):
        raise AudioError("at least one track must contain audio")

    duration_ms = round(
        max(len(user_samples), len(assistant_samples)) * 1000 / TARGET_SAMPLE_RATE
    )
    return write_dual_track(
        output_dir,
        duration_ms=duration_ms,
        user_segments=[(0, user_samples)] if len(user_samples) else [],
        assistant_segments=[(0, assistant_samples)] if len(assistant_samples) else [],
    )


def _file_info(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "path": path.name,
        "bytes": path.stat().st_size,
        "sha256": digest,
    }


def sha256_json(value: Any) -> str:
    """Hash canonical JSON so release manifests are reproducible."""
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
