from __future__ import annotations

import ctypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from .backend import (
    ProgressFn,
    Segment,
    TranscriptionCancelled,
    TranscriptionError,
)


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size_label: str
    notes: str


MODEL_INFO: tuple[ModelInfo, ...] = (
    ModelInfo("tiny", "~75 MB", "Very fast, low accuracy"),
    ModelInfo("base", "~150 MB", "Fast, basic accuracy"),
    ModelInfo("small", "~500 MB", "Acceptable Japanese accuracy"),
    ModelInfo("medium", "~1.5 GB", "Solid Japanese accuracy"),
    ModelInfo("large-v3", "~3 GB", "Best Japanese accuracy"),
)

AVAILABLE_MODELS: tuple[str, ...] = tuple(m.name for m in MODEL_INFO)


_CUBLAS_CANDIDATES = ("libcublas.so.12", "libcublas.so.11")
_CUDNN_CANDIDATES = ("libcudnn.so.9", "libcudnn.so.8", "libcudnn.so.7")


def _can_load(names: tuple[str, ...]) -> bool:
    for name in names:
        try:
            ctypes.CDLL(name)
            return True
        except OSError:
            continue
    return False


def _bundled_nvidia_lib_dirs() -> list[Path]:
    """Lib dirs from `nvidia-cublas-cu12` / `nvidia-cudnn-cu12` wheels, if installed.

    These dirs aren't on ld.so's search path by default — site-packages locations
    aren't searched. We preload from them explicitly.
    """
    dirs: list[Path] = []
    for mod_name in ("nvidia.cublas.lib", "nvidia.cudnn.lib"):
        try:
            mod = __import__(mod_name, fromlist=["__path__"])
        except ImportError:
            continue
        for p in getattr(mod, "__path__", []):
            d = Path(p)
            if d.is_dir():
                dirs.append(d)
    return dirs


_libs_preloaded = False


