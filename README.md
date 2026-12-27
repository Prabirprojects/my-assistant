# Jarvis — Cloud-Based Voice & Screen AI Desktop Assistant (Windows)

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Gemini Live API](https://img.shields.io/badge/Gemini%20Live-API-4285F4?logo=google&logoColor=white)](https://ai.google.dev/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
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
- **Smart browser routing (`tools.py`)** — deterministic per-site router:
  - `youtube.com`, `music.youtube.com`, `jiohotstar` (`hotstar.com`) → **Brave**
  - Everything else (`naukri.com`, Google, Gmail, GitHub, etc.) → **Chrome**
- **23 Desktop & Windows UI Automation tools (`tools.py`)**:
  - Pixel-perfect clicking via built-in **Windows UI Automation** (`whatsapp_call`, `click_ui_element`)
  - Instant Win32 window control (`control_window` — minimize, maximize, restore, focus, close by title or `.exe`)
  - Smart app launcher (restores already-running minimized windows first, then Start Menu `.lnk`, protocols, aliases)
  - `web_search` for Google, YouTube, YouTube Music, and Naukri fresher jobs
  - `type_text` & `press_keys` with **`expected_window` safety guard** so text never lands in the wrong app
  - Mouse control, Unicode-safe typing, clipboard, PowerShell `run_shell`, `go_to_sleep`
- **Persistent self-correction memory (`memory.py`)** — learns rules from corrections in `lessons.json` (up to 50 concise rules reloaded on every start).
- **Automatic quota failover (`assistant.py`)** — seamlessly rolls over across `gemini-4-live`, `gemini-live-1`, `gemini-3.8-live`, `gemini-3.1-flash-live-preview`, and `gemini-2.5-flash-native-audio-latest`.
- **Skydive-style safety (`safety.py`)** — moving your mouse pauses control immediately; double-tap `Escape` pauses/resumes; `Ctrl + Alt + Q` quits; destructive PowerShell commands and hotkeys require explicit verbal confirmation.

---

## Architecture

```mermaid
flowchart LR
    U["User (Voice / Clap / Hotkey / Text)"] --> WD["hotkey_daemon.py (~32 MB idle)"]
    WD -->|"Ctrl+Alt+Enter / Double-Clap / Hey Jarvis"| M["main.py / assistant.py"]
    M -->|"16 kHz PCM + 1 FPS JPEG"| GL["Gemini Live API (Cloud)"]
    GL -->|"24 kHz Audio + Tool Calls"| M
    M --> T["tools.py (23 Windows + UIA Tools)"]
    M --> OV["overlay.py (Glowing Gemini Bar)"]
    M --> MEM["memory.py (lessons.json)"]
    T --> WIN["Windows Desktop (Apps, Brave, Chrome, WhatsApp)"]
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
HALF_DUPLEX=true
OVERLAY_ENABLED=true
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
- **List audio devices:** `.venv\Scripts\python.exe main.py --list-audio`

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

Released under the [MIT License](LICENSE). Built by [Prabir kumar Pattanayak](https://github.com/Prabirprojects).
