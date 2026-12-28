"""Ultra-lightweight Jarvis wake daemon (zero UI, zero local AI models).

Wake triggers (any of the three wakes Jarvis instantly):
  1. Hotkey      : Ctrl + Alt + Enter  (toggles Jarvis ON / OFF anywhere in Windows)
  2. Clap        : Double-clap near mic (0 API calls, pure-Python DSP; set CLAP_COUNT=1 for single)
  3. Wake phrase : Say "Hey Jarvis"     (cloud Gemini Flash-Lite check only when speech is heard)

While Jarvis is awake (main.py running), this daemon releases the mic completely so there
is zero device conflict, and automatically re-arms clap + "Hey Jarvis" listening when
Jarvis goes to sleep (Ctrl+Alt+Enter, Ctrl+Alt+Q, or saying "go to sleep").
"""

from __future__ import annotations

import array
import base64
import collections
import ctypes
import http.client
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
import wave
import winsound
from ctypes import wintypes
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"
WAKE_LOG = BASE_DIR / "wake.log"
PYTHONW = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
MAIN_PY = BASE_DIR / "main.py"


def _wlog(msg: str) -> None:
    try:
        if WAKE_LOG.exists() and WAKE_LOG.stat().st_size > 40_000:
            WAKE_LOG.write_text("", encoding="utf-8")
        with WAKE_LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass

VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_RETURN = 0x0D  # Enter

ERROR_ALREADY_EXISTS = 183
_CREATE_NO_WINDOW = 0x08000000

SAMPLE_RATE = 16000
BLOCK_FRAMES = 512  # 32ms per chunk

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.GetLastError.restype = wintypes.DWORD


def _load_env() -> dict[str, str]:
    """Tiny zero-dependency .env parser (avoids importing extra modules)."""
    values: dict[str, str] = {}
    if ENV_FILE.exists():
        for raw_line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    # Process env overrides .env
    for k, v in os.environ.items():
        values[k] = v
    return values


