"""Windows computer-use tools & Gemini Live FunctionDeclarations (zero extra bloat)."""

from __future__ import annotations

import asyncio
import ctypes
import os
import shutil
import subprocess
import time
import urllib.parse
from ctypes import wintypes
from typing import Any, Awaitable, Callable

import pyautogui
from google.genai import types

from config import Config
from memory import LessonMemory, UserMemory
from outreach import draft_cold_emails, find_recruiter_emails, send_outreach_batch
from safety import (
    SafetyController,
    check_dangerous_hotkey,
    check_dangerous_shell,
    get_cursor_pos,
)
from screen import ScreenCapture
from uia_worker import PersistentUIAWorker

_UIA_WORKER = PersistentUIAWorker()

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.0

# Win32 constants for clipboard & window helpers
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_SW_MAXIMIZE = 3
_SW_SHOW = 5
_SW_MINIMIZE = 6
_SW_RESTORE = 9
_WM_CLOSE = 0x0010
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_VK_MENU = 0x12
_KEYEVENTF_KEYUP = 0x0002
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_MEDIA_KEYS: dict[str, int] = {
    "play_pause": 0xB3,   # VK_MEDIA_PLAY_PAUSE
    "next": 0xB0,         # VK_MEDIA_NEXT_TRACK
    "prev": 0xB1,         # VK_MEDIA_PREV_TRACK
    "mute": 0xAD,         # VK_VOLUME_MUTE
    "vol_down": 0xAE,     # VK_VOLUME_DOWN
    "vol_up": 0xAF,       # VK_VOLUME_UP
}

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = wintypes.LPVOID
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.BringWindowToTop.argtypes = [wintypes.HWND]
_user32.BringWindowToTop.restype = wintypes.BOOL
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetForegroundWindow.restype = wintypes.BOOL
_user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_user32.AttachThreadInput.restype = wintypes.BOOL
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD

_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _read_clipboard_text() -> str:
    for _ in range(5):
        if _user32.OpenClipboard(None):
            try:
                if not _user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
                    return ""
                handle = _user32.GetClipboardData(_CF_UNICODETEXT)
                if not handle:
                    return ""
                ptr = _kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    _kernel32.GlobalUnlock(handle)
            finally:
                _user32.CloseClipboard()
        time.sleep(0.03)
    return ""


def _write_clipboard_text(text: str) -> bool:
    data = (text + "\0").encode("utf-16-le")
    for _ in range(5):
        if _user32.OpenClipboard(None):
            try:
                _user32.EmptyClipboard()
                hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
                if not hmem:
                    return False
                ptr = _kernel32.GlobalLock(hmem)
                if not ptr:
                    return False
                try:
                    ctypes.memmove(ptr, data, len(data))
                finally:
                    _kernel32.GlobalUnlock(hmem)
                if not _user32.SetClipboardData(_CF_UNICODETEXT, hmem):
                    return False
                return True
            finally:
                _user32.CloseClipboard()
        time.sleep(0.03)
    return False


def _get_window_title(hwnd: int) -> str:
    length = _user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def _get_active_window_title() -> str:
    hwnd = _user32.GetForegroundWindow()
    return _get_window_title(hwnd) if hwnd else ""


def _get_window_exe(hwnd: int) -> str:
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def _list_visible_windows() -> list[tuple[int, str]]:
    windows: list[tuple[int, str]] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if _user32.IsWindowVisible(hwnd):
            title = _get_window_title(hwnd)
            if title and title not in {"Program Manager", "Settings", "Windows Input Experience"}:
                windows.append((hwnd, title))
        return True

    _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    return windows


def _find_window_match(query: str) -> tuple[int, str, str] | None:
    """Match a visible window by title OR process exe name (never falls back to wrong window)."""
    q = query.strip().lower()
    if not q:
        return None
    # Strip optional ".exe" if caller passed it
    q_stem = q[:-4] if q.endswith(".exe") else q
    matches: list[tuple[int, int, str, str]] = []
    for hwnd, title in _list_visible_windows():
        tl = title.lower()
        exe = _get_window_exe(hwnd)
        exe_stem = exe[:-4] if exe.endswith(".exe") else exe
        score = 0
        if tl == q_stem:
            score = 100
        elif exe_stem == q_stem:
            score = 90
        elif q_stem in tl:
            score = 70
        elif q_stem in exe_stem:
            score = 60
        if score > 0:
            # Prefer real main app windows over tiny helper windows
            if not _user32.IsIconic(hwnd):
                score += 5
            matches.append((score, hwnd, title, exe))
    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    _score, hwnd, title, exe = matches[0]
    return hwnd, title, exe


def _force_foreground(hwnd: int) -> bool:
    """Reliably bring a window to foreground on Windows (even when minimized)."""
    def _try_focus() -> bool:
        fg_hwnd = _user32.GetForegroundWindow()
        if fg_hwnd == hwnd:
            return True
        cur_tid = _kernel32.GetCurrentThreadId()
        fg_tid = _user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(_user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            _user32.ShowWindow(hwnd, _SW_SHOW)
            _user32.BringWindowToTop(hwnd)
            _user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                _user32.AttachThreadInput(fg_tid, cur_tid, False)
        return _user32.GetForegroundWindow() == hwnd

    try:
        if _try_focus():
            return True
        # Classic Windows foreground-lock fallback: harmless quick Alt tap
        _user32.keybd_event(_VK_MENU, 0, 0, 0)
        _user32.keybd_event(_VK_MENU, 0, _KEYEVENTF_KEYUP, 0)
        return _try_focus()
    except Exception:
        return _user32.GetForegroundWindow() == hwnd


def _focus_window_by_query(query: str) -> str | None:
    hit = _find_window_match(query)
    if not hit:
        return None
    hwnd, title, _exe = hit
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, _SW_RESTORE)
    _force_foreground(hwnd)
    time.sleep(0.06)
    return title


def _control_window_by_query(query: str, action: str) -> dict[str, Any]:
    q_norm = query.strip().lower()
    if q_norm in {"this", "current", "active", "this window", "current window", "foreground"}:
        fg = _user32.GetForegroundWindow()
        if not fg:
            return {"status": "not_found", "query": query, "action": action}
        hit = (fg, _get_window_title(fg), _get_window_exe(fg))
    else:
        hit = _find_window_match(query)
    if not hit:
        available = [f"{t} ({_get_window_exe(h)})" for h, t in _list_visible_windows()][:15]
        return {
            "status": "not_found",
            "query": query,
            "action": action,
            "available_windows": available,
            "message": f"No open window matched '{query}'. Do NOT touch another window!",
        }
    hwnd, title, exe = hit
    act = action.strip().lower()
    focused_ok = True
    if act == "minimize":
        _user32.ShowWindow(hwnd, _SW_MINIMIZE)
    elif act == "maximize":
        _user32.ShowWindow(hwnd, _SW_MAXIMIZE)
        focused_ok = _force_foreground(hwnd)
    elif act == "restore":
        _user32.ShowWindow(hwnd, _SW_RESTORE)
        focused_ok = _force_foreground(hwnd)
    elif act == "focus":
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, _SW_RESTORE)
        focused_ok = _force_foreground(hwnd)
    elif act == "close":
        _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
    else:
        return {"status": "error", "error": f"Unknown window action: {action}"}
    time.sleep(0.05)
    return {
        "status": "ok" if (act in {"minimize", "close"} or focused_ok) else "focus_blocked",
        "action": act,
        "window": title,
        "exe": exe,
        "focused_ok": focused_ok,
        "active_window": _get_active_window_title(),
    }


