# Cloud Voice Computer-Use Assistant (Skydive-Style, Zero UI)

A tiny, headless Windows daemon that streams your microphone and live screen directly to **Google Gemini Live API** in the cloud — **zero local AI models, zero browser/Electron frontend, minimal RAM & disk**.

## What it does (just like OpenAI Skydive)
- **Glowing Gemini floating bar** ([overlay.py](overlay.py)) — tiny always-on-top indicator pill above the taskbar (built-in `tkinter`, zero Electron/browser bloat). Pulses blue/violet while listening, bright magenta while speaking, cyan while acting, and amber when paused. Click `"Ask Jarvis anything..."` to type commands or questions directly, drag anywhere, pause/close from the pill, and view answers or `show_on_screen` text in the floating card above it.
- **Smart browser routing** — `youtube.com`, `music.youtube.com`, and `jiohotstar` (`hotstar.com`) always open in **Brave**; **everything else** (`naukri.com`, Google, Gmail, etc.) always opens in **Chrome** (`DEFAULT_BROWSER=chrome`).
- **Always-on voice with barge-in** — talk naturally and interrupt or steer mid-task.
- **Live screen streaming** — sends compressed JPEG frames (≤ 1 FPS, skips unchanged frames to save bandwidth & quota) plus an instant fresh frame after every action.
- **Full laptop control** — click, double-click, right-click, drag, scroll, Unicode-safe typing, hotkeys, app/URL launching, window switching, clipboard, and PowerShell commands.
- **Instant safety controls**:
  - **Move your mouse** → immediately pauses AI control and gives you back control.
  - **Double-tap `Escape`** anywhere → pause / resume.
  - **`Ctrl + Alt + Q`** anywhere → cleanly quit.
  - **Destructive commands** (recursive delete, format, shutdown, `git reset --hard`, `Shift+Delete`, etc.) require your explicit verbal confirmation first.

## Setup (takes 1 minute)
1. Get a Gemini API key from https://aistudio.google.com/apikey
2. Copy `.env.example` to `.env` and paste your key:
   ```
   GEMINI_API_KEY=your_real_key_here
   ```
3. **One-time wake setup (recommended):**
   Run `powershell -ExecutionPolicy Bypass -File install_hotkey.ps1` once.
   From then on, **Jarvis** stays armed at Windows login (zero UI, zero local AI models, zero API usage while quiet):
   - **Press `Ctrl + Alt + Enter`** anywhere → toggle Jarvis **ON** (double high beep) / **OFF** (low beep).
   - **Double-clap** near your mic → wakes Jarvis instantly (0 API calls; set `CLAP_COUNT=1` in `.env` for a single clap).
   - **Say *"Hey Jarvis"*** → wakes Jarvis via fast cloud check (`gemini-3.1-flash-lite`).
   - **Say *"go to sleep"*** / *"bye Jarvis"* → puts Jarvis right back to sleep (wake triggers stay armed).
   - **Double-tap `Escape`** anywhere → pause / resume while Jarvis is running.
   - **`Ctrl + Alt + Q`** → stop Jarvis immediately (wake triggers stay armed).
   - To remove auto-start later: run `powershell -ExecutionPolicy Bypass -File uninstall_hotkey.ps1`.
4. **Or launch manually:**
   - **With minimal console log**: double-click [start.bat](start.bat) (or `.venv\Scripts\python.exe main.py`)
   - **100% invisible background daemon**: double-click [run_hidden.vbs](run_hidden.vbs) (`Ctrl+Alt+Q` to exit)

## Useful options
- **Using laptop speakers (no headphones)?** Run `start.bat --half-duplex` (or set `HALF_DUPLEX=true` in `.env`) to stop the AI from hearing its own voice.
- **Pick a specific mic/speaker:** `.venv\Scripts\python.exe main.py --list-audio`, then set `MIC_DEVICE` / `SPEAKER_DEVICE` in `.env`.
- **Voice-only (no screen share):** `start.bat --no-screen`
- **Switch model:** `start.bat --model gemini-4-live` (or edit `GEMINI_LIVE_MODEL` in `.env`).