def _env_bool(env: dict[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _env_int(env: dict[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_opt_int(env: dict[str, str], name: str) -> int | None:
    raw = env.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _acquire_single_instance() -> int | None:
    handle = _kernel32.CreateMutexW(None, False, "Local\\SkydiveHotkeyDaemon_v1")
    if not handle:
        return None
    if _kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return None
    return handle


def _key_down(vk: int) -> bool:
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


def _chime_on() -> None:
    try:
        winsound.Beep(660, 55)
        winsound.Beep(990, 75)
    except Exception:
        pass


def _chime_off() -> None:
    try:
        winsound.Beep(480, 75)
    except Exception:
        pass


def _analyze_pcm16(raw: bytes) -> tuple[float, int, float]:
    """Return (rms, peak, hf_crispness_ratio) for a 16-bit mono PCM chunk."""
    samples = array.array("h")
    samples.frombytes(raw)
    n = len(samples)
    if n == 0:
        return 0.0, 0, 0.0
    sq = 0.0
    peak = 0
    abs_sum = 0.0
    diff_sum = 0.0
    prev = samples[0]
    for s in samples:
        a = abs(s)
        if a > peak:
            peak = a
        sq += s * s
        abs_sum += a
        diff_sum += abs(s - prev)
        prev = s
    rms = math.sqrt(sq / n)
    crispness = diff_sum / (abs_sum + 1.0)
    return rms, peak, crispness


def _pcm_to_wav_bytes(pcm_bytes: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _check_wake_phrase_cloud(
    api_key: str,
    model: str,
    phrase: str,
    pcm_bytes: bytes,
) -> bool:
    """Ask Gemini Flash-Lite over stdlib HTTPS whether the clip says the wake phrase."""
    if not api_key or len(pcm_bytes) < SAMPLE_RATE // 2:  # <0.25s
        return False
    wav_b64 = base64.b64encode(_pcm_to_wav_bytes(pcm_bytes)).decode("ascii")
    # Support both "Hey Jarvis" and short "Jarvis"
    short = phrase.lower().replace("hey ", "").replace("ok ", "").strip()
    prompt = (
        f"Listen carefully. Only reply YES if a human voice clearly says '{phrase}' or '{short}'. "
        "If it is silence, noise, clapping, music, or any other words, reply NO. "
        "Reply ONLY YES or NO."
    )
    body = json.dumps(
        {
            "contents": [
                {
                    "parts": [
                        {"inline_data": {"mime_type": "audio/wav", "data": wav_b64}},
                        {"text": prompt},
                    ]
                }
            ],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 4},
        }
    )
    path = f"/v1beta/models/{model}:generateContent?key={api_key}"
    conn: http.client.HTTPSConnection | None = None
    try:
        conn = http.client.HTTPSConnection("generativelanguage.googleapis.com", timeout=6)
        conn.request("POST", path, body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status != 200:
            return False
        data = json.loads(raw.decode("utf-8"))
        text = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
            .upper()
        )
        return text.startswith("YES")
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


class WakeListener:
    """Listens for clap impulses and 'Hey Jarvis' wake speech using minimal RAM."""

    def __init__(self, env: dict[str, str], on_wake: callable) -> None:
        self.api_key = env.get("GEMINI_API_KEY", "").strip()
        self.wake_phrase = env.get("WAKE_PHRASE", "Hey Jarvis").strip() or "Hey Jarvis"
        self.wake_model = env.get("WAKE_MODEL", "gemini-3.1-flash-lite").strip()
        self.wake_enabled = _env_bool(env, "WAKE_ENABLED", True) and bool(self.api_key)
        self.clap_enabled = _env_bool(env, "CLAP_ENABLED", True)
        self.clap_count = max(1, min(3, _env_int(env, "CLAP_COUNT", 2)))
        self.clap_peak = _env_int(env, "CLAP_PEAK_THRESHOLD", 9000)
        self.speech_rms = _env_int(env, "WAKE_SPEECH_RMS", 450)
        self.mic_device = _env_opt_int(env, "MIC_DEVICE")

        self._on_wake = on_wake
        self._stream = None
        self._running = False
        self._last_audio_cb_ts = 0.0
        self._lock = threading.Lock()
        self._wake_generation = 0

        # Adaptive noise floor & clap state
        self._ambient_rms = 80.0
        self._clap_times: collections.deque[float] = collections.deque(maxlen=4)
        self._last_clap_ts = 0.0

        # Voice utterance buffer (0.45s pre-roll + up to 2.4s speech)
        self._preroll: collections.deque[bytes] = collections.deque(maxlen=14)
        self._in_speech = False
        self._speech_frames: list[bytes] = []
        self._loud_streak = 0
        self._silent_streak = 0
        self._speech_start_ts = 0.0
        self._checking_cloud = False
        self._last_cloud_ts = 0.0

    def is_healthy(self) -> bool:
        """True if the mic stream is open AND receiving live audio callbacks."""
        if not self.clap_enabled and not self.wake_enabled:
            return True
        if not self._running or self._stream is None:
            return False
        try:
            if not self._stream.active:
                return False
        except Exception:
            return False
        # Detect stalled/zombie PortAudio streams after laptop sleep/lid-close
        if self._last_audio_cb_ts > 0 and (time.monotonic() - self._last_audio_cb_ts) > 5.0:
            return False
        return True

    def start(self, *, reinit_audio: bool = False) -> None:
        if self._running or (not self.clap_enabled and not self.wake_enabled):
            return
        try:
            import sounddevice as sd
            if reinit_audio:
                try:
                    sd._terminate()
                    sd._initialize()
                except Exception:
                    pass
        except Exception as exc:
            _wlog(f"[ERR] sounddevice import failed: {exc}")
            return
        with self._lock:
            self._wake_generation += 1
            self._reset_buffers_locked()
        try:
            self._stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_FRAMES,
                device=self.mic_device,
                channels=1,
                dtype="int16",
                callback=self._callback,
            )
            self._stream.start()
            self._last_audio_cb_ts = time.monotonic()
            self._running = True
            _wlog(f"[MIC] Listening (clap={self.clap_enabled}x{self.clap_count}, wake='{self.wake_phrase}', reinit={reinit_audio})")
        except Exception as exc:
            self._stream = None
            self._running = False
            _wlog(f"[MIC ERR] Failed to open mic: {type(exc).__name__}: {exc}")

    def restart(self, *, reinit_audio: bool = True) -> None:
        self.stop()
        time.sleep(0.25)
        self.start(reinit_audio=reinit_audio)

    def stop(self) -> None:
        if not self._running and self._stream is None:
            return
        with self._lock:
            self._wake_generation += 1
            self._running = False
            self._reset_buffers_locked()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _reset_buffers_locked(self) -> None:
        self._clap_times.clear()
        self._preroll.clear()
        self._in_speech = False
        self._speech_frames.clear()
        self._loud_streak = 0
        self._silent_streak = 0

    def _trigger_wake(self, reason: str, gen: int) -> None:
        with self._lock:
            if not self._running or gen != self._wake_generation:
                return
            self._wake_generation += 1
            self._reset_buffers_locked()
        threading.Thread(target=self._on_wake, args=(reason,), daemon=True).start()

    def _dispatch_phrase_check(self, pcm: bytes, gen: int) -> None:
        try:
            matched = _check_wake_phrase_cloud(self.api_key, self.wake_model, self.wake_phrase, pcm)
            _wlog(f"[WAKE CHECK] phrase='{self.wake_phrase}' bytes={len(pcm)} -> {'YES' if matched else 'NO'}")
            if matched:
                self._trigger_wake(f"wake:{self.wake_phrase}", gen)
        finally:
            with self._lock:
                self._checking_cloud = False

    def _callback(self, indata, frames, time_info, status) -> None:
        if not self._running:
            return
        now = time.monotonic()
        self._last_audio_cb_ts = now
        raw = bytes(indata)
        rms, peak, crisp = _analyze_pcm16(raw)

        with self._lock:
            if not self._running:
                return
            gen = self._wake_generation

            # --- 1. Clap detector (sharp high-frequency transient impulse) ---
            if self.clap_enabled:
                is_clap = (
                    peak >= self.clap_peak
                    and rms >= max(1100.0, self._ambient_rms * 4.5)
                    and crisp >= 0.42
                    and (now - self._last_clap_ts) >= 0.14
                )
                if is_clap:
                    self._last_clap_ts = now
                    # Drop stale claps older than 1.0s
                    while self._clap_times and (now - self._clap_times[0]) > 1.0:
                        self._clap_times.popleft()
                    self._clap_times.append(now)
                    # Cancel any half-captured speech buffer from the clap itself
                    self._in_speech = False
                    self._speech_frames.clear()
                    self._loud_streak = 0
                    self._silent_streak = 0
                    if len(self._clap_times) >= self.clap_count:
                        self._clap_times.clear()
                        self._wake_generation += 1
                        _wlog(f"[WAKE] clap detected (peak={peak}, crisp={crisp:.2f})")
                        threading.Thread(target=self._on_wake, args=("clap",), daemon=True).start()
                        return

            # Slowly adapt ambient noise floor when not in a sharp spike
            if rms < self._ambient_rms * 3.5 + 150.0:
                self._ambient_rms = 0.96 * self._ambient_rms + 0.04 * rms

            # --- 2. Cloud "Hey Jarvis" wake-phrase VAD ---
            if not self.wake_enabled:
                return
            speech_thresh = max(float(self.speech_rms), self._ambient_rms * 2.5)
            is_loud = rms >= speech_thresh

            if not self._in_speech:
                self._preroll.append(raw)
                if is_loud:
                    self._loud_streak += 1
                    if self._loud_streak >= 3:  # ~96ms sustained speech
                        self._in_speech = True
                        self._speech_start_ts = now
                        self._silent_streak = 0
                        self._speech_frames = list(self._preroll)
                else:
                    self._loud_streak = 0
            else:
                self._speech_frames.append(raw)
                if is_loud:
                    self._silent_streak = 0
                else:
                    self._silent_streak += 1
                elapsed = now - self._speech_start_ts
                # End clip after ~0.42s quiet or 2.4s max duration
                if self._silent_streak >= 13 or elapsed >= 2.4:
                    pcm = b"".join(self._speech_frames)
                    voiced_ok = elapsed >= 0.32
                    self._in_speech = False
                    self._speech_frames.clear()
                    self._loud_streak = 0
                    self._silent_streak = 0
                    if (
                        voiced_ok
                        and not self._checking_cloud
                        and (now - self._last_cloud_ts) >= 1.2
                        and (now - self._last_clap_ts) >= 0.6
                    ):
                        self._checking_cloud = True
                        self._last_cloud_ts = now
                        threading.Thread(
                            target=self._dispatch_phrase_check,
                            args=(pcm, gen),
                            daemon=True,
                        ).start()


def main() -> int:
    mutex = _acquire_single_instance()
    if mutex is None:
        return 0  # Already running

    env = _load_env()
    state_lock = threading.Lock()
    proc: subprocess.Popen[bytes] | None = None

    def _start_assistant(reason: str) -> None:
        nonlocal proc
        with state_lock:
            if proc is not None and proc.poll() is None:
                return
            wake.stop()  # Free the mic cleanly before main.py opens it
            exe = str(PYTHONW if PYTHONW.exists() else Path(sys.executable))
            run_env = os.environ.copy()
            proc = subprocess.Popen(
                [exe, str(MAIN_PY), "--quiet"],
                cwd=str(BASE_DIR),
                env=run_env,
                creationflags=_CREATE_NO_WINDOW,
            )
        _wlog(f"[START] Jarvis launched (reason={reason})")
        _chime_on()

    def _stop_assistant() -> None:
        nonlocal proc
        with state_lock:
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                proc = None
        _chime_off()
        wake.start()

    wake = WakeListener(env, on_wake=_start_assistant)
    _wlog("[BOOT] hotkey_daemon started")

    if "--start-now" in sys.argv:
        _start_assistant("startup")
    else:
        wake.start()

    prev_combo = False
    last_watchdog_ts = time.monotonic()
    try:
        while True:
            # Re-arm clap + "Hey Jarvis" automatically if Jarvis exited (e.g. Ctrl+Alt+Q or go_to_sleep)
            with state_lock:
                running = proc is not None and proc.poll() is None
                exited = proc is not None and proc.poll() is not None
                if exited:
                    proc = None
            if exited:
                _wlog("[SLEEP] Jarvis stopped -> re-arming mic wake listener")
                _chime_off()
                wake.start(reinit_audio=True)

            # Auto-heal mic after Windows boot (driver delay), sleep/lid-close, or USB audio changes!
            now = time.monotonic()
            if not running and (now - last_watchdog_ts) >= 2.5:
                last_watchdog_ts = now
                if not wake.is_healthy():
                    _wlog("[WATCHDOG] Mic unavailable/stalled -> auto-reopening...")
                    wake.restart(reinit_audio=True)

            combo = _key_down(VK_CONTROL) and _key_down(VK_MENU) and _key_down(VK_RETURN)
            if combo and not prev_combo:
                if running:
                    _stop_assistant()
                else:
                    _start_assistant("hotkey")
            prev_combo = combo
            time.sleep(0.05)  # 20 Hz hotkey poll: ~0% CPU
    except KeyboardInterrupt:
        wake.stop()
        with state_lock:
            if proc is not None and proc.poll() is None:
                proc.terminate()
    finally:
        wake.stop()
        _kernel32.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