def _ensure_expected_window(expected: str) -> tuple[bool, str]:
    """Ensure expected_window is focused before typing/sending keys."""
    exp = expected.strip().lower()
    active = _get_active_window_title()
    if not exp:
        return True, active
    fg_hwnd = _user32.GetForegroundWindow()
    fg_exe = _get_window_exe(fg_hwnd) if fg_hwnd else ""
    if exp in active.lower() or exp in fg_exe:
        return True, active
    focused = _focus_window_by_query(exp)
    if focused:
        return True, _get_active_window_title()
    return False, active


def _find_browser_exe(browser: str) -> str | None:
    b = browser.strip().lower()
    if not b:
        return None
    candidates: dict[str, list[str]] = {
        "brave": [
            shutil.which("brave") or "",
            os.path.expandvars(r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe"),
            os.path.expandvars(r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        ],
        "chrome": [
            shutil.which("chrome") or "",
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        ],
        "edge": [
            shutil.which("msedge") or "",
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        ],
        "msedge": [
            shutil.which("msedge") or "",
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        ],
        "firefox": [
            shutil.which("firefox") or "",
            os.path.expandvars(r"%ProgramFiles%\Mozilla Firefox\firefox.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe"),
        ],
    }
    for path in candidates.get(b, []):
        if path and os.path.exists(path):
            return path
    return None


def _find_start_menu_shortcut(app_name: str) -> str | None:
    needle = app_name.strip().lower()
    if not needle:
        return None
    roots = [
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
    ]
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                if fn.lower().endswith(".lnk") and needle in fn.lower():
                    return os.path.join(dirpath, fn)
    return None


_APP_ALIASES: dict[str, str] = {
    "whatsapp": "whatsapp:",
    "whats app": "whatsapp:",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "settings": "ms-settings:",
    "files": "explorer.exe",
    "file explorer": "explorer.exe",
}

_SITE_ALIASES: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "youtube.com": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "youtube music.com": "https://music.youtube.com",
    "youtubemusic": "https://music.youtube.com",
    "youtubemusic.com": "https://music.youtube.com",
    "yt music": "https://music.youtube.com",
    "music.youtube.com": "https://music.youtube.com",
    "jiohotstar": "https://www.hotstar.com",
    "jio hotstar": "https://www.hotstar.com",
    "jiohotstar.com": "https://www.hotstar.com",
    "hotstar": "https://www.hotstar.com",
    "hotstar.com": "https://www.hotstar.com",
    "naukri": "https://www.naukri.com",
    "naukri.com": "https://www.naukri.com",
    "gmail": "https://mail.google.com",
    "gmail.com": "https://mail.google.com",
    "google": "https://www.google.com",
    "google.com": "https://www.google.com",
    "github": "https://github.com",
    "github.com": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "linkedin.com": "https://www.linkedin.com",
    "chatgpt.com": "https://chatgpt.com",
}

def _pick_browser_for_url(
    url: str,
    requested_browser: str = "",
    default_browser: str = "chrome",
    brave_sites: tuple[str, ...] = (),
) -> str:
    req = requested_browser.strip().lower()
    if req:
        return req
    if brave_sites:
        host = (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")
        if any(host == d or host.endswith("." + d) for d in brave_sites):
            return "brave"
    return default_browser.strip().lower() or "chrome"


def _resolve_browser_exe(chosen: str) -> str | None:
    if chosen == "system":
        return None
    for candidate in (chosen, "chrome", "brave", "edge", "firefox"):
        exe = _find_browser_exe(candidate)
        if exe:
            return exe
    return None


def _normalize_url(target: str) -> str | None:
    """Return a full https:// URL if target is a URL, site alias, or bare domain."""
    t = target.strip()
    tl = t.lower().rstrip("/")
    if tl.startswith(("http://", "https://")):
        return t
    if tl in _SITE_ALIASES:
        return _SITE_ALIASES[tl]
    # Bare domain like "example.com", "reddit.com/r/python", "docs.python.org"
    if (
        " " not in t
        and "." in t
        and not os.path.exists(t)
        and not tl.endswith((".exe", ".lnk", ".bat", ".cmd", ".ps1", ".py", ".txt", ".pdf", ".docx", ".xlsx", ".png", ".jpg"))
    ):
        domain_part = t.split("/", 1)[0]
        if "." in domain_part and all(ch.isalnum() or ch in ".-:" for ch in domain_part):
            return "https://" + t
    return None


def _launch_start_app(app_name: str) -> dict[str, Any] | None:
    """Launch any installed Windows / Microsoft Store / UWP app via persistent UIA worker."""
    return _UIA_WORKER.launch_start_app(app_name)


def _open_target(
    target: str,
    browser: str = "",
    default_browser: str = "chrome",
    chrome_profile: str = "",
    brave_sites: tuple[str, ...] = (),
) -> dict[str, Any]:
    t = target.strip()
    tl = t.lower()
    explicit_url = tl.startswith(("http://", "https://")) or (
        " " not in t and "." in t and not os.path.exists(t)
        and not tl.endswith((".exe", ".lnk", ".bat", ".cmd", ".ps1", ".py", ".txt", ".pdf", ".docx", ".xlsx", ".png", ".jpg"))
    )
    is_protocol = (not explicit_url) and ":" in tl and not (len(t) >= 2 and t[1] == ":") and " " not in t.split(":", 1)[0]
    is_path = os.path.exists(t)

    # 1. Explicit URL or bare domain (e.g. "chatgpt.com", "https://...") -> browser router
    if explicit_url:
        url = _normalize_url(t) or ("https://" + t)
        chosen = _pick_browser_for_url(
            url,
            requested_browser=browser,
            default_browser=default_browser,
            brave_sites=brave_sites,
        )
        exe = _resolve_browser_exe(chosen)
        if exe:
            cmd = [exe]
            if os.path.basename(exe).lower() == "chrome.exe" and chrome_profile:
                cmd.append(f"--profile-directory={chrome_profile}")
            cmd.append(url)
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {
                "status": "ok",
                "opened": url,
                "browser": os.path.basename(exe).lower(),
                "profile": chrome_profile if os.path.basename(exe).lower() == "chrome.exe" and chrome_profile else "",
                "method": "browser_exe",
            }
        os.startfile(url)  # type: ignore[attr-defined]
        return {"status": "ok", "opened": url, "browser": "system_default", "method": "startfile"}

    # 2. Installed/running desktop app ALWAYS wins over web aliases (e.g. "ChatGPT" -> chatgpt.exe, NOT Chrome!)
    if not is_protocol and not is_path:
        res = _control_window_by_query(t, "focus")
        if res.get("status") in {"ok", "focus_blocked"}:
            return {**res, "opened": t, "method": "restored_existing_window"}

    # 3. Direct browser executable lookup
    if not is_path:
        b_exe = _find_browser_exe(tl)
        if b_exe:
            cmd = [b_exe]
            if os.path.basename(b_exe).lower() == "chrome.exe" and chrome_profile:
                cmd.append(f"--profile-directory={chrome_profile}")
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"status": "ok", "opened": t, "method": "browser_exe"}

    # 4. Known app protocol/alias
    alias = _APP_ALIASES.get(tl)
    if alias:
        try:
            os.startfile(alias)  # type: ignore[attr-defined]
            return {"status": "ok", "opened": t, "target": alias, "method": "alias"}
        except OSError:
            pass

    # 5. Start Menu shortcut lookup (finds Antigravity, VS Code, Spotify, etc.)
    if not is_protocol and not is_path:
        lnk = _find_start_menu_shortcut(t)
        if lnk:
            try:
                os.startfile(lnk)  # type: ignore[attr-defined]
                return {"status": "ok", "opened": t, "shortcut": lnk, "method": "start_menu_lnk"}
            except OSError:
                pass

    # 6. Any Windows / Microsoft Store / UWP app via Get-StartApps (finds ChatGPT, WhatsApp, Camera, etc.)
    if not is_protocol and not is_path:
        uwp = _launch_start_app(t)
        if uwp:
            return uwp

    # 7. Site alias fallback ONLY when no desktop app matched (e.g. "youtube music", "gmail")
    site_url = _SITE_ALIASES.get(tl)
    if site_url:
        chosen = _pick_browser_for_url(
            site_url,
            requested_browser=browser,
            default_browser=default_browser,
            brave_sites=brave_sites,
        )
        exe = _resolve_browser_exe(chosen)
        if exe:
            cmd = [exe]
            if os.path.basename(exe).lower() == "chrome.exe" and chrome_profile:
                cmd.append(f"--profile-directory={chrome_profile}")
            cmd.append(site_url)
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"status": "ok", "opened": site_url, "browser": os.path.basename(exe).lower(), "method": "site_alias"}

    # 8. Direct os.startfile (protocols, files, folders, PATH apps)
    try:
        os.startfile(t)  # type: ignore[attr-defined]
        return {"status": "ok", "opened": t, "method": "startfile"}
    except OSError as exc:
        return {
            "status": "error",
            "opened": t,
            "error": f"Could not find or launch '{t}': {exc}",
        }


