"""Lightweight, low-RAM screen capture & JPEG frame streaming helper."""

from __future__ import annotations

import io
import threading
from dataclasses import dataclass

import mss
from PIL import Image, ImageChops


@dataclass(frozen=True)
class ScreenInfo:
    left: int
    top: int
    width: int
    height: int


class ScreenCapture:
    """Thread-safe screen capturer that compresses frames to small JPEGs."""

    def __init__(
        self,
        *,
        monitor_index: int = 1,
        max_width: int = 1280,
        jpeg_quality: int = 62,
        skip_unchanged: bool = True,
    ) -> None:
        self.monitor_index = monitor_index
        self.max_width = max_width
        self.jpeg_quality = jpeg_quality
        self.skip_unchanged = skip_unchanged

        self._tls = threading.local()
        self._last_thumb: Image.Image | None = None
        self._info = self._read_info()

    def _get_sct(self) -> mss.base.MSSBase:
        sct = getattr(self._tls, "sct", None)
        if sct is None:
            sct = mss.mss()
            self._tls.sct = sct
        return sct

    def _resolve_monitor(self, sct: mss.base.MSSBase) -> dict[str, int]:
        monitors = sct.monitors
        idx = self.monitor_index if self.monitor_index < len(monitors) else (1 if len(monitors) > 1 else 0)
        return monitors[idx]

    def _read_info(self) -> ScreenInfo:
        sct = self._get_sct()
        mon = self._resolve_monitor(sct)
        return ScreenInfo(
            left=int(mon["left"]),
            top=int(mon["top"]),
            width=int(mon["width"]),
            height=int(mon["height"]),
        )

    @property
    def info(self) -> ScreenInfo:
        return self._info

    def to_screen_coords(self, norm_x: float, norm_y: float) -> tuple[int, int]:
        """Map normalized [0..1000] model coordinates to physical Windows pixels."""
        x_clamped = max(0.0, min(1000.0, float(norm_x)))
        y_clamped = max(0.0, min(1000.0, float(norm_y)))
        px = self._info.left + int(round((x_clamped / 1000.0) * (self._info.width - 1)))
        py = self._info.top + int(round((y_clamped / 1000.0) * (self._info.height - 1)))
        return px, py

    def capture_jpeg(self, *, force: bool = False) -> bytes | None:
        """Capture monitor as JPEG bytes. Returns None if unchanged and skip_unchanged is True."""
        sct = self._get_sct()
        mon = self._resolve_monitor(sct)
        self._info = ScreenInfo(
            left=int(mon["left"]),
            top=int(mon["top"]),
            width=int(mon["width"]),
            height=int(mon["height"]),
        )

        shot = sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.rgb)
        del shot

        # Resize ONCE first, then derive the tiny idle-diff thumbnail from the resized image
        if img.width > self.max_width:
            ratio = self.max_width / float(img.width)
            new_h = max(1, int(round(img.height * ratio)))
            img = img.resize((self.max_width, new_h), Image.Resampling.BILINEAR)

        # Tiny C-speed grayscale thumbnail diff to avoid sending idle frames
        thumb = img.resize((96, 54), Image.Resampling.NEAREST).convert("L")
        if self.skip_unchanged and not force and self._last_thumb is not None:
            diff = ImageChops.difference(thumb, self._last_thumb)
            # Ignore tiny cursor-blink/video-noise jitter; send on any meaningful change
            hist = diff.histogram()
            if sum(hist[10:]) < 6:
                return None
        self._last_thumb = thumb

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=False)
        return buf.getvalue()
