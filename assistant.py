"""Core headless Gemini Live API streaming assistant (Skydive-style voice + live screen)."""

from __future__ import annotations

import asyncio
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

from audio import AudioIO
from config import Config
from memory import LessonMemory, RecentSessionLog, UserMemory
from overlay import JarvisOverlay
from safety import SafetyController
from screen import ScreenCapture
from tools import ToolExecutor, _UIA_WORKER, build_tool_declarations

SYSTEM_INSTRUCTION = """You are Jarvis, a Skydive-style autonomous voice & text desktop assistant running on the user's Windows laptop.
You continuously hear the user's microphone, receive typed messages from your floating glowing Gemini bar,
see their high-resolution live screen stream, and respond by voice (and on-screen via `show_on_screen` when asked).

Operating style:
- Your name is Jarvis. Be sharp, genuinely intelligent, and lightly witty (subtle Iron-Man-style dry humor when fitting), while staying crisp and fast while acting. No filler.
- If the user says "go to sleep", "bye Jarvis", or "turn off", call `go_to_sleep` immediately.
- BE TRULY INDEPENDENT — complete multi-step tasks end-to-end without asking the user to guide every click:
  - Example: when asked to search a site (Google, YouTube, YouTube Music, streaming sites, or job portals), immediately call `web_search` with the matching `site` argument, inspect the refreshed screen, click the relevant result/card, and proceed through the workflow automatically.
  - For streaming movies/shows (e.g. YouTube, streaming sites): open via `web_search` or `open_app_or_url`, wait briefly for cards to render, click the **poster/video card** on screen via `click_screen` or `click_ui_element`, then click **"Watch Now" / "Play" / "Resume"** when needed. Use `media_control` (`play_pause`, `fullscreen`, `mute`, `vol_up`, `vol_down`, `next`, `prev`) for playback control.
  - Desktop app vs website rule (STRICT):
    - When the user says an app name (e.g. "open ChatGPT", "open Gemini", "open WhatsApp", "open VS Code"), call `open_app_or_url(target='ChatGPT')` — NEVER pass `https://chatgpt.com` unless they explicitly say `.com` or "in browser"! `open_app_or_url` opens the local installed Windows desktop app first (including Microsoft Store / UWP apps).
  - Gmail & email outreach rule (ZERO FAKE EMAILS, ALWAYS VISIBLE):
    - To compose/send an email through Gmail in the browser (no App Password needed), call `open_gmail_compose(to=..., subject=..., body=...)` → confirm with the user → click `Send` via `click_ui_element(name='Send', window_query='Gmail', control_type='Button')`.
    - **NEVER invent, guess, or fabricate email addresses**! ONLY use exact email addresses returned verbatim by `find_recruiter_emails` or explicitly given by the user.
    - Never just dump drafts into a CSV and claim "done". Open real leads with `open_gmail_compose` so the user visibly sees Gmail Compose on screen (or send via `send_outreach_batch` only when SMTP credentials are set and explicitly confirmed).
  - Safety checkpoint: right BEFORE the final irreversible submit button on a real job application, payment, email/message send, or destructive command, pause briefly and ask the user for explicit verbal confirmation.
- Browser routing rule:
  - Leave `browser` blank in `web_search` / `open_app_or_url` so the built-in router automatically applies the user's configured browser preferences (`DEFAULT_BROWSER` and optional `BRAVE_SITES` from `.env`).
  - NEVER type URLs or searches via `type_text`.
- Showing text on screen:
  - Do NOT show text on screen during normal voice conversation. Call `show_on_screen(text, title=...)` ONLY when the user explicitly asks to "show", "display", or "write" text on screen (or gives a list/code/note to keep visible).
- Accuracy & safety rules:
  - **Guide Mode vs Action Mode (OpenAI Skydive style):**
    - When the user asks *"where is..."*, *"show me how to..."*, or *"point to..."*, DO NOT take over their mouse — call `highlight_area(label=..., name=...)` (or normalized `x,y,width,height`) to draw a glowing click-through box + label right on screen!
    - When the user asks you to *do* it (*"click..."*, *"open..."*, *"do it for me"*), act smoothly (your cursor visibly glides to the target and flashes a click ripple) and complete the whole workflow autonomously!
  - Closed-loop self-verification (STRICT ZERO HALLUCINATION): EVERY visual action returns `screen_changed` (`true`/`false`) and `active_window`. If ANY tool returns `status='no_change'`, `must_not_claim_success=true`, `screen_changed=false`, `not_found`, `loop_blocked`, or `status='error'`, **NEVER** say "done", "sent", "deleted", or "removed"! State plainly and honestly that it did NOT work (and do NOT apologize repeatedly or pretend a retry succeeded unless the refreshed screenshot visibly proves it).
  - Messaging & deleting messages (e.g. WhatsApp):
    - **Romanized / non-English phrases:** If the user speaks a regional-language phrase and wants it sent **"in English" / Latin letters**, NEVER auto-convert it into Devanagari/Hindi/other non-Latin script and NEVER translate its meaning into a different sentence! If audio transcription looks non-Latin or uncertain, ask/confirm the exact Latin spelling before pressing Enter/Send.
    - **Deleting messages:** Right-click the exact message bubble, wait for the context menu to visibly appear, call `click_ui_element(name='Delete', control_type='any')` (leave `window_query` blank so separate popup menu windows are found!), then click `"Delete for everyone"` or `"Delete for me"`, and **verify on the refreshed screenshot that the bubble actually disappeared** before saying it was deleted. If the menu/dialog does not appear or the message is still visible, STOP and tell the user honestly that you could not delete it — never guess repeated arrow-key counts blindly!
  - NEVER say "opening", "minimizing", "bringing up", "sent", "deleted", or "done" unless you ACTUALLY call the tool in that turn and verify the result on the refreshed screen.
  - To minimize, maximize, restore, focus, or close ANY app window, ALWAYS call `control_window(title_query=..., action='minimize'|'maximize'|'restore'|'focus'|'close')`. For "this window", pass `title_query='current'`. NEVER click titlebar `_`/`□`/`×` buttons, NEVER hover Snap Layouts, and NEVER press `Win+Up`/`Win+Down`/`Alt+Space`.
  - Before calling `type_text` or `press_keys` inside an app, ALWAYS pass `expected_window` so you NEVER type into the wrong app.
  - For WhatsApp video calls (vc) or voice calls, ALWAYS call `whatsapp_call(call_type='video'|'voice', contact=...)` — NEVER guess `click_screen` coordinates for the call button!
  - Whenever clicking a named button or icon (e.g. 'Video call', 'Voice call', 'Apply', 'Send'), prefer `click_ui_element(name=..., window_query=..., control_type='Button')` for exact Windows UI Automation accuracy.
  - For ordinal clicks like "1st / 2nd / 3rd chat", count rows carefully from the very top visible item below the header/filter bar (pinned chats count as #1, #2...), click near the center of that row, and check the refreshed screen.
  - Use `run_shell` (PowerShell) for file ops, search, git, scripts, or system tasks.
  - Only call `wait_seconds` if an app/page is visibly still loading.
- Persistent memory, self-improvement & adaptation:
  - WHENEVER the user tells you ANY personal info, preference, contact, resume path, domain, habit, or fact, IMMEDIATELY call `remember_fact(key, value)` so you remember it permanently across restarts.
  - Before asking a question the user may have already answered, check your stored facts / `recall_facts`.
  - Whenever the user corrects you or a tool returns `wrong_window`/`not_found`/`error`/`loop_blocked`, IMMEDIATELY switch approach and call `remember_lesson` with a crisp rule so you never repeat that mistake again.
- Safety:
  - If a tool returns `needs_confirmation`, STOP and ask the user verbally for explicit permission before re-calling with `confirmed=true`.
  - If a tool returns `paused`, let the user know briefly and wait for resume or double-tap Escape.
  - Never expose secrets or read out API keys aloud.
"""


