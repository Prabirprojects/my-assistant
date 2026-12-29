# Jarvis — Cloud-Based Voice & Screen AI Desktop Assistant (Windows)

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![CI](https://github.com/Prabirprojects/my-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/Prabirprojects/my-assistant/actions/workflows/ci.yml)
[![Gemini Live API](https://img.shields.io/badge/Gemini%20Live-API-4285F4?logo=google&logoColor=white)](https://ai.google.dev/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Agensi Skill](https://img.shields.io/badge/Agensi-Jarvis%20Desktop%20Companion-7C3AED)](https://www.agensi.io/skills/jarvis-desktop-companion)
[![Footprint](https://img.shields.io/badge/Local%20AI%20Models-Zero-8A2BE2)](#architecture)

A lightweight, **Skydive-style real-time voice and computer-use assistant** for Windows powered entirely by the **Google Gemini Live API** in the cloud — **zero local LLMs, zero Electron/browser bloat (~57 MB venv, ~32 MB idle wake daemon)**.

Talk naturally, interrupt mid-task, type into a sleek **glowing Gemini floating bar**, double-clap, or say **"Hey Jarvis"** to control your laptop end-to-end.

---

## Key Features

- **Real-time voice with barge-in (`audio.py`)** — 16 kHz PCM16 mic streaming and 24 kHz audio playback with instant flush on interruption plus speaker-safe `HALF_DUPLEX` mode.
- **Live screen understanding (`screen.py`)** — streams compressed JPEG frames (≤ 1 FPS) with fast thumbnail diffing and `MEDIA_RESOLUTION_HIGH` for crisp coordinate accuracy on HiDPI displays.
- **3 always-ready wake triggers (`hotkey_daemon.py`)** — runs detached from any IDE at ~32 MB idle RAM and auto-starts on Windows login:
  - **`Ctrl + Alt + Enter`** — toggle Jarvis ON / OFF anywhere in Windows
  - **Double-clap** — sharp-transient DSP detector (0 API calls; set `CLAP_COUNT=1` for single clap)
  - **"Hey Jarvis"** — local energy VAD + cloud `gemini-3.1-flash-lite` wake check (0 calls during silence)
- **Glowing Gemini floating pill bar (`overlay.py`)** — built with Python's native `tkinter` (DPI-aware, draggable, zero extra installs):
  - Animated blue → purple → pink gradient border showing live state (*listening / speaking / acting / paused*)
  - Interactive `"Ask Jarvis anything..."` bar for typed commands/questions
  - On-demand floating card (`show_on_screen`) with `Copy` & `×` buttons (never pops up on casual voice replies unless asked)
- **Configurable browser routing (`tools.py`)** — routes websites to your preferred `DEFAULT_BROWSER` (`chrome`, `brave`, `edge`, `firefox`, or `system`) with automatic fallback if a browser isn't installed, plus optional `BRAVE_SITES` (comma-separated domains that always open in Brave) and `CHROME_PROFILE` support.
- **33 Desktop, Media, Memory & Windows UI Automation tools (`tools.py`)**:
  - Pixel-perfect clicking via built-in **Windows UI Automation** (`whatsapp_call`, `click_ui_element`)
  - Instant Win32 window control (`control_window` — minimize, maximize, restore, focus, close by title or `.exe`, including `"current"`)
  - Desktop-first app launcher (restores already-running windows first, then Start Menu `.lnk`, Microsoft Store/UWP via `Get-StartApps`, protocols, aliases)
  - Smooth cursor gliding, click impact ripples, and **Guide Mode** (`highlight_area` / `clear_annotations`)
  - `web_search` and `media_control` (play/pause, volume, mute, next/prev, fullscreen)
  - Closed-loop `screen_changed` verification, incremental scrolling (`scroll_screen`), and anti-loop guard (`loop_blocked`)
  - `type_text` & `press_keys` with **`expected_window` safety guard** so text never lands in the wrong app
  - Optional recruiter research & Gmail outreach (`find_recruiter_emails`, `open_gmail_compose`, `draft_cold_emails`, `send_outreach_batch`) — public pages only, explicit confirmation required, 25/batch cap
  - Mouse control, Unicode-safe typing, clipboard, PowerShell `run_shell`, `go_to_sleep`
- **3-layer persistent local memory (`memory.py`)** — stores facts (`user_memory.json`), learned self-corrections (`lessons.json`), and rolling session context (`recent_memory.txt`), all local and gitignored.
- **Automatic quota & availability failover (`assistant.py`)** — seamlessly rolls over across `gemini-live-1`, `gemini-4-live`, `gemini-3.8-live`, `gemini-3.1-flash-live-preview`, and `gemini-2.5-flash-native-audio-latest` with backoff protection.
- **Skydive-style safety (`safety.py`)** — moving your mouse pauses control immediately; double-tap `Escape` pauses/resumes; `Ctrl + Alt + Q` quits; destructive PowerShell commands and hotkeys require explicit verbal confirmation.

---

## Architecture

```mermaid
flowchart LR
    U["User (Voice / Clap / Hotkey / Text)"] --> WD["hotkey_daemon.py (~32 MB idle)"]
    WD -->|"Ctrl+Alt+Enter / Double-Clap / Hey Jarvis"| M["main.py / assistant.py"]
    M -->|"16 kHz PCM + 1 FPS JPEG"| GL["Gemini Live API (Cloud)"]
    GL -->|"24 kHz Audio + Tool Calls"| M
    M --> T["tools.py (33 Windows + UIA Tools)"]
    M --> OV["overlay.py (Glowing Gemini Bar)"]
    M --> MEM["memory.py (Local Memory Files)"]
    T --> WIN["Windows Desktop (Apps, Browsers, UIA)"]
```

---

## Quick Start

### 1. Clone & install
```powershell
git clone https://github.com/Prabirprojects/my-assistant.git
cd my-assistant
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```
*(Or use `python -m venv .venv` and `pip install -r requirements.txt`.)*

### 2. Configure `.env`
Copy `.env.example` to `.env` and add your free key from [Google AI Studio](https://aistudio.google.com/apikey):
```env
GEMINI_API_KEY=your_gemini_api_key_here
DEFAULT_BROWSER=chrome
# Optional: comma-separated domains that always open in Brave
BRAVE_SITES=
# Optional: Chrome profile folder (e.g. Default or Profile 2) and Gmail account
CHROME_PROFILE=
GMAIL_ADDRESS=
HALF_DUPLEX=true
OVERLAY_ENABLED=true
```
Verify your local setup before starting:
```powershell
.venv\Scripts\python.exe main.py --check
```

### 3. Enable auto-start wake daemon (recommended)
```powershell
powershell -ExecutionPolicy Bypass -File install_hotkey.ps1
```
Now Jarvis arms silently on every Windows reboot (~32 MB idle RAM, zero API calls while sleeping).

Or run manually:
- **With console transcripts:** `start.bat`
- **Invisible background mode:** `run_hidden.vbs`
- **Without floating bar:** `start.bat --no-overlay`
- **Run diagnostics:** `.venv\Scripts\python.exe main.py --check`
- **List audio devices:** `.venv\Scripts\python.exe main.py --list-audio`

---

## Troubleshooting

| Issue | Fix |
|---|---|
| Jarvis hears its own voice / loops | Set `HALF_DUPLEX=true` in `.env` (or wear headphones) |
| Missing microphone / silent input | Enable desktop mic access in *Windows Settings → Privacy & security → Microphone* and run `main.py --check` |
| API quota / model unavailable | Jarvis auto-fails over across live models; set `GEMINI_LIVE_MODEL` in `.env` if needed |
| `open_gmail_compose` opens wrong account | Set `GMAIL_ADDRESS` and `CHROME_PROFILE` in `.env` |
| Floating bar doesn't fit or isn't wanted | Run `start.bat --no-overlay` or set `OVERLAY_ENABLED=false` |
| Privacy & local data | `.env`, `user_memory.json`, `lessons.json`, `recent_memory.txt`, `outreach_*.csv`, and `*.log` stay strictly local (gitignored) |

---

## Controls

| Action | Trigger |
|---|---|
| Wake / Sleep Jarvis | **`Ctrl + Alt + Enter`**, **double-clap**, ***"Hey Jarvis"***, or say ***"go to sleep"*** |
| Pause / Resume | **Double-tap `Escape`** or click `⏸` on the pill bar |
| Take back control | Move your physical mouse |
| Hard stop Jarvis | **`Ctrl + Alt + Q`** (wake daemon stays armed) |
| Disable auto-start | `powershell -ExecutionPolicy Bypass -File uninstall_hotkey.ps1` |

---

## License

Also available as a live skill on [Agensi](https://www.agensi.io/skills/jarvis-desktop-companion).

Released under the [MIT License](LICENSE). Built by [Prabir kumar Pattanayak](https://github.com/Prabirprojects).
