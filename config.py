"""Lightweight runtime configuration loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _opt_int_env(name: str) -> int | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _csv_domains_env(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "")
    domains: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
        if cleaned and cleaned not in domains:
            domains.append(cleaned)
    return tuple(domains)


@dataclass(frozen=True)
class Config:
    api_key: str
    model: str
    voice_name: str
    # Screen streaming
    screen_enabled: bool
    screen_fps: float
    screen_max_width: int
    screen_jpeg_quality: int
    screen_monitor: int
    screen_skip_unchanged: bool
    # Audio
    mic_sample_rate: int = 16000
    speaker_sample_rate: int = 24000
    mic_chunk_frames: int = 512  # ~32ms at 16kHz (low latency)
    half_duplex: bool = False
    mic_device: int | None = None
    speaker_device: int | None = None
    # Low-latency Live API tuning (empty thinking_level = fastest server default)
    thinking_level: str = ""
    vad_silence_ms: int = 220
    vad_prefix_ms: int = 80
    media_resolution: str = "HIGH"
    # Preferred default browser for general websites: chrome, brave, edge, firefox, or system
    default_browser: str = "chrome"
    # Optional comma-separated domains (e.g. "youtube.com,youtu.be") that always route to Brave
    brave_sites: tuple[str, ...] = ()
    # Optional Chrome profile directory for browsing & Gmail (e.g. "Default" or "Profile 2")
    chrome_profile: str = ""
    # Optional Gmail address used by open_gmail_compose and SMTP outreach
    gmail_address: str = ""
    # Floating glowing Gemini indicator bar (built-in tkinter, zero extra deps)
    overlay_enabled: bool = True
    # Safety & UX
    mouse_takeover_px: int = 45
    mouse_takeover_enabled: bool = True
    allow_shell_commands: bool = True
    quiet_mode: bool = False

    @classmethod
    def from_env(
        cls,
        *,
        no_screen: bool = False,
        half_duplex_override: bool | None = None,
        model_override: str | None = None,
        quiet_override: bool | None = None,
        no_overlay: bool = False,
    ) -> "Config":
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        screen_fps = max(0.2, min(1.0, _float_env("SCREEN_FPS", 1.0)))
        return cls(
            api_key=api_key,
            model=(model_override or os.getenv("GEMINI_LIVE_MODEL", "gemini-live-1")).strip(),
            voice_name=os.getenv("VOICE_NAME", "Aoede").strip(),
            screen_enabled=not no_screen,
            screen_fps=screen_fps,
            screen_max_width=max(640, min(1920, _int_env("SCREEN_MAX_WIDTH", 1280))),
            screen_jpeg_quality=max(30, min(90, _int_env("SCREEN_JPEG_QUALITY", 72))),
            screen_monitor=max(0, _int_env("SCREEN_MONITOR", 1)),
            screen_skip_unchanged=_bool_env("SCREEN_SKIP_UNCHANGED", True),
            half_duplex=(
                half_duplex_override
                if half_duplex_override is not None
                else _bool_env("HALF_DUPLEX", False)
            ),
            mic_device=_opt_int_env("MIC_DEVICE"),
            speaker_device=_opt_int_env("SPEAKER_DEVICE"),
            thinking_level=os.getenv("THINKING_LEVEL", "").strip().upper(),
            vad_silence_ms=max(120, min(1000, _int_env("VAD_SILENCE_MS", 220))),
            vad_prefix_ms=max(20, min(400, _int_env("VAD_PREFIX_MS", 80))),
            media_resolution=os.getenv("MEDIA_RESOLUTION", "HIGH").strip().upper(),
            default_browser=os.getenv("DEFAULT_BROWSER", "chrome").strip().lower() or "chrome",
            brave_sites=_csv_domains_env("BRAVE_SITES"),
            chrome_profile=os.getenv("CHROME_PROFILE", "").strip(),
            gmail_address=os.getenv("GMAIL_ADDRESS", "").strip(),
            overlay_enabled=(False if no_overlay else _bool_env("OVERLAY_ENABLED", True)),
            mouse_takeover_px=max(15, _int_env("MOUSE_TAKEOVER_PX", 45)),
            mouse_takeover_enabled=_bool_env("MOUSE_TAKEOVER_ENABLED", True),
            allow_shell_commands=_bool_env("ALLOW_SHELL_COMMANDS", True),
            quiet_mode=(
                quiet_override
                if quiet_override is not None
                else _bool_env("QUIET_MODE", False)
            ),
        )
