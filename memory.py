"""Tiny persistent self-correction memory (lessons.json, zero extra RAM/deps).

Whenever the user corrects a mistake or an action hits the wrong app/target,
the assistant saves a concise lesson here and reloads all lessons into its
system prompt on every session so it never repeats the same mistake.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

MEMORY_FILE = Path(__file__).resolve().parent / "lessons.json"
FACTS_FILE = Path(__file__).resolve().parent / "user_memory.json"
RECENT_FILE = Path(__file__).resolve().parent / "recent_memory.txt"
MAX_LESSONS = 100
MAX_FACTS = 200
MAX_RECENT_LINES = 24

_DEFAULT_LESSONS: list[dict[str, str]] = [
    {
        "category": "search",
        "lesson": "For web, movie, or YouTube searches, always use web_search (or open_app_or_url with a direct URL) instead of type_text so queries never land in the wrong window.",
    },
    {
        "category": "typing",
        "lesson": "Never type into Antigravity or a code editor unless the user explicitly asked. Always pass expected_window to type_text and press_keys, and verify active_window matches.",
    },
    {
        "category": "whatsapp",
        "lesson": "In WhatsApp, count chat rows carefully from the very top visible chat below the search/filter bar (pinned chats count as #1, #2, etc.), click near the horizontal center of the row (x ~200), and verify the opened chat title matches on the refreshed screen.",
    },
    {
        "category": "browser",
        "lesson": "ONLY youtube.com, music.youtube.com (youtubemusic.com), and jiohotstar (hotstar.com) open in Brave. EVERYTHING ELSE (naukri.com, Google, Gmail, all other sites) opens in Chrome. Never open Edge unless explicitly asked.",
    },
    {
        "category": "display",
        "lesson": "Whenever the user asks to show or display text on screen, call show_on_screen(text, title) so it renders directly in the floating glowing Gemini card.",
    },
    {
        "category": "windows",
        "lesson": "Always use control_window(title_query=..., action='minimize'|'maximize'|'restore'|'focus'|'close') for window actions — never click tiny titlebar icons or press Win+Up/Alt+Space, which causes menus/delays or acts on Antigravity instead.",
    },
]


class LessonMemory:
    def __init__(self, path: Path = MEMORY_FILE) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._lessons: list[dict[str, str]] = []
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    self._lessons = [
                        {
                            "category": str(x.get("category", "general")).strip()[:40],
                            "lesson": str(x.get("lesson", "")).strip()[:280],
                            "ts": str(x.get("ts", "")),
                        }
                        for x in raw
                        if isinstance(x, dict) and str(x.get("lesson", "")).strip()
                    ][-MAX_LESSONS:]
                    return
            except Exception:
                pass
        # Seed with initial lessons from observed mistakes
        ts = time.strftime("%Y-%m-%d")
        self._lessons = [{**item, "ts": ts} for item in _DEFAULT_LESSONS]
        self._save_locked()

    def _save_locked(self) -> None:
        try:
            self.path.write_text(
                json.dumps(self._lessons, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    def add(self, category: str, lesson: str) -> dict[str, object]:
        cat = (category or "general").strip().lower()[:40]
        text = (lesson or "").strip()[:280]
        if not text:
            return {"status": "error", "error": "Empty lesson."}
        with self._lock:
            norm = text.lower()
            for existing in self._lessons:
                if existing["lesson"].lower() == norm:
                    return {"status": "already_saved", "total": len(self._lessons)}
            self._lessons.append(
                {"category": cat, "lesson": text, "ts": time.strftime("%Y-%m-%d")}
            )
            if len(self._lessons) > MAX_LESSONS:
                self._lessons = self._lessons[-MAX_LESSONS:]
            self._save_locked()
            return {"status": "saved", "category": cat, "lesson": text, "total": len(self._lessons)}

    def forget(self, keyword: str) -> dict[str, object]:
        kw = (keyword or "").strip().lower()
        if not kw:
            return {"status": "error", "error": "Empty keyword."}
        with self._lock:
            before = len(self._lessons)
            self._lessons = [x for x in self._lessons if kw not in x["lesson"].lower() and kw not in x["category"].lower()]
            removed = before - len(self._lessons)
            if removed:
                self._save_locked()
            return {"status": "ok", "removed": removed, "total": len(self._lessons)}

    def format_for_prompt(self) -> str:
        with self._lock:
            if not self._lessons:
                return ""
            lines = [f"- [{x['category']}] {x['lesson']}" for x in self._lessons]
        return "\nLearned rules & past corrections (strictly follow these):\n" + "\n".join(lines) + "\n"


_DEFAULT_FACTS: dict[str, str] = {
    "user_name": "Prabir Kumar Pattanayak",
    "gmail": "prabirkupattanayak@gmail.com",
    "chrome_profile": "Profile 2 (Prabir)",
    "github": "https://github.com/Prabirprojects",
    "portfolio": "https://prabirprojects.github.io",
    "browser_brave_sites": "youtube.com, music.youtube.com, jiohotstar (hotstar.com)",
    "browser_default": "Chrome (Profile 2) for everything else",
    "preferred_domains": "Manual Test Engineer (fresher), QA, Python, AI/ML",
}


class UserMemory:
    """Persistent key-value facts about the user (user_memory.json, local & gitignored)."""

    def __init__(self, path: Path = FACTS_FILE) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._facts: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._facts = {
                        str(k).strip()[:60]: str(v).strip()[:400]
                        for k, v in raw.items()
                        if str(k).strip() and str(v).strip()
                    }
                    return
            except Exception:
                pass
        self._facts = dict(_DEFAULT_FACTS)
        self._save_locked()

    def _save_locked(self) -> None:
        try:
            self.path.write_text(
                json.dumps(self._facts, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    def remember(self, key: str, value: str) -> dict[str, object]:
        k = (key or "").strip().lower().replace(" ", "_")[:60]
        v = (value or "").strip()[:400]
        if not k or not v:
            return {"status": "error", "error": "Both key and value are required."}
        with self._lock:
            if k not in self._facts and len(self._facts) >= MAX_FACTS:
                oldest = next(iter(self._facts))
                del self._facts[oldest]
            self._facts[k] = v
            self._save_locked()
            return {"status": "saved", "key": k, "value": v, "total": len(self._facts)}

    def recall(self, query: str = "") -> dict[str, object]:
        q = (query or "").strip().lower()
        with self._lock:
            if not q:
                return {"status": "ok", "facts": dict(self._facts)}
            hits = {
                k: v for k, v in self._facts.items()
                if q in k.lower() or q in v.lower()
            }
            return {"status": "ok", "query": q, "matches": hits}

    def forget(self, key: str) -> dict[str, object]:
        k = (key or "").strip().lower().replace(" ", "_")
        with self._lock:
            removed = self._facts.pop(k, None)
            if removed is not None:
                self._save_locked()
                return {"status": "ok", "removed": k}
            return {"status": "not_found", "key": k}

    def format_for_prompt(self) -> str:
        with self._lock:
            if not self._facts:
                return ""
            lines = [f"- {k}: {v}" for k, v in self._facts.items()]
        return "\nStored facts about the user (always remember and use these):\n" + "\n".join(lines) + "\n"


class RecentSessionLog:
    """Tiny rolling transcript of the last session so Jarvis keeps context across restarts."""

    def __init__(self, path: Path = RECENT_FILE) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._lines: list[str] = []
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                raw = self.path.read_text(encoding="utf-8").splitlines()
                self._lines = [ln.strip() for ln in raw if ln.strip()][-MAX_RECENT_LINES:]
            except Exception:
                self._lines = []

    def append(self, speaker: str, text: str) -> None:
        cleaned = " ".join((text or "").strip().split())
        if not cleaned:
            return
        entry = f"{speaker}: {cleaned[:240]}"
        with self._lock:
            self._lines.append(entry)
            if len(self._lines) > MAX_RECENT_LINES:
                self._lines = self._lines[-MAX_RECENT_LINES:]
            try:
                self.path.write_text("\n".join(self._lines) + "\n", encoding="utf-8")
            except Exception:
                pass

    def format_for_prompt(self) -> str:
        with self._lock:
            if not self._lines:
                return ""
            tail = self._lines[-12:]
        return "\nRecent conversation context from prior session:\n" + "\n".join(tail) + "\n"