def _find_ui_element_rect(
    name: str,
    window_query: str = "",
    control_type: str = "any",
) -> dict[str, Any]:
    """Find the best visible, clickable UI element via the persistent silent UIA worker."""
    return _UIA_WORKER.find_element(name=name, window_query=window_query, control_type=control_type)


def _normalize_key(key: str) -> str:
    k = key.strip().lower()
    aliases = {
        "control": "ctrl",
        "windows": "win",
        "super": "win",
        "meta": "win",
        "cmd": "win",
        "return": "enter",
        "esc": "escape",
        "del": "delete",
        "pgup": "pageup",
        "pgdn": "pagedown",
        "arrowup": "up",
        "arrowdown": "down",
        "arrowleft": "left",
        "arrowright": "right",
        "spacebar": "space",
    }
    return aliases.get(k, k)


def build_tool_declarations(allow_shell: bool = True) -> list[types.FunctionDeclaration]:
    """Return Gemini Live FunctionDeclarations with Skydive-style coordinate & action controls."""
    decls = [
        types.FunctionDeclaration(
            name="click_ui_element",
            description=(
                "Click ANY button, link, tab, or chat item by its EXACT accessibility name using Windows UI Automation "
                "(100% pixel-perfect, never misses tiny icons!). Examples: "
                "click_ui_element(name='Video call', window_query='WhatsApp', control_type='Button'), "
                "click_ui_element(name='Voice call', window_query='WhatsApp', control_type='Button')."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Visible button/label name (e.g. 'Video call', 'Voice call', 'Apply')"},
                    "window_query": {"type": "string", "description": "Optional app title substring (e.g. 'WhatsApp', 'Chrome')"},
                    "control_type": {
                        "type": "string",
                        "enum": ["any", "Button", "ListItem", "MenuItem", "Hyperlink", "Edit", "TabItem", "Text"],
                    },
                },
                "required": ["name"],
            },
        ),
        types.FunctionDeclaration(
            name="whatsapp_call",
            description=(
                "ALWAYS use this to start a video call (vc) or voice call in WhatsApp Desktop! "
                "Uses exact Windows UI Automation to click the real 'Video call' or 'Voice call' button "
                "(never misses by guessing pixel coordinates)."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "call_type": {"type": "string", "enum": ["video", "voice"]},
                    "contact": {
                        "type": "string",
                        "description": "Optional contact/chat name to click first; leave blank to call the currently open chat.",
                    },
                },
                "required": ["call_type"],
            },
        ),
        types.FunctionDeclaration(
            name="click_screen",
            description=(
                "Move cursor and click on the current monitor using normalized coordinates "
                "(x: 0=left..1000=right, y: 0=top..1000=bottom). Prefer double-clicking desktop icons."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "Horizontal coordinate 0..1000"},
                    "y": {"type": "number", "description": "Vertical coordinate 0..1000"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "clicks": {"type": "integer", "description": "1 for single click, 2 for double click"},
                },
                "required": ["x", "y"],
            },
        ),
        types.FunctionDeclaration(
            name="move_mouse",
            description="Move/hover cursor at normalized coordinates (0..1000) without clicking.",
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "Horizontal coordinate 0..1000"},
                    "y": {"type": "number", "description": "Vertical coordinate 0..1000"},
                },
                "required": ["x", "y"],
            },
        ),
        types.FunctionDeclaration(
            name="drag_mouse",
            description="Drag mouse from (start_x, start_y) to (end_x, end_y) in normalized 0..1000 coords.",
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "start_x": {"type": "number"},
                    "start_y": {"type": "number"},
                    "end_x": {"type": "number"},
                    "end_y": {"type": "number"},
                    "button": {"type": "string", "enum": ["left", "right"]},
                },
                "required": ["start_x", "start_y", "end_x", "end_y"],
            },
        ),
        types.FunctionDeclaration(
            name="scroll_screen",
            description="Scroll at normalized coordinates (x, y). Default amount=5 wheel clicks.",
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                    "amount": {"type": "integer", "description": "Number of scroll steps (1..20)"},
                    "x": {"type": "number", "description": "Optional X (0..1000) to hover before scrolling"},
                    "y": {"type": "number", "description": "Optional Y (0..1000) to hover before scrolling"},
                },
                "required": ["direction"],
            },
        ),
        types.FunctionDeclaration(
            name="type_text",
            description=(
                "Type text into the target app field (supports Unicode and multiline). "
                "ALWAYS pass expected_window (e.g. 'WhatsApp', 'Notepad', 'Brave') when typing into a specific app "
                "so text NEVER lands in the wrong window like Antigravity or a code editor."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Exact text to type"},
                    "press_enter": {"type": "boolean", "description": "Press Enter after typing"},
                    "expected_window": {
                        "type": "string",
                        "description": "Substring of the target window title; refuses to type if not focused.",
                    },
                },
                "required": ["text"],
            },
        ),
        types.FunctionDeclaration(
            name="press_keys",
            description=(
                "Press a single key or hotkey combination, e.g. ['ctrl','l'], ['alt','tab'], "
                "['win','r'], ['enter'], ['escape'], ['ctrl','shift','t']."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "keys": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Modifier shortcuts like ['ctrl','f'] press simultaneously; "
                            "non-modifier lists like ['down','down','enter'] press sequentially one by one."
                        ),
                    },
                    "expected_window": {
                        "type": "string",
                        "description": "Optional window title substring that must be focused first.",
                    },
                    "confirmed": {
                        "type": "boolean",
                        "description": "Set true ONLY after user verbally confirmed a high-impact hotkey.",
                    },
                },
                "required": ["keys"],
            },
        ),
        types.FunctionDeclaration(
            name="web_search",
            description=(
                "ALWAYS use this for Google, YouTube, YouTube Music, JioHotstar, or Naukri searches instead of type_text! "
                "Automatically routes URLs using the user's configured DEFAULT_BROWSER and optional BRAVE_SITES."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query text"},
                    "site": {"type": "string", "enum": ["google", "youtube", "youtube_music", "jiohotstar", "naukri"]},
                    "experience_years": {
                        "type": "integer",
                        "description": "Optional for site='naukri' (e.g. 0 for fresher)",
                    },
                    "browser": {
                        "type": "string",
                        "description": "Leave blank to auto-route using the user's configured browser rules.",
                    },
                },
                "required": ["query"],
            },
        ),
        types.FunctionDeclaration(
            name="media_control",
            description=(
                "Control media playback instantly (YouTube, YouTube Music, Spotify, VLC, streaming tabs): "
                "play_pause, next, prev, mute, vol_up, vol_down, or fullscreen."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["play_pause", "next", "prev", "mute", "vol_up", "vol_down", "fullscreen"],
                    },
                },
                "required": ["action"],
            },
        ),
        types.FunctionDeclaration(
            name="highlight_area",
            description=(
                "Skydive GUIDE MODE: draw a glowing click-through highlight box and label directly on the user's screen "
                "to show WHERE to click without taking over their mouse! "
                "Provide either name (+ optional window_query) for exact UI Automation bounds, OR normalized x,y,width,height (0..1000)."
            ),
            behavior="NON_BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "Short guidance label, e.g. 'Click Apply here'"},
                    "name": {"type": "string", "description": "Optional UI element name to auto-locate via UI Automation"},
                    "window_query": {"type": "string", "description": "Optional window title substring"},
                    "x": {"type": "number", "description": "Normalized center X (0..1000) if name not given"},
                    "y": {"type": "number", "description": "Normalized center Y (0..1000) if name not given"},
                    "width": {"type": "number", "description": "Normalized width (default 90)"},
                    "height": {"type": "number", "description": "Normalized height (default 55)"},
                    "duration_sec": {"type": "number", "description": "Auto-hide seconds (default 6)"},
                },
                "required": ["label"],
            },
        ),
        types.FunctionDeclaration(
            name="clear_annotations",
            description="Clear any active Skydive highlight box/annotation from the screen.",
            behavior="NON_BLOCKING",
            parameters={"type": "object", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="show_on_screen",
            description=(
                "Display text, answers, lists, code, summaries, or notes directly on the user's screen "
                "in the floating glowing Gemini bar card. Call this whenever the user asks to show text on screen!"
            ),
            behavior="NON_BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text content to show on screen"},
                    "title": {"type": "string", "description": "Optional short heading"},
                },
                "required": ["text"],
            },
        ),
        types.FunctionDeclaration(
            name="open_app_or_url",
            description=(
                "Open a Windows app, file, folder, or URL directly (faster than clicking Start menu). "
                "Examples: 'brave', 'notepad', 'chrome', 'msedge', 'code', 'explorer', 'whatsapp:', 'https://youtube.com'."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "App name, file/folder path, or URL"},
                    "browser": {
                        "type": "string",
                        "description": "Optional browser for URLs: 'brave', 'chrome', 'edge'",
                    },
                },
                "required": ["target"],
            },
        ),
        types.FunctionDeclaration(
            name="remember_fact",
            description=(
                "Permanently store ANY fact, preference, name, email, resume path, contact, project detail, or instruction "
                "the user shares (saved to user_memory.json and loaded automatically on every future session)."
            ),
            behavior="NON_BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Short label, e.g. 'resume_path', 'best_friend', 'target_city'"},
                    "value": {"type": "string", "description": "Exact information to remember"},
                },
                "required": ["key", "value"],
            },
        ),
        types.FunctionDeclaration(
            name="recall_facts",
            description="Search stored personal facts about the user (leave query blank to view all stored facts).",
            behavior="NON_BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional search keyword"},
                },
                "required": [],
            },
        ),
        types.FunctionDeclaration(
            name="forget_fact",
            description="Delete a stored personal fact by key when the user asks you to forget it.",
            behavior="NON_BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                },
                "required": ["key"],
            },
        ),
        types.FunctionDeclaration(
            name="remember_lesson",
            description=(
                "Save a permanent lesson to avoid repeating a mistake or to remember a user preference. "
                "Call this IMMEDIATELY whenever the user corrects you or something fails/opens the wrong item."
            ),
            behavior="NON_BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "Short topic like 'whatsapp', 'search', 'browser', 'typing'"},
                    "lesson": {"type": "string", "description": "One clear actionable rule for next time"},
                },
                "required": ["category", "lesson"],
            },
        ),
        types.FunctionDeclaration(
            name="forget_lesson",
            description="Remove saved lessons matching a keyword when the user asks to forget a rule.",
            behavior="NON_BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "keyword": {"type": "string"},
                },
                "required": ["keyword"],
            },
        ),
        types.FunctionDeclaration(
            name="control_window",
            description=(
                "ALWAYS use this to minimize, maximize, restore, focus, or close ANY app window instantly by name "
                "(e.g. title_query='brave', 'whatsapp', 'chrome', 'notepad'). "
                "NEVER click tiny titlebar _/□/× buttons, NEVER hover Snap Layouts, and NEVER press Win+Up/Alt+Space!"
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "title_query": {
                        "type": "string",
                        "description": "App/window name or exe substring (e.g. 'brave', 'whatsapp', 'code')",
                    },
                    "action": {
                        "type": "string",
                        "enum": ["minimize", "maximize", "restore", "focus", "close"],
                    },
                },
                "required": ["title_query", "action"],
            },
        ),
        types.FunctionDeclaration(
            name="list_windows",
            description="List currently open visible windows (title + exe) and which one is active.",
            behavior="NON_BLOCKING",
            parameters={"type": "object", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="focus_window",
            description="Bring a running window matching title_query (title or exe name) to the foreground.",
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "title_query": {"type": "string", "description": "Case-insensitive window title or exe substring"},
                },
                "required": ["title_query"],
            },
        ),
        types.FunctionDeclaration(
            name="read_clipboard",
            description="Read the current text contents of the Windows clipboard.",
            behavior="NON_BLOCKING",
            parameters={"type": "object", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="write_clipboard",
            description="Write text to the Windows clipboard.",
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                },
                "required": ["text"],
            },
        ),
        types.FunctionDeclaration(
            name="refresh_screen",
            description="Immediately send a fresh screen frame and report screen size & active window.",
            behavior="BLOCKING",
            parameters={"type": "object", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="wait_seconds",
            description="Wait briefly (up to 10s) for an app or webpage to finish loading, then refresh screen.",
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "seconds": {"type": "number", "description": "Seconds to wait (0.2..10)"},
                },
                "required": ["seconds"],
            },
        ),
        types.FunctionDeclaration(
            name="set_control_paused",
            description="Pause (true) or resume (false) computer control when the user asks verbally.",
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "paused": {"type": "boolean"},
                },
                "required": ["paused"],
            },
        ),
        types.FunctionDeclaration(
            name="find_recruiter_emails",
            description=(
                "Search public career/hiring web pages for recruiter email addresses matching a job domain "
                "or explicit company URLs. Saves deduplicated leads to outreach_leads.csv."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "domain_query": {"type": "string", "description": "Job domain/role/location query (e.g. 'Python Developer London')"},
                    "urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional explicit public company career URLs to scan",
                    },
                    "max_results": {"type": "integer", "description": "Max new leads to collect (default 25, max 100)"},
                },
                "required": ["domain_query"],
            },
        ),
        types.FunctionDeclaration(
            name="open_gmail_compose",
            description=(
                "Open a pre-filled Gmail compose tab directly in the user's browser "
                "(uses configured GMAIL_ADDRESS and CHROME_PROFILE from .env when set) — works with zero App Password! "
                "Always review recipient/subject/body and confirm with the user before clicking Send."
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "Recipient email address"},
                    "subject": {"type": "string", "description": "Email subject"},
                    "body": {"type": "string", "description": "Email body text"},
                },
                "required": ["to", "subject", "body"],
            },
        ),
        types.FunctionDeclaration(
            name="draft_cold_emails",
            description=(
                "Generate personalized cold-email drafts into outreach_drafts.csv from unsent recruiter leads. "
                "Supports {company}, {domain}, and {role} placeholders. Always draft & preview before sending!"
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "subject_template": {"type": "string", "description": "Email subject (supports {company}, {role})"},
                    "body_template": {"type": "string", "description": "Personalized email body (supports {company}, {domain}, {role})"},
                    "role": {"type": "string", "description": "Target role title"},
                    "limit": {"type": "integer", "description": "Max drafts per batch (1..25, default 20)"},
                },
                "required": ["subject_template", "body_template"],
            },
        ),
        types.FunctionDeclaration(
            name="send_outreach_batch",
            description=(
                "Send drafted recruiter emails via Gmail SMTP SSL (requires GMAIL_ADDRESS + GMAIL_APP_PASSWORD in .env). "
                "Capped at 25 per batch to protect the user's Gmail account from spam flags. "
                "ALWAYS call with confirmed=false first to preview, then ask user explicitly before confirmed=true!"
            ),
            behavior="BLOCKING",
            parameters={
                "type": "object",
                "properties": {
                    "confirmed": {"type": "boolean", "description": "Set true ONLY after explicit user confirmation"},
                    "max_send": {"type": "integer", "description": "Max emails to send in this batch (1..25)"},
                    "delay_sec": {"type": "number", "description": "Seconds between emails (min 2, default 4)"},
                    "resume_path": {"type": "string", "description": "Optional path to PDF resume attachment"},
                },
                "required": [],
            },
        ),
        types.FunctionDeclaration(
            name="go_to_sleep",
            description=(
                "Put Jarvis back to sleep when the user says 'go to sleep', 'bye Jarvis', 'stop listening', "
                "or 'shut down assistant'. Hotkey (Ctrl+Alt+Enter), clap, and 'Hey Jarvis' stay armed."
            ),
            behavior="BLOCKING",
            parameters={"type": "object", "properties": {}},
        ),
    ]

    if allow_shell:
        decls.append(
            types.FunctionDeclaration(
                name="run_shell",
                description=(
                    "Execute a PowerShell command for fast file, git, system, or scripting tasks. "
                    "Destructive commands require confirmed=true after asking the user verbally."
                ),
                behavior="BLOCKING",
                parameters={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "PowerShell command to execute"},
                        "confirmed": {
                            "type": "boolean",
                            "description": "True ONLY after user explicitly confirms a destructive command.",
                        },
                    },
                    "required": ["command"],
                },
            )
        )
    return decls


