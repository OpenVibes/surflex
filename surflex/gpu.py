"""GPU-only mode (SURFLEX_GPU_ONLY=on): the heavy work (CLIP, Whisper, the synopsis model and the low-speed
encodes) runs on the NVIDIA GPU or not at all. When the GPU is missing or its memory is full, the job
waits in the queue and is tried again a couple of minutes later, instead of falling back to the CPU."""

from __future__ import annotations


class NeedGPU(Exception):
    """The job needs the GPU and can't have it right now; it waits and is retried later."""


def cuda_ok() -> bool:
    """True if an NVIDIA GPU is usable from this process."""
    try:
        import torch  # type: ignore
        return bool(torch.cuda.is_available())
    except Exception:
        pass
    try:
        import ctranslate2  # type: ignore
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def out_of_memory(e: BaseException) -> bool:
    s = f"{type(e).__name__} {e}".lower()
    return "out of memory" in s or "outofmemory" in s or "cuda_error_out_of_memory" in s


def free_cache() -> None:
    try:
        import torch  # type: ignore
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
