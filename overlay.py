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
    """Draw a true mathematically smooth rounded-pill / capsule polygon (real cos/sin arcs)."""
    w = x2 - x1
    h = y2 - y1
    rad = max(2.0, min(float(r), w / 2.0, h / 2.0))
    steps = 16
    pts: list[float] = []
    # Top-right arc (-90° to 0°)
    for i in range(steps + 1):
        a = -math.pi / 2.0 + (math.pi / 2.0) * (i / steps)
        pts.extend([x2 - rad + rad * math.cos(a), y1 + rad + rad * math.sin(a)])
    # Bottom-right arc (0° to 90°)
    for i in range(steps + 1):
        a = (math.pi / 2.0) * (i / steps)
        pts.extend([x2 - rad + rad * math.cos(a), y2 - rad + rad * math.sin(a)])
    # Bottom-left arc (90° to 180°)
    for i in range(steps + 1):
        a = math.pi / 2.0 + (math.pi / 2.0) * (i / steps)
        pts.extend([x1 + rad + rad * math.cos(a), y2 - rad + rad * math.sin(a)])
    # Top-left arc (180° to 270°)
    for i in range(steps + 1):
        a = math.pi + (math.pi / 2.0) * (i / steps)
        pts.extend([x1 + rad + rad * math.cos(a), y1 + rad + rad * math.sin(a)])
    return canvas.create_polygon(pts, smooth=False, **kwargs)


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
        self._ripple_win: tk.Toplevel | None = None
        self._ripple_after_id: str | None = None
        self._highlight_win: tk.Toplevel | None = None
        self._highlight_canvas: tk.Canvas | None = None
        self._highlight_after_id: str | None = None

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

    def show_click_ripple(self, x: int, y: int) -> None:
        """Flash a brief click-through cyan/violet target ring at physical screen (x, y)."""
        self._q.put(("ripple", (int(x), int(y))))

    def show_highlight(self, x: int, y: int, w: int, h: int, label: str = "", duration_sec: float = 6.0) -> None:
        """Skydive Guide Mode: draw a click-through glowing box + label around a UI control."""
        self._q.put(("highlight", (int(x), int(y), int(w), int(h), str(label), float(duration_sec))))

    def clear_highlight(self) -> None:
        self._q.put(("clear_highlight", None))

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
        # Compact Skydive-sized top oval capsule (true semicircular endcaps)
        pw = int(265 * scale)
        ph = int(34 * scale)
        self._pill_w = pw
        self._pill_h = ph
        pad = int(8 * scale)
        wl, wt, wr, wb = _get_work_area()
        if wb > 0 and wr > wl:
            px = wl + (wr - wl - pw) // 2
            py = wt + pad  # Top-center (compact Skydive pill)
        else:
            px = (sw - pw) // 2
            py = pad
        root.geometry(f"{pw}x{ph}+{px}+{py}")

        canvas = tk.Canvas(
            root, width=pw, height=ph, bg=_TRANS_KEY, highlightthickness=0, bd=0
        )
        canvas.pack(fill="both", expand=True)
        self._canvas = canvas

        r_out = ph // 2  # True smooth oval/capsule pill (Skydive-style)
        # Outer layered glow rings (animated every 50ms)
        self._glow_ids = [
            _round_rect(canvas, 2, 2, pw - 2, ph - 2, r_out - 2, fill="", outline="#4285f4", width=max(2, int(2.2 * scale))),
            _round_rect(canvas, 4, 4, pw - 4, ph - 4, r_out - 4, fill="", outline="#9b72cb", width=max(1, int(1.5 * scale))),
            _round_rect(canvas, 5, 5, pw - 5, ph - 5, r_out - 5, fill=_BG_PILL, outline="#262b3d", width=1),
        ]

        # Glowing Gemini status dot on the left (draggable handle too)
        dot_cx = int(19 * scale)
        dot_cy = ph // 2
        dot_r = int(8 * scale)
        self._dot_id = canvas.create_oval(
            dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r,
            fill="#4285f4", outline=""
        )
        star = canvas.create_text(
            dot_cx, dot_cy, text="✦", fill="#ffffff",
            font=("Segoe UI Symbol", max(7, int(7 * scale)), "bold")
        )

        # Compact interactive text input bar inside the pill
        entry = tk.Entry(
            root,
            bg=_BG_PILL,
            fg=_TEXT_MUTED,
            insertbackground="#9b72cb",
            relief="flat",
            bd=0,
            font=("Segoe UI", 9),
        )
        entry.insert(0, "Ask Jarvis...")
        entry.bind("<FocusIn>", self._on_entry_focus_in)
        entry.bind("<FocusOut>", self._on_entry_focus_out)
        entry.bind("<Return>", self._on_entry_submit)
        entry.bind("<Escape>", lambda _e: self._clear_focus())
        canvas.create_window(
            int(34 * scale), ph // 2, window=entry, anchor="w",
            width=pw - int(88 * scale), height=int(18 * scale)
        )
        self._entry = entry

        # Compact Pause button
        pause_btn = tk.Label(
            root,
            text="⏸",
            bg=_BG_PILL,
            fg="#a5b4fc",
            font=("Segoe UI Symbol", 9),
            cursor="hand2",
        )
        pause_btn.bind("<Button-1>", lambda _e: self._on_toggle_pause())
        canvas.create_window(
            pw - int(40 * scale), ph // 2, window=pause_btn,
            anchor="center", width=int(18 * scale), height=int(18 * scale)
        )
        self._pause_btn = pause_btn

        # Compact Sleep/Close button
        close_btn = tk.Label(
            root,
            text="×",
            bg=_BG_PILL,
            fg=_TEXT_MUTED,
            font=("Segoe UI", 11),
            cursor="hand2",
        )
        close_btn.bind("<Button-1>", lambda _e: self._on_quit())
        canvas.create_window(
            pw - int(20 * scale), ph // 2 - 1, window=close_btn,
            anchor="center", width=int(18 * scale), height=int(18 * scale)
        )

        # Drag anywhere on the pill border or status icon to reposition
        for widget in (canvas,):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._do_drag)
        canvas.tag_bind(self._dot_id, "<ButtonPress-1>", self._start_drag)
        canvas.tag_bind(star, "<ButtonPress-1>", self._start_drag)

        # Build hidden response card above the pill
        self._build_card_window(root)
        # Build hidden click-through target ripple window (Skydive Action Mode visual feedback)
        self._build_ripple_window(root)
        # Build hidden click-through highlight annotation window (Skydive Guide Mode)
        self._build_highlight_window(root)

        self._started.set()
        self._tick()
        try:
            root.mainloop()
        finally:
            self._highlight_win = None
            self._highlight_canvas = None
            self._ripple_win = None
            self._card_win = None
            self._card_text = None
            self._card_title_lbl = None
            self._entry = None
            self._canvas = None
            self._pause_btn = None
            self._root = None

    def _build_ripple_window(self, root: tk.Tk) -> None:
        sc = getattr(self, "_scale", 1.0)
        sz = int(60 * sc)
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=_TRANS_KEY)
        try:
            win.wm_attributes("-transparentcolor", _TRANS_KEY)
        except Exception:
            pass
        cv = tk.Canvas(win, width=sz, height=sz, bg=_TRANS_KEY, highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)
        pad = int(6 * sc)
        cv.create_oval(pad, pad, sz - pad, sz - pad, outline="#38bdf8", width=max(3, int(3 * sc)))
        pad2 = int(18 * sc)
        cv.create_oval(pad2, pad2, sz - pad2, sz - pad2, outline="#c084fc", width=max(2, int(2 * sc)))
        win.update_idletasks()
        # Make window click-through (WS_EX_LAYERED | WS_EX_TRANSPARENT) so it never steals clicks
        try:
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
            ex = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20)
        except Exception:
            pass
        win.withdraw()
        self._ripple_win = win
        self._ripple_size = sz

    def _flash_ripple_now(self, x: int, y: int) -> None:
        if not self._root or not self._ripple_win:
            return
        sz = getattr(self, "_ripple_size", 60)
        self._ripple_win.geometry(f"{sz}x{sz}+{x - sz // 2}+{y - sz // 2}")
        self._ripple_win.deiconify()
        self._ripple_win.lift()
        if self._ripple_after_id is not None:
            try:
                self._root.after_cancel(self._ripple_after_id)
            except Exception:
                pass
        self._ripple_after_id = self._root.after(360, self._hide_ripple_now)

    def _hide_ripple_now(self) -> None:
        self._ripple_after_id = None
        if self._ripple_win:
            self._ripple_win.withdraw()

    def _build_highlight_window(self, root: tk.Tk) -> None:
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=_TRANS_KEY)
        try:
            win.wm_attributes("-transparentcolor", _TRANS_KEY)
        except Exception:
            pass
        cv = tk.Canvas(win, bg=_TRANS_KEY, highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)
        win.update_idletasks()
        # Click-through so the user can click straight through the highlight box
        try:
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
            ex = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20)
        except Exception:
            pass
        win.withdraw()
        self._highlight_win = win
        self._highlight_canvas = cv

    def _show_highlight_now(self, x: int, y: int, w: int, h: int, label: str, duration_sec: float) -> None:
        if not self._root or not self._highlight_win or not self._highlight_canvas:
            return
        sc = getattr(self, "_scale", 1.0)
        pad = int(10 * sc)
        label_h = int(34 * sc) if label else 0
        ww = max(int(80 * sc), w + pad * 2)
        wh = max(int(50 * sc), h + pad * 2 + label_h)
        wx = max(0, x - pad)
        wy = max(0, y - pad - label_h)
        cv = self._highlight_canvas
        cv.configure(width=ww, height=wh)
        cv.delete("all")
        # Glowing Gemini-style rounded highlight frame around the target area
        _round_rect(cv, 3, label_h + 3, ww - 3, wh - 3, int(12 * sc), fill="", outline="#38bdf8", width=max(3, int(3.5 * sc)))
        _round_rect(cv, 6, label_h + 6, ww - 6, wh - 6, int(10 * sc), fill="", outline="#c084fc", width=max(2, int(2 * sc)))
        if label:
            pill_w = min(ww, max(int(120 * sc), int(len(label) * 9 * sc + 28 * sc)))
            _round_rect(cv, 3, 2, pill_w, label_h - 2, int(10 * sc), fill="#11131a", outline="#38bdf8", width=max(2, int(2 * sc)))
            cv.create_text(
                int(14 * sc), label_h // 2, text=f"✦ {label}",
                anchor="w", fill="#eef2ff", font=("Segoe UI", 10, "bold")
            )
        self._highlight_win.geometry(f"{ww}x{wh}+{wx}+{wy}")
        self._highlight_win.deiconify()
        self._highlight_win.lift()
        if self._highlight_after_id is not None:
            try:
                self._root.after_cancel(self._highlight_after_id)
            except Exception:
                pass
        ms = max(1500, min(30000, int(duration_sec * 1000)))
        self._highlight_after_id = self._root.after(ms, self._clear_highlight_now)

    def _clear_highlight_now(self) -> None:
        self._highlight_after_id = None
        if self._highlight_win:
            self._highlight_win.withdraw()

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
        sh = self._root.winfo_screenheight()
        sc = getattr(self, "_scale", 1.0)
        cw = max(self._pill_w, int(400 * sc))
        cx = max(12, px + (self._pill_w - cw) // 2)
        gap = int(8 * sc)
        # Drop below the pill when near the top of the screen; otherwise open above it
        if py < sh // 2:
            cy = py + self._pill_h + gap
        else:
            cy = max(16, py - height - gap)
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
            self._entry.insert(0, "Ask Jarvis...")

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
                elif kind == "ripple":
                    rx, ry = payload  # type: ignore[misc]
                    self._flash_ripple_now(int(rx), int(ry))
                elif kind == "highlight":
                    hx, hy, hw, hh, hlbl, hdur = payload  # type: ignore[misc]
                    self._show_highlight_now(int(hx), int(hy), int(hw), int(hh), str(hlbl), float(hdur))
                elif kind == "clear_highlight":
                    self._clear_highlight_now()
        except queue.Empty:
            pass

        # Smooth animated Gemini gradient glow + live Skydive step readout inside the pill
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

        # Show live action text directly inside the oval pill whenever user isn't typing!
        if self._entry and self._placeholder_active:
            if self._state == "listening" or not self._status_hint:
                display_txt = "Ask Jarvis..."
                display_fg = _TEXT_MUTED
            elif self._state == "acting":
                display_txt = self._status_hint[:30]
                display_fg = "#7dd3fc"
            elif self._state == "speaking":
                display_txt = "Speaking..."
                display_fg = "#c4b5fd"
            elif self._state == "paused":
                display_txt = "Paused (Esc x2)"
                display_fg = "#fbbf24"
            else:
                display_txt = self._status_hint[:30]
                display_fg = _TEXT_MUTED
            if self._entry.get() != display_txt:
                self._entry.delete(0, "end")
                self._entry.insert(0, display_txt)
                self._entry.configure(fg=display_fg)

        self._phase = (self._phase + speed) % 1.0
        outer_col = _cycle_color(palette, self._phase)
        inner_col = _cycle_color(palette, self._phase + 0.35)
        if self._canvas and len(self._glow_ids) >= 2:
            self._canvas.itemconfigure(self._glow_ids[0], outline=outer_col)
            self._canvas.itemconfigure(self._glow_ids[1], outline=inner_col)
            if self._dot_id is not None:
                self._canvas.itemconfigure(self._dot_id, fill=outer_col)

        self._after_id = self._root.after(50, self._tick)
