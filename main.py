"""Headless CLI entrypoint for the cloud-based Skydive-style voice assistant."""

from __future__ import annotations

import argparse
import asyncio
import sys

from audio import list_audio_devices
from config import Config
from safety import enable_dpi_awareness


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Headless cloud-based voice computer-use assistant (zero local AI models, zero UI)."
    )
    parser.add_argument("--list-audio", action="store_true", help="List mic/speaker device indices and exit.")
    parser.add_argument("--no-screen", action="store_true", help="Disable live screen streaming (voice-only).")
    parser.add_argument(
        "--half-duplex",
        action="store_true",
        help="Enable speaker-safe mic gating (use if not wearing headphones).",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress live transcript logs.")
    parser.add_argument("--no-overlay", action="store_true", help="Disable floating glowing Gemini bar.")
    parser.add_argument("--model", type=str, default=None, help="Override GEMINI_LIVE_MODEL.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.list_audio:
        print(list_audio_devices())
        return 0

    enable_dpi_awareness()

    config = Config.from_env(
        no_screen=args.no_screen,
        half_duplex_override=True if args.half_duplex else None,
        model_override=args.model,
        quiet_override=True if args.quiet else None,
        no_overlay=args.no_overlay,
    )
    if not config.api_key or config.api_key == "your_gemini_api_key_here":
        print(
            "Missing GEMINI_API_KEY.\n"
            "1. Copy .env.example to .env\n"
            "2. Get a key at https://aistudio.google.com/apikey\n"
            "3. Paste it as GEMINI_API_KEY=... in .env\n"
            "4. Run start.bat (or .venv\\Scripts\\python.exe main.py)",
            file=sys.stderr,
        )
        return 1

    from assistant import SkydiveAssistant

    assistant = SkydiveAssistant(config)
    try:
        asyncio.run(assistant.run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
