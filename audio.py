"""Low-RAM full-duplex raw PCM audio I/O (16kHz in / 24kHz out) with instant barge-in flush."""

from __future__ import annotations

import array
import asyncio
import math
import threading
import time

import sounddevice as sd


def list_audio_devices() -> str:
    return str(sd.query_devices())


def _rms_pcm16(pcm_bytes: bytes) -> float:
    if not pcm_bytes:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    if not samples:
        return 0.0
    # Sample stride to keep CPU near zero
    step = 4
    total = 0.0
    count = 0
    for i in range(0, len(samples), step):
        v = samples[i]
        total += v * v
        count += 1
    return math.sqrt(total / count) if count else 0.0


class AudioIO:
    """Streams raw PCM16 mic audio to an asyncio.Queue and plays 24kHz PCM16 output."""

    def __init__(
        self,
        *,
        mic_rate: int = 16000,
        speaker_rate: int = 24000,
        mic_chunk_frames: int = 1024,
        half_duplex: bool = False,
        mic_device: int | None = None,
        speaker_device: int | None = None,
    ) -> None:
        self.mic_rate = mic_rate
        self.speaker_rate = speaker_rate
        self.mic_chunk_frames = mic_chunk_frames
        self.half_duplex = half_duplex
        self.mic_device = mic_device
        self.speaker_device = speaker_device

        self._loop: asyncio.AbstractEventLoop | None = None
        self.mic_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=48)

        # Ring buffer for speaker output (supports instant O(1) barge-in flush)
        self._out_lock = threading.Lock()
        self._out_buf = bytearray()
        self._last_playback_time = 0.0

        self._in_stream: sd.RawInputStream | None = None
        self._out_stream: sd.RawOutputStream | None = None
        self._muted = False
        self.last_rms = 0.0
        self.recent_peak_rms = 0.0

    def set_muted(self, muted: bool) -> None:
        self._muted = muted

    @property
    def is_playing(self) -> bool:
        with self._out_lock:
            has_data = len(self._out_buf) > 0
        return has_data or (time.monotonic() - self._last_playback_time < 0.10)

    def push_audio(self, pcm_bytes: bytes) -> None:
        """Enqueue 24kHz PCM16 bytes from Gemini Live for immediate playback."""
        if not pcm_bytes:
            return
        with self._out_lock:
            # Cap buffer at ~15 seconds to keep memory tiny even on runaway streams
            max_bytes = self.speaker_rate * 2 * 15
            if len(self._out_buf) > max_bytes:
                drop = len(self._out_buf) - max_bytes
                del self._out_buf[:drop]
            self._out_buf.extend(pcm_bytes)
            self._last_playback_time = time.monotonic()

    def clear_output(self) -> None:
        """Flush buffered assistant speech instantly when user interrupts (barge-in)."""
        with self._out_lock:
            self._out_buf.clear()
            self._last_playback_time = 0.0

    def _enqueue_mic(self, data: bytes) -> None:
        if self._loop is None:
            return
        try:
            self.mic_queue.put_nowait(data)
        except asyncio.QueueFull:
            # Drop oldest chunk to guarantee lowest possible latency
            try:
                self.mic_queue.get_nowait()
                self.mic_queue.put_nowait(data)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    def _mic_callback(self, indata, frames, time_info, status) -> None:
        if self._muted or self._loop is None:
            return
        raw = bytes(indata)
        rms = _rms_pcm16(raw)
        self.last_rms = rms
        if rms > self.recent_peak_rms:
            self.recent_peak_rms = rms
        if self.half_duplex and self.is_playing:
            # Prevent laptop speakers from feeding back into the mic while still allowing loud barge-in
            if rms < 2600.0:
                return
        self._loop.call_soon_threadsafe(self._enqueue_mic, raw)

    def _speaker_callback(self, outdata, frames, time_info, status) -> None:
        needed = len(outdata)
        with self._out_lock:
            avail = len(self._out_buf)
            if avail == 0:
                outdata[:] = b"\x00" * needed
                return
            take = min(avail, needed)
            outdata[:take] = self._out_buf[:take]
            del self._out_buf[:take]
            self._last_playback_time = time.monotonic()
        if take < needed:
            outdata[take:] = b"\x00" * (needed - take)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._in_stream = sd.RawInputStream(
            samplerate=self.mic_rate,
            blocksize=self.mic_chunk_frames,
            device=self.mic_device,
            channels=1,
            dtype="int16",
            callback=self._mic_callback,
        )
        self._out_stream = sd.RawOutputStream(
            samplerate=self.speaker_rate,
            blocksize=512,
            device=self.speaker_device,
            channels=1,
            dtype="int16",
            callback=self._speaker_callback,
        )
        self._in_stream.start()
        self._out_stream.start()

    def stop(self) -> None:
        self.clear_output()
        if self._in_stream is not None:
            try:
                self._in_stream.stop()
                self._in_stream.close()
            except Exception:
                pass
            self._in_stream = None
        if self._out_stream is not None:
            try:
                self._out_stream.stop()
                self._out_stream.close()
            except Exception:
                pass
            self._out_stream = None
