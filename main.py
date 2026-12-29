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
    parser.add_argument("--check", action="store_true", help="Run a quick local setup diagnostic and exit.")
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


def _run_diagnostics(config: Config) -> int:
    import os
    import sounddevice as sd
    from tools import _find_browser_exe, build_tool_declarations

    ok = True
    print("Jarvis Setup Check")
    print("-" * 40)
    print(f"[OK] Python          : {sys.version.split()[0]}")
    if config.api_key and config.api_key != "your_gemini_api_key_here":
        print(f"[OK] GEMINI_API_KEY  : configured (len={len(config.api_key)})")
    else:
        print("[FAIL] GEMINI_API_KEY: missing (copy .env.example to .env and add key)")
        ok = False

    try:
        devs = sd.query_devices()
        in_count = sum(1 for d in devs if d.get("max_input_channels", 0) > 0)
        out_count = sum(1 for d in devs if d.get("max_output_channels", 0) > 0)
        if in_count and out_count:
            print(f"[OK] Audio devices   : {in_count} input, {out_count} output")
        else:
            print(f"[WARN] Audio devices : {in_count} input, {out_count} output")
            if not in_count:
                ok = False
    except Exception as exc:
        print(f"[FAIL] Audio devices : {exc}")
        ok = False

    try:
        import tkinter  # noqa: F401
        print("[OK] Overlay (tk)    : available")
    except Exception as exc:
        print(f"[WARN] Overlay (tk)  : unavailable ({exc}) — use --no-overlay")

    installed = [b for b in ("chrome", "brave", "edge", "firefox") if _find_browser_exe(b)]
    print(f"[OK] Browsers found  : {', '.join(installed) if installed else 'system default only'}")
    print(f"[OK] Default browser : {config.default_browser}" + (f" (Brave sites: {', '.join(config.brave_sites)})" if config.brave_sites else ""))
    if config.chrome_profile:
        prof_path = os.path.expandvars(rf"%LocalAppData%\Google\Chrome\User Data\{config.chrome_profile}")
        if os.path.isdir(prof_path):
            print(f"[OK] Chrome profile  : {config.chrome_profile} found")
        else:
            print(f"[WARN] Chrome profile: '{config.chrome_profile}' not found in Chrome User Data")

    print(f"[OK] Live model      : {config.model} (voice: {config.voice_name})")
    print(f"[OK] Tools registered: {len(build_tool_declarations(allow_shell=config.allow_shell_commands))}")
    print("-" * 40)
    print("Ready." if ok else "Fix [FAIL] items above before launching.")
    return 0 if ok else 1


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
    if args.check:
        return _run_diagnostics(config)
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