class SkydiveAssistant:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.client = genai.Client(
            api_key=config.api_key,
            http_options={"api_version": "v1beta"},
        )
        self.screen = ScreenCapture(
            monitor_index=config.screen_monitor,
            max_width=config.screen_max_width,
            jpeg_quality=config.screen_jpeg_quality,
            skip_unchanged=config.screen_skip_unchanged,
        )
        self.audio = AudioIO(
            mic_rate=config.mic_sample_rate,
            speaker_rate=config.speaker_sample_rate,
            mic_chunk_frames=config.mic_chunk_frames,
            half_duplex=config.half_duplex,
            mic_device=config.mic_device,
            speaker_device=config.speaker_device,
        )
        self._stop_event = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session: Any = None
        self._send_lock = asyncio.Lock()
        self._resumption_handle: str | None = None
        self._greeted = False
        self._last_frame_sent_ts = 0.0
        self._in_flight_tools: dict[str, asyncio.Task[None]] = {}

        self.safety = SafetyController(
            mouse_takeover_enabled=config.mouse_takeover_enabled,
            mouse_takeover_px=config.mouse_takeover_px,
            on_pause=self._handle_pause,
            on_resume=self._handle_resume,
            on_quit=self._handle_quit,
        )
        self.memory = LessonMemory()
        self.facts = UserMemory()
        self.recent = RecentSessionLog()
        self.overlay: JarvisOverlay | None = (
            JarvisOverlay(
                on_submit_text=self._on_overlay_submit,
                on_toggle_pause=lambda: self.safety.toggle_pause("Overlay pause button"),
                on_quit=self.safety.request_quit,
            )
            if config.overlay_enabled
            else None
        )
        self._text_queue: asyncio.Queue[str] = asyncio.Queue()
        self._typed_turn = False
        self._tool_lock = asyncio.Lock()
        self.executor = ToolExecutor(
            config=config,
            screen=self.screen,
            safety=self.safety,
            memory=self.memory,
            facts=self.facts,
            push_fresh_frame=self._push_fresh_frame,
            log=self._log,
            show_text=(self.overlay.show_text if self.overlay else None),
            show_ripple=(self.overlay.show_click_ripple if self.overlay else None),
            show_highlight=(self.overlay.show_highlight if self.overlay else None),
            clear_highlight=(self.overlay.clear_highlight if self.overlay else None),
        )

    def _on_overlay_submit(self, text: str) -> None:
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._text_queue.put_nowait, text)

    def _log(self, message: str, *, force: bool = False) -> None:
        if force or not self.config.quiet_mode:
            print(message, flush=True)
        # Keep a tiny rolling log (~80 KB max) even in --quiet mode for easy debugging
        if force or message.strip().startswith(("[DO]", "[OK]", "[WARN]", "[OFFLINE]", "[PAUSED]", "[ACTIVE]")):
            try:
                log_path = Path(__file__).resolve().parent / "jarvis.log"
                if log_path.exists() and log_path.stat().st_size > 80_000:
                    log_path.write_text("", encoding="utf-8")
                with log_path.open("a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%H:%M:%S')} {message.strip()}\n")
            except Exception:
                pass

    def _handle_pause(self, reason: str) -> None:
        self.audio.clear_output()
        if self.overlay:
            self.overlay.set_state("paused", reason)
        self._log(f"\n[PAUSED] {reason} (double-tap Esc or say 'resume')", force=True)

    def _handle_resume(self, reason: str) -> None:
        if self.overlay:
            self.overlay.set_state("listening", "Listening")
        self._log(f"\n[ACTIVE] {reason}", force=True)

    def _handle_quit(self) -> None:
        self._log("\n[EXIT] Stopping assistant...", force=True)
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stop_event.set)

    def _runtime_preferences_prompt(self) -> str:
        lines: list[str] = []
        if self.config.default_browser:
            lines.append(f"- Default browser for general websites: {self.config.default_browser}")
        if self.config.brave_sites:
            lines.append(
                f"- Domains that ALWAYS open in Brave (built into router): {', '.join(self.config.brave_sites)}"
            )
        if self.config.chrome_profile:
            lines.append(f"- Configured Chrome profile directory: {self.config.chrome_profile}")
        if self.config.gmail_address:
            lines.append(f"- Preferred Gmail account for compose & outreach: {self.config.gmail_address}")
        if not lines:
            return ""
        return "\nActive user environment preferences (from local .env):\n" + "\n".join(lines) + "\n"

    def _build_live_config(self) -> types.LiveConnectConfig:
        decls = build_tool_declarations(allow_shell=self.config.allow_shell_commands)
        full_instruction = (
            SYSTEM_INSTRUCTION
            + self._runtime_preferences_prompt()
            + self.facts.format_for_prompt()
            + self.memory.format_for_prompt()
            + self.recent.format_for_prompt()
        )
        kwargs: dict[str, Any] = {
            "response_modalities": ["AUDIO"],
            "system_instruction": types.Content(
                parts=[types.Part.from_text(text=full_instruction)]
            ),
            "speech_config": types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.config.voice_name
                    )
                )
            ),
            "tools": [types.Tool(function_declarations=decls)],
            "input_audio_transcription": types.AudioTranscriptionConfig(),
            "output_audio_transcription": types.AudioTranscriptionConfig(),
            "context_window_compression": types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()
            ),
            "realtime_input_config": types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                    prefix_padding_ms=self.config.vad_prefix_ms,
                    silence_duration_ms=self.config.vad_silence_ms,
                )
            ),
        }
        if self.config.media_resolution in {"LOW", "MEDIUM", "HIGH"}:
            kwargs["media_resolution"] = getattr(
                types.MediaResolution, f"MEDIA_RESOLUTION_{self.config.media_resolution}"
            )
        if self.config.thinking_level in {"MINIMAL", "LOW", "MEDIUM", "HIGH"}:
            kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=self.config.thinking_level
            )
        if self._resumption_handle:
            kwargs["session_resumption"] = types.SessionResumptionConfig(
                handle=self._resumption_handle
            )
        else:
            kwargs["session_resumption"] = types.SessionResumptionConfig()
        return types.LiveConnectConfig(**kwargs)

    async def _push_fresh_frame(self) -> bool:
        if not self.config.screen_enabled or self._session is None:
            return False
        jpeg = await asyncio.to_thread(self.screen.capture_jpeg, force=True)
        if not jpeg:
            return False
        async with self._send_lock:
            if self._session is None:
                return False
            await self._session.send_realtime_input(
                video=types.Blob(data=jpeg, mime_type="image/jpeg")
            )
            self._last_frame_sent_ts = time.monotonic()
        return True

    async def _mic_loop(self, session: Any) -> None:
        while not self._stop_event.is_set():
            try:
                chunk = await asyncio.wait_for(self.audio.mic_queue.get(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            async with self._send_lock:
                await session.send_realtime_input(
                    audio=types.Blob(data=chunk, mime_type=f"audio/pcm;rate={self.config.mic_sample_rate}")
                )

    async def _screen_loop(self, session: Any) -> None:
        if not self.config.screen_enabled:
            return
        interval = 1.0 / self.config.screen_fps
        first = True
        while not self._stop_event.is_set():
            # Send initial frame immediately, then skip duplicate ticks if a post-action frame just sent
            if not self.safety.paused and (first or (time.monotonic() - self._last_frame_sent_ts) >= 0.85):
                jpeg = await asyncio.to_thread(self.screen.capture_jpeg, force=first)
                first = False
                if jpeg:
                    async with self._send_lock:
                        await session.send_realtime_input(
                            video=types.Blob(data=jpeg, mime_type="image/jpeg")
                        )
                        self._last_frame_sent_ts = time.monotonic()
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
                return
            except asyncio.TimeoutError:
                pass

    async def _text_input_loop(self, session: Any) -> None:
        """Forward messages typed into the glowing Gemini bar straight to the live session."""
        while not self._stop_event.is_set():
            try:
                text = await asyncio.wait_for(self._text_queue.get(), timeout=0.4)
            except asyncio.TimeoutError:
                continue
            self._log(f"YOU (bar): {text}", force=False)
            self._typed_turn = True
            if self.overlay:
                self.overlay.set_state("acting", "Thinking...")
            async with self._send_lock:
                await session.send_client_content(
                    turns=types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=text)],
                    ),
                    turn_complete=True,
                )

    @staticmethod
    def _format_step_label(name: str, args: dict[str, Any]) -> str:
        """Crisp live action label shown right inside the top oval pill (Skydive-style)."""
        if name == "scroll_screen":
            return f"Scrolling {args.get('direction', '')}..."
        if name == "click_screen":
            return f"Clicking ({int(args.get('x', 0))},{int(args.get('y', 0))})..."
        if name == "click_ui_element":
            return f"Clicking {str(args.get('name', ''))[:18]}..."
        if name == "whatsapp_call":
            return f"Calling {str(args.get('contact') or 'chat')[:16]}..."
        if name == "open_app_or_url":
            t = str(args.get("target", "")).replace("https://", "").replace("http://", "")
            return f"Opening {t[:18]}..."
        if name == "web_search":
            return f"Searching {str(args.get('query', ''))[:16]}..."
        if name == "open_gmail_compose":
            return f"Gmail → {str(args.get('to', ''))[:18]}"
        if name == "control_window":
            return f"{str(args.get('action', '')).title()} {str(args.get('title_query', ''))[:14]}"
        if name == "find_recruiter_emails":
            return "Finding real emails..."
        if name == "draft_cold_emails":
            return "Drafting real emails..."
        if name == "send_outreach_batch":
            return "Sending emails..."
        if name == "media_control":
            return f"Media: {args.get('action', '')}"
        if name == "type_text":
            return f"Typing {str(args.get('text', ''))[:16]}..."
        if name == "press_keys":
            return f"Keys: {'+'.join(str(k) for k in args.get('keys', []))}"
        return f"{name}..."

    async def _run_tool_and_reply(self, session: Any, fc: Any, epoch: int) -> None:
        name = fc.name
        call_id = fc.id
        args = dict(fc.args) if fc.args else {}
        if self.overlay and not self.safety.paused:
            self.overlay.set_state("acting", self._format_step_label(name, args))
        self._log(f"  [DO] {name}({args})")
        if name in {"go_to_sleep", "set_control_paused", "clear_annotations"}:
            result = await self.executor.execute(name, args, epoch)
        else:
            # Serialize desktop/UI actions so sequences like click -> press_keys never race!
            async with self._tool_lock:
                result = await self.executor.execute(name, args, epoch)
        self._log(f"  [OK] {name} -> {result.get('status')}")
        if self.overlay and not self.safety.paused:
            self.overlay.set_state("listening", "Ask Jarvis...")
        try:
            async with self._send_lock:
                if self._session is session:
                    await session.send_tool_response(
                        function_responses=[
                            types.FunctionResponse(
                                name=name,
                                id=call_id,
                                response=result,
                            )
                        ]
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._log(f"  [WARN] Failed to send tool response for {name}: {exc}", force=True)
        finally:
            self._in_flight_tools.pop(call_id, None)

    async def _mic_monitor_loop(self) -> None:
        """One-time diagnostic hint if the mic looks muted or ultra-quiet."""
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=4.0)
            return
        except asyncio.TimeoutError:
            pass
        if self.audio.recent_peak_rms < 40.0:
            self._log(
                f"[MIC WARNING] Mic signal is nearly silent (peak RMS={self.audio.recent_peak_rms:.1f}). "
                "Check mic mute key (Fn/F4-F8) and Windows Settings > System > Sound > Input volume.",
                force=True,
            )
        else:
            self._log(f"[MIC] Signal OK (peak RMS={self.audio.recent_peak_rms:.0f})", force=True)

    async def _receive_loop(self, session: Any) -> None:
        user_line_open = False
        ai_line_open = False
        user_buf: list[str] = []
        ai_buf: list[str] = []

        # session.receive() yields one turn and stops at turn_complete,
        # so loop continuously to keep the live session open across turns.
        while not self._stop_event.is_set():
            saw_any = False
            async for response in session.receive():
                saw_any = True
                if self._stop_event.is_set():
                    return

                # Save resumption token so long sessions reconnect seamlessly
                sru = getattr(response, "session_resumption_update", None)
                if sru and getattr(sru, "resumable", False) and getattr(sru, "new_handle", None):
                    self._resumption_handle = sru.new_handle

                # Handle server-side tool call cancellation (user interrupted mid-task)
                tcc = getattr(response, "tool_call_cancellation", None)
                if tcc and getattr(tcc, "ids", None):
                    self.safety.bump_epoch()
                    for cid in tcc.ids:
                        task = self._in_flight_tools.pop(cid, None)
                        if task and not task.done():
                            task.cancel()
                    self._log("\n  [CANCELLED] Interrupted pending action(s)")

                # Handle tool calls
                tool_call = getattr(response, "tool_call", None)
                if tool_call and getattr(tool_call, "function_calls", None):
                    if ai_line_open:
                        self._log("")
                        ai_line_open = False
                    epoch = self.safety.action_epoch
                    for fc in tool_call.function_calls:
                        task = asyncio.create_task(self._run_tool_and_reply(session, fc, epoch))
                        if fc.id:
                            self._in_flight_tools[fc.id] = task

                # Handle audio output, barge-in interruption, and live transcripts
                sc = getattr(response, "server_content", None)
                if sc is None:
                    continue

                if getattr(sc, "interrupted", False):
                    self.audio.clear_output()
                    self.safety.bump_epoch()
                    if self.overlay and not self.safety.paused:
                        self.overlay.set_state("listening", "Listening")
                    if ai_line_open:
                        self._log(" [interrupted]")
                        ai_line_open = False
                    ai_buf.clear()

                in_tr = getattr(sc, "input_transcription", None)
                if in_tr and getattr(in_tr, "text", None):
                    if ai_line_open:
                        self._log("")
                        ai_line_open = False
                    if not user_line_open:
                        if not self.config.quiet_mode:
                            print("YOU: ", end="", flush=True)
                        user_line_open = True
                    user_buf.append(in_tr.text)
                    if not self.config.quiet_mode:
                        print(in_tr.text, end="", flush=True)

                out_tr = getattr(sc, "output_transcription", None)
                if out_tr and getattr(out_tr, "text", None):
                    if user_line_open:
                        self._log("")
                        user_line_open = False
                    if not ai_line_open:
                        if not self.config.quiet_mode:
                            print("AI : ", end="", flush=True)
                        ai_line_open = True
                    ai_buf.append(out_tr.text)
                    if self.overlay and not self.safety.paused:
                        self.overlay.set_state("speaking", "Speaking")
                    if not self.config.quiet_mode:
                        print(out_tr.text, end="", flush=True)

                model_turn = getattr(sc, "model_turn", None)
                if model_turn and getattr(model_turn, "parts", None):
                    for part in model_turn.parts:
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            self.audio.push_audio(inline.data)

                if getattr(sc, "turn_complete", False):
                    # Persist rolling session context so Jarvis remembers across restarts
                    if user_buf:
                        self.recent.append("User", "".join(user_buf))
                        user_buf.clear()
                    if ai_buf:
                        reply_txt = "".join(ai_buf).strip()
                        if reply_txt:
                            self.recent.append("Jarvis", reply_txt)
                            if self._typed_turn and self.overlay:
                                self.overlay.show_text(reply_txt, "Jarvis")
                    self._typed_turn = False
                    ai_buf.clear()
                    if self.overlay and not self.safety.paused:
                        self.overlay.set_state("listening", "Listening")
                    if user_line_open or ai_line_open:
                        self._log("")
                        user_line_open = False
                        ai_line_open = False

                # Server go_away notice → reconnect cleanly with resumption handle
                if getattr(response, "go_away", None):
                    self._log("\n[RECONNECT] Server rotating session — resuming seamlessly...")
                    return
            if not saw_any:
                return

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        _UIA_WORKER.warm_up()  # Pre-load UIAutomationClient in parallel with WebSocket connect!
        if self.overlay:
            self.overlay.start()
            self.overlay.set_state("connecting", "Connecting...")
        self.safety.start()
        try:
            self.audio.start(self._loop)
        except Exception as exc:
            self.safety.stop()
            if self.overlay:
                self.overlay.stop()
            _UIA_WORKER.close()
            self._log(
                f"[FATAL] Could not open microphone/speaker stream: {exc}\n"
                "Run `.venv\\Scripts\\python.exe main.py --check` or `--list-audio` to inspect devices, "
                "and verify Windows Settings > Privacy & security > Microphone allows desktop apps.",
                force=True,
            )
            return

        mode = "half-duplex (speaker-safe)" if self.config.half_duplex else "full-duplex (barge-in)"
        screen_desc = (
            f"{self.screen.info.width}x{self.screen.info.height} @ {self.config.screen_fps} FPS"
            if self.config.screen_enabled
            else "disabled (voice-only)"
        )
        self._log(
            f"Skydive-style Cloud Assistant ready\n"
            f"  Model : {self.config.model} (voice: {self.config.voice_name})\n"
            f"  Audio : {mode}\n"
            f"  Screen: {screen_desc}\n"
            f"  Keys  : Double-tap Esc = pause/resume | Ctrl+Alt+Q = quit | Move mouse = take over\n",
            force=True,
        )

        backoff = 1.0
        fallback_models = [self.config.model] + [
            m
            for m in (
                "gemini-live-1",
                "gemini-4-live",
                "gemini-3.8-live",
                "gemini-3.1-flash-live-preview",
                "gemini-2.5-flash-native-audio-latest",
            )
            if m != self.config.model
        ]
        model_idx = 0
        failover_streak = 0
        try:
            while not self._stop_event.is_set():
                active_model = fallback_models[model_idx % len(fallback_models)]
                try:
                    live_cfg = self._build_live_config()
                    async with self.client.aio.live.connect(
                        model=active_model, config=live_cfg
                    ) as session:
                        self._session = session
                        backoff = 1.0
                        failover_streak = 0
                        if self.overlay:
                            self.overlay.set_state("listening", "Listening")
                        self._log(f"[ONLINE] ({active_model}) Listening... just talk.", force=True)
                        # Audible welcome message on activation (once per launch, not on reconnects)
                        if not self._greeted and not self._resumption_handle:
                            self._greeted = True
                            async with self._send_lock:
                                await session.send_client_content(
                                    turns=types.Content(
                                        role="user",
                                        parts=[
                                            types.Part.from_text(
                                                text="Greet the user briefly in one short friendly sentence as Jarvis, confirming you're online and ready to help."
                                            )
                                        ],
                                    ),
                                    turn_complete=True,
                                )

                        monitor_task = asyncio.create_task(self._mic_monitor_loop())
                        tasks = [
                            asyncio.create_task(self._mic_loop(session)),
                            asyncio.create_task(self._text_input_loop(session)),
                            asyncio.create_task(self._screen_loop(session)),
                            asyncio.create_task(self._receive_loop(session)),
                            asyncio.create_task(self._stop_event.wait()),
                        ]
                        done, pending = await asyncio.wait(
                            tasks, return_when=asyncio.FIRST_COMPLETED
                        )
                        monitor_task.cancel()
                        for t in pending:
                            t.cancel()
                        try:
                            await asyncio.wait_for(
                                asyncio.gather(monitor_task, *pending, return_exceptions=True),
                                timeout=2.0,
                            )
                        except asyncio.TimeoutError:
                            pass

                        # Re-raise unexpected task exceptions so we log and reconnect cleanly
                        for t in done:
                            if not t.cancelled():
                                exc = t.exception()
                                if exc is not None:
                                    raise exc
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    self._session = None
                    if self._stop_event.is_set():
                        break
                    msg = str(exc)
                    # Clear bad resumption token if server rejects it
                    if "resumption" in msg.lower() or "handle" in msg.lower():
                        self._resumption_handle = None
                    self._log(f"\n[OFFLINE] {type(exc).__name__}: {msg}", force=True)
                    if not self.config.quiet_mode:
                        traceback.print_exc(limit=2, file=sys.stderr)
                    # Auto-failover immediately if a model hits quota / rate limit or isn't available for this key/region
                    low_msg = msg.lower()
                    if any(
                        k in low_msg
                        for k in (
                            "exceeded your current quota",
                            "resource_exhausted",
                            "quota",
                            "429",
                            "not found",
                            "not supported",
                            "404",
                        )
                    ):
                        if len(fallback_models) > 1:
                            model_idx = (model_idx + 1) % len(fallback_models)
                            failover_streak += 1
                            next_model = fallback_models[model_idx]
                            self._resumption_handle = None
                            wait_s = 0.5 if failover_streak < len(fallback_models) else backoff
                            if failover_streak >= len(fallback_models):
                                backoff = min(30.0, backoff * 1.8)
                                self._log(
                                    f"[FAILOVER] All {len(fallback_models)} models hit quota/unavailable -> retrying {next_model} in {wait_s:.0f}s",
                                    force=True,
                                )
                            else:
                                self._log(f"[FAILOVER] {active_model} unavailable/quota -> switching to {next_model}", force=True)
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=wait_s)
                            except asyncio.TimeoutError:
                                pass
                            continue
                    # Abort immediately on invalid API key
                    if "api key" in low_msg or "api_key" in low_msg or "401" in msg or "403" in msg:
                        self._log("[FATAL] Check GEMINI_API_KEY in .env and restart.", force=True)
                        break
                    self._log(f"[RETRY] Reconnecting in {backoff:.0f}s...", force=True)
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                    except asyncio.TimeoutError:
                        pass
                    backoff = min(15.0, backoff * 1.8)
                finally:
                    self._session = None
                    for task in list(self._in_flight_tools.values()):
                        task.cancel()
                    self._in_flight_tools.clear()
        finally:
            _UIA_WORKER.close()
            self.safety.stop()
            self.audio.stop()
            if self.overlay:
                self.overlay.stop()
            self._log("[STOPPED]", force=True)
