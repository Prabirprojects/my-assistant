"""Zero-overhead Skydive safety & human-takeover controller (Windows ctypes)."""

from __future__ import annotations

import ctypes
import re
import threading
import time
from ctypes import wintypes
from typing import Callable

VK_ESCAPE = 0x1B
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_Q = 0x51

_user32 = ctypes.windll.user32


def enable_dpi_awareness() -> None:
    """Ensure screen coordinates match physical pixels on high-DPI Windows displays."""
    try:
        # Per-monitor DPI aware v2 (-4)
        _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass


def get_cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _key_down(vk: int) -> bool:
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


# Patterns that require explicit verbal confirmation before executing.
_DANGEROUS_SHELL_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\brm\s+-[a-z]*r",
        r"\bdel\b.*/[sqf]",
        r"\berase\b.*/[sqf]",
        r"\brd\b.*/s",
        r"\brmdir\b.*/s",
        r"\bremove-item\b.*-recurse",
        r"\bformat-volume\b|\bformat\s+[a-z]:",
        r"\bdiskpart\b",
        r"\bclear-disk\b|\binitialize-disk\b",
        r"\bshutdown\b|\brestart-computer\b|\bstop-computer\b",
        r"\breg\s+delete\b",
        r"\bremove-itemproperty\b",
        r"\bstop-process\b.*-force",
        r"\btaskkill\b.*/f",
        r"\bbcdedit\b",
        r"\bcipher\s+/w",
        r"\bgit\s+push\b.*--force|\bgit\s+reset\s+--hard|\bgit\s+clean\s+-[a-z]*f",
        r"\bset-executionpolicy\b",
        r"\bnet\s+user\b.*(/delete|/add)",
        r"\bdisable-netadapter\b",
        r"\binvoke-expression\b|\biex\s*\(",
    )
)

_DANGEROUS_HOTKEYS: set[frozenset[str]] = {
    frozenset({"shift", "delete"}),
    frozenset({"shift", "del"}),
    frozenset({"alt", "f4"}),
    frozenset({"ctrl", "alt", "delete"}),
    frozenset({"ctrl", "alt", "del"}),
}


def check_dangerous_shell(command: str) -> str | None:
    """Return a short reason if a shell command is destructive, else None."""
    for pat in _DANGEROUS_SHELL_PATTERNS:
        m = pat.search(command)
        if m:
            return f"Destructive pattern detected: '{m.group(0)}'"
    return None


def check_dangerous_hotkey(keys: list[str]) -> str | None:
    norm = frozenset(k.strip().lower().replace("control", "ctrl") for k in keys)
    if norm in _DANGEROUS_HOTKEYS:
        return f"High-impact hotkey detected: {'+'.join(keys)}"
    return None


class SafetyController:
    """Monitors global double-Esc (pause/resume), Ctrl+Alt+Q (quit), and mouse takeover."""

    def __init__(
        self,
        *,
        mouse_takeover_enabled: bool = True,
        mouse_takeover_px: int = 45,
        on_pause: Callable[[str], None] | None = None,
        on_resume: Callable[[str], None] | None = None,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.paused = False
        self.quit_requested = False
        self.mouse_takeover_enabled = mouse_takeover_enabled
        self.mouse_takeover_px = mouse_takeover_px

        self._on_pause = on_pause
        self._on_resume = on_resume
        self._on_quit = on_quit

        # Last position where the AI placed the cursor (plus grace window)
        self._ai_cursor: tuple[int, int] | None = None
        self._ai_acting_until = 0.0
        self._ai_moving = False

        # In-flight tool cancellation token bumped whenever paused/interrupted
        self._action_epoch = 0

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def action_epoch(self) -> int:
        with self._lock:
            return self._action_epoch

    def bump_epoch(self) -> int:
        with self._lock:
            self._action_epoch += 1
            return self._action_epoch

    def mark_ai_move_start(self) -> None:
        with self._lock:
            self._ai_moving = True

    def mark_ai_cursor(self, x: int, y: int, watch_seconds: float = 3.0) -> None:
        with self._lock:
            self._ai_moving = False
            self._ai_cursor = (int(x), int(y))
            self._ai_acting_until = time.monotonic() + watch_seconds

    def clear_ai_cursor(self) -> None:
        with self._lock:
            self._ai_moving = False
            self._ai_cursor = None
            self._ai_acting_until = 0.0

    def pause(self, reason: str) -> None:
        should_cb = False
        with self._lock:
            if not self.paused:
                self.paused = True
                self._action_epoch += 1
                self._ai_cursor = None
                self._ai_moving = False
                should_cb = True
        if should_cb and self._on_pause:
            self._on_pause(reason)

    def resume(self, reason: str) -> None:
        should_cb = False
        with self._lock:
            if self.paused:
                self.paused = False
                self._ai_cursor = None
                self._ai_moving = False
                should_cb = True
        if should_cb and self._on_resume:
            self._on_resume(reason)

    def toggle_pause(self, reason: str) -> bool:
        if self.paused:
            self.resume(reason)
        else:
            self.pause(reason)
        return self.paused

    def request_quit(self) -> None:
        self.quit_requested = True
        self.bump_epoch()
        if self._on_quit:
            self._on_quit()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._watch_loop, name="safety-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=1.0)

    def _watch_loop(self) -> None:
        prev_esc = False
        last_esc_time = 0.0
        prev_quit_combo = False

        while not self._stop_event.is_set():
            # Global Ctrl+Alt+Q to cleanly quit
            quit_combo = _key_down(VK_CONTROL) and _key_down(VK_MENU) and _key_down(VK_Q)
            if quit_combo and not prev_quit_combo:
                self.request_quit()
                return
            prev_quit_combo = quit_combo

            # Global double-tap Escape to pause/resume
            esc = _key_down(VK_ESCAPE)
            if esc and not prev_esc:
                now = time.monotonic()
                if now - last_esc_time <= 0.45:
                    last_esc_time = 0.0
                    self.toggle_pause("Double-tap Escape")
                else:
                    last_esc_time = now
            prev_esc = esc

            # Physical mouse takeover detection while AI is actively controlling
            if self.mouse_takeover_enabled and not self.paused:
                with self._lock:
                    ai_pos = self._ai_cursor
                    watching = (not self._ai_moving) and (time.monotonic() < self._ai_acting_until)
                if ai_pos and watching:
                    cx, cy = get_cursor_pos()
                    dx = cx - ai_pos[0]
                    dy = cy - ai_pos[1]
                    if (dx * dx + dy * dy) >= (self.mouse_takeover_px * self.mouse_takeover_px):
                        self.pause("Mouse movement detected — you have control")

            time.sleep(0.04)  # 25 Hz poll: <0.1% CPU, 0 extra deps
