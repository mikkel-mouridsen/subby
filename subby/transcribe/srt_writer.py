from __future__ import annotations

from typing import Iterable

from .backend import Segment


def _fmt_timestamp(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    millis = int(round(seconds * 1000))
    hh, rem = divmod(millis, 3_600_000)
    mm, rem = divmod(rem, 60_000)
    ss, ms = divmod(rem, 1000)
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def format_srt(segments: Iterable[Segment]) -> str:
    lines: list[str] = []
    index = 0
    for seg in segments:
        text = seg.text.strip()
        if not text:
            continue
        # Number only the cues we keep, so skipping a blank segment doesn't leave
        # a gap in the sequence (SRT indices should run 1, 2, 3, …).
        index += 1
        lines.append(str(index))
        lines.append(f"{_fmt_timestamp(seg.start)} --> {_fmt_timestamp(seg.end)}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
