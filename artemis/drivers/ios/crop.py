"""Compatibility re-export: the crop detector now lives in ``artemis.adapters.crop``."""

from __future__ import annotations

from artemis.adapters.crop import detect_uvc_crop

__all__ = ["detect_uvc_crop"]
