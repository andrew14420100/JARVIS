"""Voice subsystem for JARVIS.

Heavy optional dependencies are imported lazily so the cloud/web build can run
without the desktop voice stack installed. In particular
``jarvis.voice.italian`` (normalizzazione/streaming/sessione) è solo stdlib e
deve restare importabile sul server AWS senza httpx/torch.
"""
from __future__ import annotations

from typing import Any

_LAZY = {
    "CosyVoiceProxyTTS": ".cosyvoice_stable",
    "LocalSTT": ".stt_stable",
    "LocalTTS": ".tts",
    "WakeWordListener": ".wake_stable",
}

__all__ = list(_LAZY)


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        from importlib import import_module

        module = import_module(_LAZY[name], __name__)
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