def _preload_bundled_nvidia_libs() -> None:
    """dlopen every libcu*/libcudnn* from the nvidia wheels with RTLD_GLOBAL.

    Once loaded under a SONAME, subsequent dlopen(libcublas.so.12) calls inside
    CTranslate2 return the cached handle instead of searching the filesystem.
    """
    global _libs_preloaded
    if _libs_preloaded:
        return
    _libs_preloaded = True
    for d in _bundled_nvidia_lib_dirs():
        for so in sorted(d.glob("lib*.so.*")):
            try:
                ctypes.CDLL(str(so), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                # Some libs (e.g. older cuDNN sub-libs) depend on others loaded
                # later in the iteration — a single retry catches that ordering.
                pass
    # Second pass to pick up libs whose deps weren't loaded the first time.
    for d in _bundled_nvidia_lib_dirs():
        for so in sorted(d.glob("lib*.so.*")):
            try:
                ctypes.CDLL(str(so), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass


def cuda_libs_available() -> bool:
    """Cheap runtime probe — are the libs CTranslate2 needs actually loadable?

    Checks the system loader first; if that fails, preloads the bundled
    nvidia-cublas-cu12 / nvidia-cudnn-cu12 wheels and re-checks.
    """
    if _can_load(_CUBLAS_CANDIDATES) and _can_load(_CUDNN_CANDIDATES):
        return True
    _preload_bundled_nvidia_libs()
    return _can_load(_CUBLAS_CANDIDATES) and _can_load(_CUDNN_CANDIDATES)


def _pick_device_and_compute(device_pref: str) -> tuple[str, str]:
    """Resolve device + compute_type from the user's preference.

    device_pref is "auto" | "cuda" | "cpu". For "auto" we only try CUDA when
    the required runtime libs are actually loadable.
    """
    if device_pref == "cpu":
        return ("cpu", "int8")
    if device_pref == "cuda":
        return ("cuda", "float16")
    # auto
    if cuda_libs_available():
        return ("cuda", "float16")
    return ("cpu", "int8")


class FasterWhisperBackend:
    name = "faster-whisper"

    def __init__(self, *, model: str, device: str = "auto") -> None:
        if model not in AVAILABLE_MODELS:
            raise TranscriptionError(f"unknown whisper model: {model!r}")
        self.model_name = model
        self.device_pref = device
        self._model = None  # lazy
        self._loaded_device: str | None = None

    def _load(self) -> tuple[object, str]:
        if self._model is not None:
            return self._model, self._loaded_device  # type: ignore[return-value]
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise TranscriptionError(
                "faster-whisper is not installed. Reinstall the app with "
                "`uv pip install -e .`."
            ) from exc

        device, compute_type = _pick_device_and_compute(self.device_pref)
        try:
            model = WhisperModel(self.model_name, device=device, compute_type=compute_type)
        except Exception as exc:  # noqa: BLE001
            if self.device_pref == "auto" and device == "cuda":
                # Fall back to CPU on any CUDA failure (missing libs, no GPU, OOM).
                try:
                    model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
                    device = "cpu"
                except Exception as inner:  # noqa: BLE001
                    raise TranscriptionError(
                        f"failed to load Whisper model on CPU fallback: {inner}"
                    ) from inner
            else:
                raise TranscriptionError(f"failed to load Whisper model: {exc}") from exc
        self._model = model
        self._loaded_device = device
        return model, device

    def _force_cpu_reload(self) -> tuple[object, str]:
        """Drop any CUDA model and reload on CPU. Used as a runtime fallback."""
        from faster_whisper import WhisperModel  # type: ignore

        try:
            model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
        except Exception as exc:  # noqa: BLE001
            raise TranscriptionError(f"CPU fallback failed: {exc}") from exc
        self._model = model
        self._loaded_device = "cpu"
        return model, "cpu"

    def transcribe(
        self,
        media: Path,
        *,
        language: str = "ja",
        on_progress: ProgressFn | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> Iterable[Segment]:
        model, device = self._load()
        if on_progress:
            on_progress(0.0, f"loading model on {device}")

        def _start(model_obj):
            segments_iter, info = model_obj.transcribe(
                str(media),
                language=language,
                beam_size=5,
                # Silero VAD: drop silent regions before they trigger phrase loops
                # like "次回予告" or "ご視聴ありがとうございました" that Whisper
                # picked up from anime / YouTube training data.
                vad_filter=True,
                # Stop each segment seeing the previous text — once a hallucination
                # starts, conditioning carries it forward through the whole file.
                condition_on_previous_text=False,
            )
            it = iter(segments_iter)
            # Trip any CUDA-load-at-first-inference here by pulling one segment.
            try:
                first = next(it)
            except StopIteration:
                first = None
            return it, info, first

        try:
            try:
                seg_iter, info, first_seg = _start(model)
            except Exception as exc:  # noqa: BLE001
                # CTranslate2 lazy-loads CUDA libs at first transcribe; if they're
                # missing and the user asked for "auto", fall back to CPU and retry.
                msg = str(exc).lower()
                cuda_hint = any(
                    s in msg for s in ("libcublas", "libcudnn", "cuda", "cudart")
                )
                if device == "cuda" and self.device_pref == "auto" and cuda_hint:
                    if on_progress:
                        on_progress(0.0, "CUDA unavailable, reloading on CPU")
                    model, device = self._force_cpu_reload()
                    seg_iter, info, first_seg = _start(model)
                else:
                    raise
        except TranscriptionError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TranscriptionError(f"transcribe failed: {exc}") from exc

        total = float(getattr(info, "duration", 0.0) or 0.0)
        out: list[Segment] = []

        def _fmt(sec: float) -> str:
            sec = max(0, int(sec))
            h, rem = divmod(sec, 3600)
            m, s = divmod(rem, 60)
            if h:
                return f"{h}:{m:02d}:{s:02d}"
            return f"{m}:{s:02d}"

        total_str = _fmt(total) if total > 0 else "?"

        def _emit(seg) -> None:
            out.append(Segment(start=float(seg.start), end=float(seg.end), text=seg.text))
            if on_progress:
                frac = min(1.0, float(seg.end) / total) if total > 0 else 0.0
                on_progress(frac, f"transcribing {_fmt(seg.end)} / {total_str}")

        if should_cancel and should_cancel():
            raise TranscriptionCancelled("cancelled")
        if first_seg is not None:
            _emit(first_seg)
        for seg in seg_iter:
            if should_cancel and should_cancel():
                raise TranscriptionCancelled("cancelled")
            _emit(seg)

        if on_progress:
            on_progress(1.0, f"transcribed {total_str}")
        return out
