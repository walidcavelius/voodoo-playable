"""Stage 4b — Audio extraction: ffmpeg silencedetect → non-silent intervals → OGG clips.

Output clips are inlined as base64 OGG Vorbis at low bitrate (32 kbps mono, 22.05 kHz).
Names are sequential (`sfx_0`, `sfx_1`, …) plus `first_seen_at` so codegen can pick the
right clip per game event from temporal context.

Music-heavy creatives may yield zero clips (silencedetect finds no silence under music) —
this is by design; codegen falls back to silent or Web Audio synth tones.
"""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

import ffmpeg

# Silence detection
SILENCE_DB = -35           # threshold in dBFS
SILENCE_MIN_S = 0.10       # minimum silence to count as a separator

# Clip filtering
MIN_CLIP_S = 0.08          # below this, it's a click/glitch, not an SFX
MAX_CLIP_S = 3.0           # above this, it's music or speech, not an SFX

# OGG encoding
OGG_BITRATE = "32k"
OGG_SAMPLE_RATE = 22050
OGG_CHANNELS = 1


def _audio_streams(video: Path) -> list[dict]:
    probe = ffmpeg.probe(str(video))
    return [s for s in probe.get("streams", []) if s.get("codec_type") == "audio"]


def _audio_duration(video: Path) -> float:
    streams = _audio_streams(video)
    if not streams:
        return 0.0
    if "duration" in streams[0]:
        return float(streams[0]["duration"])
    probe = ffmpeg.probe(str(video))
    return float(probe["format"]["duration"])


def _detect_silences(video: Path) -> list[tuple[float, float]]:
    """Return [(silence_start, silence_end), ...] via ffmpeg's silencedetect filter.

    silencedetect logs to stderr; we run a null-output pass and parse the log.
    """
    try:
        out, err = (
            ffmpeg.input(str(video))
            .filter("silencedetect", noise=f"{SILENCE_DB}dB", d=SILENCE_MIN_S)
            .output("-", format="null")
            .overwrite_output()
            .run(quiet=True, capture_stdout=True, capture_stderr=True)
        )
    except ffmpeg.Error as e:
        # silencedetect on a stream with no audio errors out; treat as "no silences"
        if b"does not contain any stream" in (e.stderr or b""):
            return []
        raise

    text = err.decode("utf-8", errors="ignore")
    silences: list[tuple[float, float]] = []
    pending_start: float | None = None
    for line in text.splitlines():
        m_start = re.search(r"silence_start:\s*([-\d.]+)", line)
        m_end = re.search(r"silence_end:\s*([-\d.]+)", line)
        if m_start:
            pending_start = max(0.0, float(m_start.group(1)))
        elif m_end and pending_start is not None:
            silences.append((pending_start, float(m_end.group(1))))
            pending_start = None
    return silences


def _invert(silences: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    """Convert silence intervals to non-silent intervals over [0, duration]."""
    if duration <= 0:
        return []
    if not silences:
        return [(0.0, duration)]
    out: list[tuple[float, float]] = []
    cursor = 0.0
    for s, e in silences:
        if s > cursor:
            out.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < duration:
        out.append((cursor, duration))
    return out


def _extract_clip(video: Path, start: float, length: float) -> bytes:
    """Return raw OGG Vorbis bytes for the given time window."""
    out, _ = (
        ffmpeg.input(str(video), ss=start, t=length)
        .output(
            "-",
            format="ogg",
            vn=None,
            acodec="libvorbis",
            ar=OGG_SAMPLE_RATE,
            ac=OGG_CHANNELS,
            audio_bitrate=OGG_BITRATE,
        )
        .overwrite_output()
        .run(quiet=True, capture_stdout=True, capture_stderr=True)
    )
    return out


def extract(normalized_video: Path, semantic_spec: dict) -> dict:
    """Extract SFX clips by silence-splitting the video's audio track.

    Returns: {"clips": [{"name", "ogg_b64", "duration_s", "first_seen_at"}, ...]}
    """
    if not _audio_streams(normalized_video):
        return {"clips": []}

    duration = _audio_duration(normalized_video)
    silences = _detect_silences(normalized_video)
    intervals = _invert(silences, duration)
    intervals = [(s, e) for s, e in intervals if MIN_CLIP_S <= (e - s) <= MAX_CLIP_S]

    clips: list[dict] = []
    seen_hashes: set[str] = set()
    for start, end in intervals:
        try:
            ogg_bytes = _extract_clip(normalized_video, start, end - start)
        except ffmpeg.Error:
            continue  # skip on encode failure rather than blow up the stage
        h = hashlib.md5(ogg_bytes).hexdigest()
        if h in seen_hashes:
            continue
        seen_hashes.add(h)
        clips.append(
            {
                "name": f"sfx_{len(clips)}",
                "ogg_b64": base64.b64encode(ogg_bytes).decode("ascii"),
                "duration_s": round(end - start, 3),
                "first_seen_at": round(start, 3),
            }
        )

    return {"clips": clips}