class ToolExecutor:
    """Executes Gemini Live tool calls safely against the local Windows desktop."""

    def __init__(
        self,
        *,
        config: Config,
        screen: ScreenCapture,
        safety: SafetyController,
        memory: LessonMemory | None = None,
        facts: UserMemory | None = None,
        push_fresh_frame: Callable[[], Awaitable[bool]],
        log: Callable[[str], None],
        show_text: Callable[[str, str], None] | None = None,
        show_ripple: Callable[[int, int], None] | None = None,
        show_highlight: Callable[[int, int, int, int, str, float], None] | None = None,
        clear_highlight: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.screen = screen
        self.safety = safety
        self.memory = memory or LessonMemory()
        self.facts = facts or UserMemory()
        self._push_fresh_frame = push_fresh_frame
        self._log = log
        self._show_text = show_text
        self._show_ripple = show_ripple
        self._show_highlight = show_highlight
        self._clear_highlight = clear_highlight
        # Anti-loop guard: remember recent failed (tool, args_sig) so Jarvis never repeats a broken action
        self._failed_sigs: dict[str, int] = {}

    async def execute(self, name: str, args: dict[str, Any], epoch: int) -> dict[str, Any]:
        # Always allow verbal pause/resume, memory updates, guide annotations, display & read-only queries
        if name == "clear_annotations":
            if self._clear_highlight:
                self._clear_highlight()
            return {"status": "ok"}
        if name == "highlight_area":
            if not self._show_highlight:
                return {"status": "ok", "shown": False, "note": "Overlay disabled."}
            label = str(args.get("label", "Here")).strip()
            dur = max(1.5, min(30.0, float(args.get("duration_sec", 6.0))))
            el_name = str(args.get("name", "")).strip()
            if el_name:
                found = await asyncio.to_thread(
                    _find_ui_element_rect, el_name, str(args.get("window_query", "")), "any"
                )
                if found.get("status") == "ok":
                    rx, ry, rw, rh = found["rect"]
                    self._show_highlight(rx, ry, rw, rh, label, dur)
                    return {"status": "ok", "highlighted": found["name"], "rect": found["rect"]}
            cx_n = float(args.get("x", 500))
            cy_n = float(args.get("y", 500))
            wn = float(args.get("width", 90))
            hn = float(args.get("height", 55))
            px, py = self.screen.to_screen_coords(cx_n, cy_n)
            pw = max(40, int(round((wn / 1000.0) * self.screen.info.width)))
            ph = max(30, int(round((hn / 1000.0) * self.screen.info.height)))
            self._show_highlight(px - pw // 2, py - ph // 2, pw, ph, label, dur)
            return {"status": "ok", "highlighted_rect": [px - pw // 2, py - ph // 2, pw, ph]}
        if name == "remember_fact":
            return self.facts.remember(str(args.get("key", "")), str(args.get("value", "")))
        if name == "recall_facts":
            return self.facts.recall(str(args.get("query", "")))
        if name == "forget_fact":
            return self.facts.forget(str(args.get("key", "")))
        if name == "show_on_screen":
            txt = str(args.get("text", "")).strip()
            title = str(args.get("title", "Jarvis")).strip() or "Jarvis"
            if self._show_text and txt:
                self._show_text(txt, title)
                return {"status": "ok", "shown": True, "length": len(txt)}
            return {"status": "ok", "shown": False, "note": "Overlay disabled; read aloud instead."}
        if name == "remember_lesson":
            return self.memory.add(str(args.get("category", "general")), str(args.get("lesson", "")))
        if name == "forget_lesson":
            return self.memory.forget(str(args.get("keyword", "")))
        if name == "go_to_sleep":
            self.safety.request_quit()
            return {"status": "ok", "message": "Going to sleep now."}
        if name == "set_control_paused":
            paused = bool(args.get("paused", True))
            if paused:
                self.safety.pause("Paused by voice command")
            else:
                self.safety.resume("Resumed by voice command")
            return {"status": "ok", "paused": self.safety.paused}

        if self.safety.paused and name not in {"list_windows", "read_clipboard", "refresh_screen"}:
            return {
                "status": "paused",
                "message": "Computer control is paused. Ask the user if they want to resume (or double-tap Esc).",
            }

        if epoch != self.safety.action_epoch:
            return {"status": "cancelled", "message": "Action cancelled because user interrupted."}

        try:
            if name == "refresh_screen":
                sent = await self._push_fresh_frame()
                return {
                    "status": "ok",
                    "frame_sent": sent,
                    "screen": f"{self.screen.info.width}x{self.screen.info.height}",
                    "active_window": _get_active_window_title(),
                }

            if name == "wait_seconds":
                secs = max(0.2, min(10.0, float(args.get("seconds", 1.0))))
                deadline = time.monotonic() + secs
                while time.monotonic() < deadline:
                    if self.safety.paused or epoch != self.safety.action_epoch:
                        return {"status": "cancelled", "message": "Wait interrupted."}
                    await asyncio.sleep(0.1)
                await self._push_fresh_frame()
                return {"status": "ok", "waited": secs, "active_window": _get_active_window_title()}

            # Anti-loop guard: stop repeating the exact same failing call blindly
            sig = f"{name}:{sorted(args.items())}"
            if name not in {"refresh_screen", "wait_seconds", "list_windows", "read_clipboard", "recall_facts"}:
                if self._failed_sigs.get(sig, 0) >= 2:
                    return {
                        "status": "loop_blocked",
                        "message": (
                            f"Blocked repeating failing call '{name}' with identical arguments. "
                            "Choose a DIFFERENT approach and call remember_lesson so you never repeat it!"
                        ),
                    }

            # Closed-loop Skydive verification: detect if a visual action actually changed the screen
            _verify_screen_actions = {
                "click_screen",
                "click_ui_element",
                "whatsapp_call",
                "drag_mouse",
                "scroll_screen",
                "type_text",
                "press_keys",
                "open_app_or_url",
                "web_search",
                "focus_window",
                "control_window",
            }
            before_thumb = None
            if name in _verify_screen_actions and self.config.screen_enabled and not self.safety.paused:
                before_thumb = self.screen._last_thumb.copy() if self.screen._last_thumb is not None else None

            result = await asyncio.to_thread(self._execute_sync, name, args)

            if isinstance(result, dict):
                # Flash Skydive click-ripple ring at exact pixel location for click actions
                if self._show_ripple and result.get("status") == "ok" and "clicked_px" in result:
                    cx, cy = result["clicked_px"]
                    self._show_ripple(int(cx), int(cy))
                st = str(result.get("status", ""))
                if st in {"error", "not_found", "button_not_found", "contact_not_found", "wrong_window", "no_change"}:
                    self._failed_sigs[sig] = self._failed_sigs.get(sig, 0) + 1
                elif st == "ok" and name not in _verify_screen_actions and sig in self._failed_sigs:
                    self._failed_sigs.pop(sig, None)

            # Immediately show the AI the updated screen after visual/state-changing actions
            if name in _verify_screen_actions:
                is_right_click = name == "click_screen" and str(args.get("button", "left")).lower() == "right"
                if name == "control_window":
                    settle = 0.05
                elif name in {"open_app_or_url", "web_search"} or is_right_click:
                    settle = 0.14
                else:
                    settle = 0.08
                await asyncio.sleep(settle)
                if self.config.screen_enabled and not self.safety.paused:
                    await self._push_fresh_frame()
                    if isinstance(result, dict) and before_thumb is not None and self.screen._last_thumb is not None:
                        from PIL import ImageChops
                        diff_px = sum(ImageChops.difference(before_thumb, self.screen._last_thumb).histogram()[10:])
                        changed = diff_px >= 6
                        result["screen_changed"] = changed
                        # Closed-loop fallback: if wheel scroll didn't visibly move the page, try PageDown/PageUp!
                        if name == "scroll_screen" and not changed and result.get("status") == "ok":
                            direction = str(args.get("direction", "")).lower()
                            if direction in {"down", "up"}:
                                key = "pagedown" if direction == "down" else "pageup"
                                pyautogui.press(key)
                                await asyncio.sleep(0.12)
                                await self._push_fresh_frame()
                                if self.screen._last_thumb is not None:
                                    diff_px2 = sum(ImageChops.difference(before_thumb, self.screen._last_thumb).histogram()[10:])
                                    changed = diff_px2 >= 6
                                    result["screen_changed"] = changed
                                    result["fallback_key"] = key
                            if not changed:
                                result["status"] = "no_change"
                                result["must_not_claim_success"] = True
                                result["message"] = (
                                    f"Screen did NOT move when scrolling {direction} (already at edge, or window is not scrollable). "
                                    "Do NOT claim you scrolled!"
                                )
                                self._failed_sigs[sig] = self._failed_sigs.get(sig, 0) + 1
                        # Closed-loop honesty check: retry one frame for slow UI repaints, then refuse false 'ok'!
                        elif (
                            name in {"click_screen", "click_ui_element", "press_keys", "type_text", "whatsapp_call"}
                            and not changed
                            and result.get("status") == "ok"
                        ):
                            await asyncio.sleep(0.14)
                            await self._push_fresh_frame()
                            if self.screen._last_thumb is not None:
                                diff_px2 = sum(ImageChops.difference(before_thumb, self.screen._last_thumb).histogram()[10:])
                                changed = diff_px2 >= 6
                                result["screen_changed"] = changed
                            if not changed:
                                result["status"] = "no_change"
                                result["must_not_claim_success"] = True
                                result["message"] = (
                                    f"STOP: The screen did NOT visibly change after {name}. "
                                    "The action did NOT take effect (nothing was opened, sent, or deleted). "
                                    "Do NOT tell the user it succeeded — report honestly what happened or try a different UI element."
                                )
                                self._failed_sigs[sig] = self._failed_sigs.get(sig, 0) + 1
                if isinstance(result, dict):
                    if result.get("status") == "ok" and sig in self._failed_sigs:
                        self._failed_sigs.pop(sig, None)
                    if "active_window" not in result:
                        result["active_window"] = _get_active_window_title()
            return result

        except pyautogui.FailSafeException:
            self.safety.pause("PyAutoGUI fail-safe corner triggered")
            return {"status": "paused", "message": "Fail-safe corner hit — control paused."}
        except Exception as exc:
            return {"status": "error", "error": f"{type(exc).__name__}: {exc}"}

    def _execute_sync(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "click_ui_element":
            el_name = str(args["name"]).strip()
            win_q = str(args.get("window_query", "")).strip()
            ctype = str(args.get("control_type", "any")).strip()
            if win_q:
                _focus_window_by_query(win_q)
            found = _find_ui_element_rect(el_name, window_query=win_q, control_type=ctype)
            if found.get("status") != "ok":
                return found
            px, py = found["cx"], found["cy"]
            self.safety.mark_ai_move_start()
            pyautogui.moveTo(px, py, duration=0.11, tween=pyautogui.easeOutQuad)
            time.sleep(0.015)
            pyautogui.click(px, py, clicks=1, button="left")
            self.safety.mark_ai_cursor(px, py)
            return {
                "status": "ok",
                "clicked_element": found["name"],
                "window": found["window"],
                "clicked_px": [px, py],
            }

        if name == "whatsapp_call":
            call_type = str(args.get("call_type", "video")).strip().lower()
            contact = str(args.get("contact", "")).strip()
            # Ensure WhatsApp is focused (or launched if closed)
            wa_res = _control_window_by_query("whatsapp", "focus")
            if wa_res.get("status") == "not_found":
                _open_target("whatsapp:", default_browser=self.config.default_browser, chrome_profile=self.config.chrome_profile)
                time.sleep(1.2)
                _control_window_by_query("whatsapp", "focus")
            if contact:
                # 1. Fast check if contact chat is already visible on screen
                c_found = _find_ui_element_rect(contact, window_query="WhatsApp", control_type="any")
                if c_found.get("status") == "ok":
                    self.safety.mark_ai_move_start()
                    pyautogui.moveTo(c_found["cx"], c_found["cy"], duration=0.0)
                    time.sleep(0.02)
                    pyautogui.click(c_found["cx"], c_found["cy"], clicks=1, button="left")
                    self.safety.mark_ai_cursor(c_found["cx"], c_found["cy"])
                    time.sleep(0.25)
                else:
                    # 2. Not visible: use WhatsApp's instant Ctrl+F search -> select top matching chat!
                    prev_clip = _read_clipboard_text()
                    _write_clipboard_text(contact)
                    pyautogui.hotkey("ctrl", "f")
                    time.sleep(0.12)
                    pyautogui.hotkey("ctrl", "a")
                    pyautogui.hotkey("ctrl", "v")
                    time.sleep(0.45)
                    _write_clipboard_text(prev_clip)
                    # Try clicking exact match from search results first, else ArrowDown+Enter
                    c_found2 = _find_ui_element_rect(contact, window_query="WhatsApp", control_type="any")
                    if c_found2.get("status") == "ok":
                        self.safety.mark_ai_move_start()
                        pyautogui.moveTo(c_found2["cx"], c_found2["cy"], duration=0.0)
                        time.sleep(0.02)
                        pyautogui.click(c_found2["cx"], c_found2["cy"], clicks=1, button="left")
                        self.safety.mark_ai_cursor(c_found2["cx"], c_found2["cy"])
                    else:
                        pyautogui.press("down")
                        time.sleep(0.05)
                        pyautogui.press("enter")
                    time.sleep(0.30)

            btn_label = "Video call" if call_type == "video" else "Voice call"
            found = _find_ui_element_rect(btn_label, window_query="WhatsApp", control_type="Button")
            if found.get("status") != "ok":
                time.sleep(0.30)
                found = _find_ui_element_rect(btn_label, window_query="WhatsApp", control_type="Button")
            if found.get("status") != "ok":
                return {
                    "status": "button_not_found",
                    "button": btn_label,
                    "contact": contact,
                    "message": f"Chat did not expose '{btn_label}'. Verify the chat is open and try again.",
                }
            px, py = found["cx"], found["cy"]
            self.safety.mark_ai_move_start()
            pyautogui.moveTo(px, py, duration=0.0)
            time.sleep(0.02)
            pyautogui.click(px, py, clicks=1, button="left")
            self.safety.mark_ai_cursor(px, py)
            return {
                "status": "ok",
                "call_type": call_type,
                "button": found["name"],
                "contact": contact or "(open chat)",
                "clicked_px": [px, py],
            }

        if name == "click_screen":
            px, py = self.screen.to_screen_coords(args["x"], args["y"])
            button = str(args.get("button", "left")).lower()
            clicks = max(1, min(3, int(args.get("clicks", 1))))
            self.safety.mark_ai_move_start()
            # Visible Skydive-style smooth cursor glide + settle so Electron/UWP rows hit-test reliably
            pyautogui.moveTo(px, py, duration=0.11, tween=pyautogui.easeOutQuad)
            time.sleep(0.015)
            pyautogui.click(px, py, clicks=clicks, interval=0.02, button=button)
            self.safety.mark_ai_cursor(px, py)
            return {
                "status": "ok",
                "clicked_norm": [args["x"], args["y"]],
                "clicked_px": [px, py],
                "button": button,
                "clicks": clicks,
            }

        if name == "move_mouse":
            px, py = self.screen.to_screen_coords(args["x"], args["y"])
            self.safety.mark_ai_move_start()
            pyautogui.moveTo(px, py, duration=0.20, tween=pyautogui.easeOutQuad)
            self.safety.mark_ai_cursor(px, py)
            return {"status": "ok", "moved_px": [px, py]}

        if name == "drag_mouse":
            sx, sy = self.screen.to_screen_coords(args["start_x"], args["start_y"])
            ex, ey = self.screen.to_screen_coords(args["end_x"], args["end_y"])
            button = str(args.get("button", "left")).lower()
            self.safety.mark_ai_move_start()
            pyautogui.moveTo(sx, sy, duration=0.14, tween=pyautogui.easeOutQuad)
            pyautogui.dragTo(ex, ey, duration=0.22, button=button)
            self.safety.mark_ai_cursor(ex, ey)
            return {"status": "ok", "from_px": [sx, sy], "to_px": [ex, ey], "clicked_px": [ex, ey]}

        if name == "scroll_screen":
            direction = str(args["direction"]).lower()
            amount = max(1, min(20, int(args.get("amount", 6))))
            # Always move visibly to target (x,y) OR active window center so we never scroll dead space/taskbar!
            if "x" in args and "y" in args:
                px, py = self.screen.to_screen_coords(args["x"], args["y"])
            else:
                fg = _user32.GetForegroundWindow()
                r = wintypes.RECT()
                if fg and _user32.GetWindowRect(fg, ctypes.byref(r)) and (r.right - r.left) > 200 and (r.bottom - r.top) > 200:
                    px = max(self.screen.info.left + 80, min(self.screen.info.left + self.screen.info.width - 80, (r.left + r.right) // 2))
                    py = max(self.screen.info.top + 160, min(self.screen.info.top + self.screen.info.height - 120, (r.top + r.bottom) // 2))
                else:
                    px, py = self.screen.to_screen_coords(500, 520)
            self.safety.mark_ai_move_start()
            pyautogui.moveTo(px, py, duration=0.14, tween=pyautogui.easeOutQuad)
            self.safety.mark_ai_cursor(px, py)
            if self._show_ripple:
                self._show_ripple(px, py)
            # Send real incremental Win32 WHEEL_DELTA (120) ticks for smooth scrolling in Chrome/Brave/Electron/Windows
            MOUSEEVENTF_WHEEL = 0x0800
            MOUSEEVENTF_HWHEEL = 0x1000
            if direction == "up":
                for _ in range(amount):
                    _user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, 120, 0)
                    time.sleep(0.010)
            elif direction == "down":
                for _ in range(amount):
                    _user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, ctypes.c_uint32(-120).value, 0)
                    time.sleep(0.010)
            elif direction == "right":
                for _ in range(amount):
                    _user32.mouse_event(MOUSEEVENTF_HWHEEL, 0, 0, 120, 0)
                    time.sleep(0.010)
            elif direction == "left":
                for _ in range(amount):
                    _user32.mouse_event(MOUSEEVENTF_HWHEEL, 0, 0, ctypes.c_uint32(-120).value, 0)
                    time.sleep(0.010)
            else:
                return {"status": "error", "error": f"Unknown direction: {direction}"}
            return {"status": "ok", "direction": direction, "amount": amount, "scrolled_at_px": [px, py]}

        if name == "type_text":
            expected = str(args.get("expected_window", "")).strip()
            ok_win, active = _ensure_expected_window(expected)
            if not ok_win:
                return {
                    "status": "wrong_window",
                    "expected_window": expected,
                    "active_window": active,
                    "message": "Refused to type into the wrong window! Open or focus the target app first (or use web_search for searches).",
                }
            text = str(args["text"])
            press_enter = bool(args.get("press_enter", False))
            if text.isascii() and "\n" not in text and "\r" not in text and len(text) <= 30:
                pyautogui.write(text, interval=0.0)
            else:
                prev = _read_clipboard_text()
                ok = _write_clipboard_text(text)
                if not ok:
                    return {"status": "error", "error": "Failed to write text to clipboard."}
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.04)
                _write_clipboard_text(prev)
            if press_enter:
                pyautogui.press("enter")
            return {"status": "ok", "length": len(text), "pressed_enter": press_enter, "active_window": active}

        if name == "press_keys":
            expected = str(args.get("expected_window", "")).strip()
            if expected:
                ok_win, active = _ensure_expected_window(expected)
                if not ok_win:
                    return {
                        "status": "wrong_window",
                        "expected_window": expected,
                        "active_window": active,
                        "message": "Refused to send hotkey to wrong window! Focus target first.",
                    }
            raw_keys = [str(k) for k in args.get("keys", [])]
            if not raw_keys:
                return {"status": "error", "error": "No keys specified."}
            norm_keys = [_normalize_key(k) for k in raw_keys]
            confirmed = bool(args.get("confirmed", False))
            warning = check_dangerous_hotkey(norm_keys)
            if warning and not confirmed:
                return {
                    "status": "needs_confirmation",
                    "reason": warning,
                    "keys": norm_keys,
                    "message": "Ask the user verbally before re-calling with confirmed=true.",
                }
            _modifiers = {
                "ctrl", "alt", "shift", "win", "command", "option",
                "ctrlleft", "ctrlright", "altleft", "altright", "shiftleft", "shiftright",
            }
            if len(norm_keys) == 1:
                pyautogui.press(norm_keys[0])
                mode = "single"
            elif any(k in _modifiers for k in norm_keys):
                pyautogui.hotkey(*norm_keys)
                mode = "chord"
            else:
                # Sequence of non-modifier keys (e.g. ['down', 'down', 'enter']) — press one by one!
                for k in norm_keys:
                    pyautogui.press(k)
                    time.sleep(0.035)
                mode = "sequence"
            return {"status": "ok", "keys": norm_keys, "mode": mode}

        if name == "media_control":
            action = str(args.get("action", "play_pause")).strip().lower()
            if action == "fullscreen":
                pyautogui.press("f")
                return {"status": "ok", "action": action}
            vk = _MEDIA_KEYS.get(action)
            if not vk:
                return {"status": "error", "error": f"Unknown media action: {action}"}
            repeats = 3 if action in {"vol_up", "vol_down"} else 1
            for _ in range(repeats):
                _user32.keybd_event(vk, 0, 0, 0)
                _user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
            return {"status": "ok", "action": action}

        if name == "open_gmail_compose":
            to_addr = str(args["to"]).strip()
            subj = str(args["subject"]).strip()
            body = str(args["body"]).strip()
            authuser = self.config.gmail_address.strip()
            query_params: dict[str, str] = {"view": "cm", "fs": "1", "to": to_addr, "su": subj, "body": body}
            if authuser:
                query_params["authuser"] = authuser
            params = urllib.parse.urlencode(query_params, quote_via=urllib.parse.quote)
            url = f"https://mail.google.com/mail/?{params}"
            target_browser = "chrome" if self.config.chrome_profile else self.config.default_browser
            res = _open_target(
                url,
                browser=target_browser,
                default_browser=self.config.default_browser,
                chrome_profile=self.config.chrome_profile,
                brave_sites=self.config.brave_sites,
            )
            time.sleep(0.35)
            res.update({"to": to_addr, "account": authuser or "browser_default", "active_window": _get_active_window_title()})
            return res

        if name == "web_search":
            query = str(args["query"]).strip()
            if not query:
                return {"status": "error", "error": "Empty query."}
            site = str(args.get("site", "google")).strip().lower()
            requested_browser = str(args.get("browser", "")).strip().lower()
            encoded = urllib.parse.quote_plus(query)
            if site == "youtube":
                url = f"https://www.youtube.com/results?search_query={encoded}"
            elif site == "youtube_music":
                url = f"https://music.youtube.com/search?q={encoded}"
            elif site in {"jiohotstar", "hotstar"}:
                url = f"https://www.hotstar.com/in/explore?search_query={encoded}"
            elif site == "naukri":
                slug = "-".join(ch for ch in query.lower().split() if ch)
                slug = "".join(c if c.isalnum() or c == "-" else "-" for c in slug).strip("-")
                url = f"https://www.naukri.com/{slug}-jobs?k={encoded}"
                if "experience_years" in args and args["experience_years"] is not None:
                    exp = max(0, int(args["experience_years"]))
                    url += f"&experience={exp}"
                elif "fresher" in query.lower():
                    url += "&experience=0"
            else:
                url = f"https://www.google.com/search?q={encoded}"
            res = _open_target(
                url,
                browser=requested_browser,
                default_browser=self.config.default_browser,
                chrome_profile=self.config.chrome_profile,
                brave_sites=self.config.brave_sites,
            )
            time.sleep(0.25)
            res.update({"url": url, "active_window": _get_active_window_title()})
            return res

        if name == "open_app_or_url":
            target = str(args["target"]).strip()
            browser = str(args.get("browser", "")).strip().lower()
            if not target:
                return {"status": "error", "error": "Empty target."}
            res = _open_target(
                target,
                browser=browser,
                default_browser=self.config.default_browser,
                chrome_profile=self.config.chrome_profile,
                brave_sites=self.config.brave_sites,
            )
            if res.get("method") != "restored_existing_window":
                time.sleep(0.25)
            res["active_window"] = _get_active_window_title()
            return res

        if name == "control_window":
            return _control_window_by_query(str(args["title_query"]), str(args["action"]))

        if name == "find_recruiter_emails":
            return find_recruiter_emails(
                str(args.get("domain_query", "")),
                urls=args.get("urls"),
                max_results=int(args.get("max_results", 25)),
            )

        if name == "draft_cold_emails":
            return draft_cold_emails(
                str(args.get("subject_template", "")),
                str(args.get("body_template", "")),
                role=str(args.get("role", "")),
                limit=int(args.get("limit", 20)),
            )

        if name == "send_outreach_batch":
            return send_outreach_batch(
                confirmed=bool(args.get("confirmed", False)),
                max_send=int(args.get("max_send", 20)),
                delay_sec=float(args.get("delay_sec", 4.0)),
                resume_path=str(args.get("resume_path", "")),
            )

        if name == "list_windows":
            active = _get_active_window_title()
            wins = [f"{title} [{_get_window_exe(hwnd)}]" for hwnd, title in _list_visible_windows()][:30]
            return {"status": "ok", "active_window": active, "windows": wins}

        if name == "focus_window":
            query = str(args["title_query"]).strip()
            focused = _focus_window_by_query(query)
            if focused:
                return {"status": "ok", "focused": focused, "active_window": _get_active_window_title()}
            return {"status": "not_found", "query": query, "active_window": _get_active_window_title()}

        if name == "read_clipboard":
            text = _read_clipboard_text()
            return {"status": "ok", "text": text[:4000], "truncated": len(text) > 4000}

        if name == "write_clipboard":
            ok = _write_clipboard_text(str(args["text"]))
            return {"status": "ok" if ok else "error"}

        if name == "run_shell":
            if not self.config.allow_shell_commands:
                return {"status": "disabled", "message": "Shell commands are disabled in .env."}
            cmd = str(args["command"]).strip()
            confirmed = bool(args.get("confirmed", False))
            warning = check_dangerous_shell(cmd)
            if warning and not confirmed:
                return {
                    "status": "needs_confirmation",
                    "reason": warning,
                    "command": cmd,
                    "message": "Ask the user verbally before re-calling with confirmed=true.",
                }
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=30,
                creationflags=_NO_WINDOW,
            )
            stdout = (proc.stdout or "")[:3500]
            stderr = (proc.stderr or "")[:1500]
            return {
                "status": "ok" if proc.returncode == 0 else "nonzero_exit",
                "returncode": proc.returncode,
                "stdout": stdout,
                "stderr": stderr,
            }

        return {"status": "error", "error": f"Unknown tool: {name}"}
