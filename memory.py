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
MAX_LESSONS = 50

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
