"""Sleek floating glowing Gemini indicator & search bar (built-in tkinter, zero extra deps).

Features:
- Always-on-top frameless dark pill positioned bottom-center above the Windows taskbar
- Smooth animated Gemini gradient glow border (blue -> purple -> pink) reflecting live state:
    listening  = soft blue/violet pulse
    speaking   = bright violet/magenta glow
    acting     = bright cyan/blue fast shimmer
    paused     = warm amber glow
    connecting = dim slate
- Built-in interactive text input ("Ask Jarvis anything...") — press Enter to send directly
  into the same live Gemini Live session as voice
- Auto-expanding floating output card above the pill for `show_on_screen` text & live replies
- Draggable anywhere on screen, Copy & Dismiss buttons, Pause toggle, Sleep (×) button
"""

from __future__ import annotations

import ctypes
import math
import queue
import threading
import tkinter as tk
from ctypes import wintypes
from typing import Callable


def _get_dpi_scale() -> float:
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        if dpi > 0:
            return max(1.0, min(2.5, dpi / 96.0))
    except Exception:
        pass
    return 1.0


def _get_work_area() -> tuple[int, int, int, int]:
    """Return usable desktop rect (left, top, right, bottom) excluding the taskbar."""
    rect = wintypes.RECT()
    try:
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return 0, 0, 0, 0


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> str:
    t = max(0.0, min(1.0, t))
    r = int(c1[0] + (c2[0] - c1[0]) * t)
    g = int(c1[1] + (c2[1] - c1[1]) * t)
    b = int(c1[2] + (c2[2] - c1[2]) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def _cycle_color(palette: list[tuple[int, int, int]], phase: float) -> str:
    n = len(palette)
    pos = (phase % 1.0) * n
    idx = int(pos) % n
    nxt = (idx + 1) % n
    frac = pos - int(pos)
    return _lerp_color(palette[idx], palette[nxt], frac)


_GEMINI_PALETTE = [
    (66, 133, 244),   # Gemini Blue
    (155, 114, 203),  # Gemini Purple
    (217, 101, 112),  # Gemini Pink/Coral
    (78, 178, 255),   # Cyan glow
]

_ACTING_PALETTE = [
    (56, 189, 248),
    (129, 140, 248),
    (192, 132, 252),
]

_PAUSED_PALETTE = [
    (245, 158, 11),
    (217, 119, 6),
]

_OFFLINE_PALETTE = [
    (100, 116, 139),
    (71, 85, 105),
]

_TRANS_KEY = "#010203"
_BG_PILL = "#11131a"
_BG_CARD = "#141722"
_TEXT_FG = "#eef2ff"
_TEXT_MUTED = "#8b93a7"


def _round_rect(canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, r: int, **kwargs) -> int:
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class JarvisOverlay:
    """Thread-safe floating glowing Gemini pill bar + response card."""

    def __init__(
        self,
        *,
        on_submit_text: Callable[[str], None],
        on_toggle_pause: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self._on_submit_text = on_submit_text
        self._on_toggle_pause = on_toggle_pause
        self._on_quit = on_quit

        self._q: queue.Queue[tuple[str, object]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._started = threading.Event()

        self._state = "connecting"
        self._status_hint = "Connecting..."
        self._phase = 0.0
        self._drag_offset = (0, 0)

        # Tk widgets (only touched on UI thread)
        self._root: tk.Tk | None = None
        self._card_win: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._entry: tk.Entry | None = None
        self._placeholder_active = True
        self._pill_w = 500
        self._pill_h = 54
        self._glow_ids: list[int] = []
        self._dot_id: int | None = None
        self._card_text: tk.Text | None = None
        self._card_title_lbl: tk.Label | None = None
        self._card_visible = False
        self._pause_btn: tk.Label | None = None
        self._after_id: str | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_tk, name="jarvis-overlay", daemon=True)
        self._thread.start()
        self._started.wait(timeout=2.0)

    def stop(self) -> None:
        self._q.put(("stop", None))
        if self._thread:
            self._thread.join(timeout=2.0)

    def set_state(self, state: str, hint: str = "") -> None:
        """state in {'connecting','listening','speaking','acting','paused'}."""
        self._q.put(("state", (state, hint)))

    def show_text(self, text: str, title: str = "Jarvis") -> None:
        self._q.put(("show", (title, text)))

    def hide_card(self) -> None:
        self._q.put(("hide_card", None))

    # ---------------- UI Thread ----------------

    def _run_tk(self) -> None:
        try:
            root = tk.Tk()
        except Exception as exc:
            try:
                from pathlib import Path
                with (Path(__file__).resolve().parent / "jarvis.log").open("a", encoding="utf-8") as f:
                    f.write(f"[OVERLAY ERR] {type(exc).__name__}: {exc}\n")
            except Exception:
                pass
            self._started.set()
            return
        self._root = root
        scale = _get_dpi_scale()
        self._scale = scale
        root.title("Jarvis")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=_TRANS_KEY)
        try:
            root.wm_attributes("-transparentcolor", _TRANS_KEY)
        except Exception:
            pass
        try:
            root.attributes("-alpha", 0.96)
        except Exception:
            pass

        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        pw = int(460 * scale)
        ph = int(52 * scale)
        self._pill_w = pw
        self._pill_h = ph
        pad = int(18 * scale)
        wl, _wt, wr, wb = _get_work_area()
        if wb > 0 and wr > wl:
            px = wl + (wr - wl - pw) // 2
            py = wb - ph - pad
        else:
            px = (sw - pw) // 2
            py = sh - ph - int(72 * scale)
        root.geometry(f"{pw}x{ph}+{px}+{py}")

        canvas = tk.Canvas(
            root, width=pw, height=ph, bg=_TRANS_KEY, highlightthickness=0, bd=0
        )
        canvas.pack(fill="both", expand=True)
        self._canvas = canvas

        r_out = int(25 * scale)
        # Outer layered glow rings (animated every 50ms)
        self._glow_ids = [
            _round_rect(canvas, 2, 2, pw - 2, ph - 2, r_out, fill="", outline="#4285f4", width=max(3, int(3.5 * scale))),
            _round_rect(canvas, 5, 5, pw - 5, ph - 5, max(10, r_out - 3), fill="", outline="#9b72cb", width=max(2, int(2 * scale))),
            _round_rect(canvas, 8, 8, pw - 8, ph - 8, max(8, r_out - 6), fill=_BG_PILL, outline="#262b3d", width=1),
        ]

        # Glowing Gemini status dot on the left (draggable handle too)
        dot_cx = int(28 * scale)
        dot_cy = ph // 2
        dot_r = int(10 * scale)
        self._dot_id = canvas.create_oval(
            dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r,
            fill="#4285f4", outline=""
        )
        star = canvas.create_text(
            dot_cx, dot_cy, text="✦", fill="#ffffff",
            font=("Segoe UI Symbol", max(9, int(9 * scale)), "bold")
        )

        # Interactive text input bar inside the pill
        entry = tk.Entry(
            root,
            bg=_BG_PILL,
            fg=_TEXT_MUTED,
            insertbackground="#9b72cb",
            relief="flat",
            bd=0,
            font=("Segoe UI", 11),
        )
        entry.insert(0, "Ask Jarvis anything...")
        entry.bind("<FocusIn>", self._on_entry_focus_in)
        entry.bind("<FocusOut>", self._on_entry_focus_out)
        entry.bind("<Return>", self._on_entry_submit)
        entry.bind("<Escape>", lambda _e: self._clear_focus())
        canvas.create_window(
            int(48 * scale), ph // 2, window=entry, anchor="w",
            width=pw - int(126 * scale), height=int(30 * scale)
        )
        self._entry = entry

        # Compact Pause button
        pause_btn = tk.Label(
            root,
            text="⏸",
            bg=_BG_PILL,
            fg="#a5b4fc",
            font=("Segoe UI Symbol", 11),
            cursor="hand2",
        )
        pause_btn.bind("<Button-1>", lambda _e: self._on_toggle_pause())
        canvas.create_window(
            pw - int(52 * scale), ph // 2, window=pause_btn,
            anchor="center", width=int(26 * scale), height=int(28 * scale)
        )
        self._pause_btn = pause_btn

        # Compact Sleep/Close button
        close_btn = tk.Label(
            root,
            text="×",
            bg=_BG_PILL,
            fg=_TEXT_MUTED,
            font=("Segoe UI", 14),
            cursor="hand2",
        )
        close_btn.bind("<Button-1>", lambda _e: self._on_quit())
        canvas.create_window(
            pw - int(26 * scale), ph // 2 - 1, window=close_btn,
            anchor="center", width=int(26 * scale), height=int(28 * scale)
        )

        # Drag anywhere on the pill border or status icon to reposition
        for widget in (canvas,):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._do_drag)
        canvas.tag_bind(self._dot_id, "<ButtonPress-1>", self._start_drag)
        canvas.tag_bind(star, "<ButtonPress-1>", self._start_drag)

        # Build hidden response card above the pill
        self._build_card_window(root)

        self._started.set()
        self._tick()
        try:
            root.mainloop()
        finally:
            self._card_win = None
            self._card_text = None
            self._card_title_lbl = None
            self._entry = None
            self._canvas = None
            self._pause_btn = None
            self._root = None

    def _build_card_window(self, root: tk.Tk) -> None:
        card = tk.Toplevel(root)
        card.overrideredirect(True)
        card.attributes("-topmost", True)
        card.configure(bg="#2b3148")
        try:
            card.attributes("-alpha", 0.96)
        except Exception:
            pass
        inner = tk.Frame(card, bg=_BG_CARD, padx=14, pady=10)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        header = tk.Frame(inner, bg=_BG_CARD)
        header.pack(fill="x", pady=(0, 6))

        lbl = tk.Label(
            header,
            text="✦ Jarvis",
            bg=_BG_CARD,
            fg="#a5b4fc",
            font=("Segoe UI", 9, "bold"),
        )
        lbl.pack(side="left")
        self._card_title_lbl = lbl

        x_btn = tk.Label(
            header,
            text="×",
            bg=_BG_CARD,
            fg=_TEXT_MUTED,
            font=("Segoe UI", 12),
            cursor="hand2",
            padx=4,
        )
        x_btn.pack(side="right")
        x_btn.bind("<Button-1>", lambda _e: self._hide_card_now())

        cp_btn = tk.Label(
            header,
            text="Copy",
            bg="#1f2436",
            fg="#cbd5e1",
            font=("Segoe UI", 8),
            cursor="hand2",
            padx=6,
            pady=1,
        )
        cp_btn.pack(side="right", padx=(0, 6))
        cp_btn.bind("<Button-1>", lambda _e: self._copy_card_text())

        txt = tk.Text(
            inner,
            bg=_BG_CARD,
            fg=_TEXT_FG,
            font=("Segoe UI", 10),
            wrap="word",
            relief="flat",
            bd=0,
            height=6,
            width=54,
            insertbackground=_TEXT_FG,
        )
        txt.pack(fill="both", expand=True)
        txt.configure(state="disabled")
        self._card_text = txt

        card.withdraw()
        self._card_win = card

    def _position_card(self, height: int) -> None:
        if not self._root or not self._card_win:
            return
        px = self._root.winfo_x()
        py = self._root.winfo_y()
        cw = self._pill_w
        cx = px
        cy = max(16, py - height - 10)
        self._card_win.geometry(f"{cw}x{height}+{cx}+{cy}")

    def _show_card_now(self, title: str, text: str) -> None:
        if not self._card_win or not self._card_text or not self._card_title_lbl:
            return
        self._card_title_lbl.configure(text=f"✦ {title}")
        self._card_text.configure(state="normal")
        self._card_text.delete("1.0", "end")
        self._card_text.insert("1.0", text)
        self._card_text.configure(state="disabled")
        # Auto-fit card height cleanly using DPI scale
        sc = getattr(self, "_scale", 1.0)
        est_lines = max(2, sum(max(1, math.ceil(len(line) / 56)) for line in text.splitlines() or [""]))
        card_h = max(int(96 * sc), min(int(300 * sc), int((46 + est_lines * 20) * sc)))
        self._position_card(card_h)
        self._card_win.deiconify()
        self._card_win.lift()
        self._card_visible = True

    def _hide_card_now(self) -> None:
        if self._card_win:
            self._card_win.withdraw()
        self._card_visible = False

    def _copy_card_text(self) -> None:
        if not self._root or not self._card_text:
            return
        content = self._card_text.get("1.0", "end-1c")
        self._root.clipboard_clear()
        self._root.clipboard_append(content)

    def _start_drag(self, event: tk.Event) -> None:
        if not self._root:
            return
        self._drag_offset = (event.x_root - self._root.winfo_x(), event.y_root - self._root.winfo_y())

    def _do_drag(self, event: tk.Event) -> None:
        if not self._root:
            return
        nx = event.x_root - self._drag_offset[0]
        ny = event.y_root - self._drag_offset[1]
        self._root.geometry(f"+{nx}+{ny}")
        if self._card_visible and self._card_win:
            self._position_card(self._card_win.winfo_height())

    def _on_entry_focus_in(self, _event: tk.Event) -> None:
        if not self._entry:
            return
        if self._placeholder_active:
            self._entry.delete(0, "end")
            self._entry.configure(fg=_TEXT_FG)
            self._placeholder_active = False

    def _on_entry_focus_out(self, _event: tk.Event) -> None:
        if not self._entry:
            return
        if not self._entry.get().strip():
            self._placeholder_active = True
            self._entry.configure(fg=_TEXT_MUTED)
            self._entry.delete(0, "end")
            self._entry.insert(0, "Ask Jarvis anything...")

    def _clear_focus(self) -> None:
        if self._root:
            self._root.focus_set()

    def _on_entry_submit(self, _event: tk.Event) -> None:
        if not self._entry or self._placeholder_active:
            return
        text = self._entry.get().strip()
        if not text:
            return
        self._entry.delete(0, "end")
        self._clear_focus()
        self._show_card_now("You → Jarvis", text)
        self._on_submit_text(text)

    def _tick(self) -> None:
        if not self._root:
            return
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "stop":
                    if self._after_id is not None:
                        try:
                            self._root.after_cancel(self._after_id)
                        except Exception:
                            pass
                        self._after_id = None
                    try:
                        self._root.quit()
                        self._root.destroy()
                    except Exception:
                        pass
                    return
                if kind == "state":
                    st, hint = payload  # type: ignore[misc]
                    self._state = str(st)
                    self._status_hint = str(hint)
                    if self._pause_btn:
                        self._pause_btn.configure(
                            text="▶" if self._state == "paused" else "⏸",
                            fg="#fbbf24" if self._state == "paused" else "#a5b4fc",
                        )
                elif kind == "show":
                    title, text = payload  # type: ignore[misc]
                    self._show_card_now(str(title), str(text))
                elif kind == "hide_card":
                    self._hide_card_now()
        except queue.Empty:
            pass

        # Smooth animated Gemini gradient glow
        if self._state == "speaking":
            palette, speed = _GEMINI_PALETTE, 0.035
        elif self._state == "acting":
            palette, speed = _ACTING_PALETTE, 0.055
        elif self._state == "paused":
            palette, speed = _PAUSED_PALETTE, 0.012
        elif self._state == "connecting":
            palette, speed = _OFFLINE_PALETTE, 0.015
        else:  # listening
            palette, speed = _GEMINI_PALETTE, 0.012

        self._phase = (self._phase + speed) % 1.0
        outer_col = _cycle_color(palette, self._phase)
        inner_col = _cycle_color(palette, self._phase + 0.35)
        if self._canvas and len(self._glow_ids) >= 2:
            self._canvas.itemconfigure(self._glow_ids[0], outline=outer_col)
            self._canvas.itemconfigure(self._glow_ids[1], outline=inner_col)
            if self._dot_id is not None:
                self._canvas.itemconfigure(self._dot_id, fill=outer_col)

        self._after_id = self._root.after(50, self._tick)
