"""Runtime dependency probing for the first-run health check.

Subby leans on a few external programs that pip can't install: ffmpeg (audio
extraction + sync), a JS runtime for yt-dlp's challenge solver (YouTube), and
optionally a CUDA stack for fast transcription. New users otherwise hit these
as cryptic mid-workflow failures; the onboarding screen surfaces them up front
with copy-paste install hints.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class DepStatus:
    key: str
    name: str
    ok: bool
    detail: str  # short human status ("found: /usr/bin/ffmpeg" / "not found")
    required: bool  # True = core features break without it
    hint: str = ""  # how to install it, shown when missing


def _install_hint(arch_pkg: str, generic: str = "") -> str:
    """A per-platform install hint. We target Arch/pacman first since that's the
    primary platform, with a generic fallback for everything else."""
    if sys.platform.startswith("linux"):
        return f"Install with your package manager, e.g. `sudo pacman -S {arch_pkg}`."
    return generic or f"Install '{arch_pkg}' with your system package manager."


def check_ffmpeg() -> DepStatus:
    path = shutil.which("ffmpeg")
    return DepStatus(
        key="ffmpeg",
        name="ffmpeg",
        ok=path is not None,
        detail=f"found: {path}" if path else "not found on PATH",
        required=True,
        hint=_install_hint("ffmpeg"),
    )


def check_js_runtime() -> DepStatus:
    """yt-dlp's challenge solver needs deno or node to expose YouTube formats."""
    found = next((b for b in ("deno", "node") if shutil.which(b)), None)
    return DepStatus(
        key="js_runtime",
        name="JS runtime (deno/node)",
        ok=found is not None,
        detail=f"found: {found}" if found else "neither deno nor node found",
        # Only YouTube downloads need it; local files / Jimaku don't.
        required=False,
        hint=_install_hint("deno", "Install Deno from https://deno.com or Node.js."),
    )


def check_cuda() -> DepStatus:
    """Optional: GPU acceleration for Whisper. CPU works without it, just slower."""
    try:
        from .transcribe.faster_whisper import cuda_libs_available

        ok = cuda_libs_available()
    except Exception:  # noqa: BLE001
        ok = False
    return DepStatus(
        key="cuda",
        name="CUDA acceleration",
        ok=ok,
        detail="available — Whisper will use the GPU" if ok else "not available — Whisper runs on CPU",
        required=False,
        hint="Optional. Without a CUDA runtime, transcription falls back to CPU.",
    )


def check_uv() -> DepStatus:
    path = shutil.which("uv")
    return DepStatus(
        key="uv",
        name="uv",
        ok=path is not None,
        detail=f"found: {path}" if path else "not found on PATH",
        # Only needed to install SubPlz (Read-Along) from the app.
        required=False,
        hint="Optional. Needed only to install SubPlz for the Read-Along tab. "
        "See https://docs.astral.sh/uv/.",
    )


def check_all() -> list[DepStatus]:
    """All probes, required ones first."""
    return [
        check_ffmpeg(),
        check_js_runtime(),
        check_cuda(),
        check_uv(),
    ]


def missing_required(statuses: list[DepStatus] | None = None) -> list[DepStatus]:
    statuses = statuses if statuses is not None else check_all()
    return [s for s in statuses if s.required and not s.ok]
