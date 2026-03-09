"""
Test consumer for real-time audio streaming from the call-audio Kafka topic.

Uses the same KAFKA_LOCAL flag as the producer:
  KAFKA_LOCAL=true  → connects to localhost:9092, no auth
  KAFKA_LOCAL=false → connects to MSK with SASL_SSL

Two modes (set via CLI arg or env):
  print  — print per-chunk stats only (default, no file I/O)
  save   — write received audio to WAV files in OUTPUT_DIR
             Files: {OUTPUT_DIR}/{session_id}_input.wav   (8 kHz user audio)
                    {OUTPUT_DIR}/{session_id}_output.wav  (24 kHz bot audio)

Usage:
    # print stats only
    python test_audio_kafka_consumer.py

    # save WAV files to ./audio_out/
    python test_audio_kafka_consumer.py save

    # override output directory
    OUTPUT_DIR=./recordings python test_audio_kafka_consumer.py save

    # filter to one session
    SESSION_ID=abc123 python test_audio_kafka_consumer.py
"""

import asyncio
import base64
import io
import json
import os
import ssl
import struct
import sys
import wave
from collections import defaultdict
from datetime import datetime

from aiokafka import AIOKafkaConsumer
from dotenv import load_dotenv

load_dotenv(override=True)

# ── Same flags as producer ──
KAFKA_LOCAL = os.getenv("KAFKA_LOCAL", "false").lower() == "true"
KAFKA_LOCAL_BOOTSTRAP = os.getenv("KAFKA_LOCAL_BOOTSTRAP_SERVERS", "localhost:9092")

KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "")
KAFKA_AUDIO_TOPIC = os.getenv("KAFKA_AUDIO_TOPIC", ".")
KAFKA_USERNAME = os.getenv("KAFKA_USERNAME", "")
KAFKA_PASSWORD = os.getenv("KAFKA_PASSWORD", "")
KAFKA_SECURITY_PROTOCOL = os.getenv("KAFKA_SECURITY_PROTOCOL", "SASL_SSL")
KAFKA_SASL_MECHANISM = os.getenv("KAFKA_SASL_MECHANISM", "SCRAM-SHA-512")
KAFKA_SSL_CA_FILE = os.getenv("KAFKA_SSL_CA_FILE", "")

# ── Consumer options ──
MODE = sys.argv[1] if len(sys.argv) > 1 else "print"          # "print" | "save"
OUTPUT_DIR = os.getenv("OUTPUT_DIR", "./audio_out")
SESSION_FILTER = os.getenv("SESSION_ID", "")                   # optional: filter to one session


# ─────────────────────────────────────────────────────────────────────────────
# WAV writer — accumulates PCM chunks and flushes to disk on demand
# ─────────────────────────────────────────────────────────────────────────────

class WavAccumulator:
    """Collects raw 16-bit PCM chunks for one (session, channel) pair."""

    def __init__(self, path: str, sample_rate: int, num_channels: int):
        self.path = path
        self.sample_rate = sample_rate
        self.num_channels = num_channels
        self._pcm = bytearray()
        self._chunks = 0
        self._last_seq = -1
        self._drops = 0

    def add(self, audio: bytes, sequence: int):
        gap = sequence - self._last_seq - 1
        if self._last_seq >= 0 and gap > 0:
            self._drops += gap
        self._last_seq = sequence
        self._pcm.extend(audio)
        self._chunks += 1

    def save(self):
        if not self._pcm:
            return
        os.makedirs(os.path.dirname(self.path) if os.path.dirname(self.path) else ".", exist_ok=True)
        with wave.open(self.path, "wb") as wf:
            wf.setnchannels(self.num_channels)
            wf.setsampwidth(2)          # 16-bit
            wf.setframerate(self.sample_rate)
            wf.writeframes(bytes(self._pcm))
        duration = len(self._pcm) / (self.sample_rate * self.num_channels * 2)
        print(
            f"  Saved  {self.path}  "
            f"({duration:.1f}s, {len(self._pcm):,} bytes, "
            f"{self._chunks} chunks, {self._drops} dropped)"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Per-session stats (print mode)
# ─────────────────────────────────────────────────────────────────────────────

class SessionStats:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.chunks = {"input": 0, "output": 0}
        self.bytes = {"input": 0, "output": 0}
        self.last_seq = {"input": -1, "output": -1}
        self.drops = {"input": 0, "output": 0}
        self.sample_rate = {"input": None, "output": None}

    def record(self, channel: str, audio_len: int, sample_rate: int, sequence: int):
        gap = sequence - self.last_seq[channel] - 1
        if self.last_seq[channel] >= 0 and gap > 0:
            self.drops[channel] += gap
        self.last_seq[channel] = sequence
        self.chunks[channel] += 1
        self.bytes[channel] += audio_len
        self.sample_rate[channel] = sample_rate


# ─────────────────────────────────────────────────────────────────────────────
# Main consumer
# ─────────────────────────────────────────────────────────────────────────────

async def main():
    # ── Build Kafka consumer config ──
    consumer_kwargs = {
        "value_deserializer": lambda v: json.loads(v.decode("utf-8")),
        "group_id": f"audio-test-consumer-{int(datetime.utcnow().timestamp())}",
        "auto_offset_reset": "latest",
    }

    if KAFKA_LOCAL:
        consumer_kwargs["bootstrap_servers"] = KAFKA_LOCAL_BOOTSTRAP
        print(f"Mode: LOCAL ({KAFKA_LOCAL_BOOTSTRAP}, no auth)")
    else:
        if not KAFKA_BOOTSTRAP_SERVERS:
            print("KAFKA_LOCAL=false but KAFKA_BOOTSTRAP_SERVERS not set in .env")
            return
        if not KAFKA_USERNAME or not KAFKA_PASSWORD:
            print("KAFKA_LOCAL=false but KAFKA_USERNAME/KAFKA_PASSWORD not set in .env")
            return

        ssl_context = ssl.create_default_context()
        if KAFKA_SSL_CA_FILE:
            ssl_context.load_verify_locations(KAFKA_SSL_CA_FILE)

        consumer_kwargs["bootstrap_servers"] = KAFKA_BOOTSTRAP_SERVERS
        consumer_kwargs["security_protocol"] = KAFKA_SECURITY_PROTOCOL
        consumer_kwargs["sasl_mechanism"] = KAFKA_SASL_MECHANISM
        consumer_kwargs["sasl_plain_username"] = KAFKA_USERNAME
        consumer_kwargs["sasl_plain_password"] = KAFKA_PASSWORD
        consumer_kwargs["ssl_context"] = ssl_context
        print(f"Mode: MSK ({KAFKA_BOOTSTRAP_SERVERS.split(',')[0]}..., {KAFKA_SASL_MECHANISM})")

    consumer = AIOKafkaConsumer(KAFKA_AUDIO_TOPIC, **consumer_kwargs)

    print(f"Topic : {KAFKA_AUDIO_TOPIC}")
    print(f"Output: {MODE.upper()}" + (f"  ->  {OUTPUT_DIR}" if MODE == "save" else ""))
    if SESSION_FILTER:
        print(f"Filter: session_id={SESSION_FILTER}")
    print("-" * 70)

    await consumer.start()
    print(f"Connected — waiting for audio chunks  (Ctrl+C to stop)\n")

    # ── State per session ──
    stats: dict[str, SessionStats] = {}
    wavs: dict[tuple, WavAccumulator] = {}   # key: (session_id, channel)

    try:
        async for msg in consumer:
            data = msg.value
            event = data.get("event")

            if event != "audio_chunk":
                # Ignore non-audio events that may arrive on this topic
                continue

            session_id = data.get("session_id", "unknown")
            if SESSION_FILTER and session_id != SESSION_FILTER:
                continue

            channel = data.get("channel", "?")          # "input" | "output"
            sample_rate = data.get("sample_rate", 0)
            num_channels = data.get("num_channels", 1)
            sequence = data.get("sequence", 0)
            ts = data.get("timestamp", "")[11:19]
            audio_b64 = data.get("audio", "")

            # ── Decode audio ──
            try:
                audio_bytes = base64.b64decode(audio_b64)
            except Exception as e:
                print(f"  [WARN] base64 decode failed seq={sequence}: {e}")
                continue

            duration_ms = len(audio_bytes) / (sample_rate * num_channels * 2) * 1000

            # ── Print stats ──
            channel_label = "USER " if channel == "input" else "BOT  "
            rate_label = f"{sample_rate//1000}kHz"
            drop_warn = ""
            if session_id in stats:
                last = stats[session_id].last_seq.get(channel, -1)
                if last >= 0 and sequence - last - 1 > 0:
                    drop_warn = f"  *** DROP gap={sequence - last - 1} ***"

            print(
                f"[{ts}]  {session_id[:10]}  {channel_label}  "
                f"{rate_label}  seq={sequence:>5}  "
                f"{len(audio_bytes):>5}B  {duration_ms:>5.1f}ms"
                f"{drop_warn}"
            )

            # ── Update stats ──
            if session_id not in stats:
                stats[session_id] = SessionStats(session_id)
            stats[session_id].record(channel, len(audio_bytes), sample_rate, sequence)

            # ── Save mode: accumulate into WAV writer ──
            if MODE == "save":
                key = (session_id, channel)
                if key not in wavs:
                    filename = os.path.join(OUTPUT_DIR, f"{session_id}_{channel}.wav")
                    wavs[key] = WavAccumulator(filename, sample_rate, num_channels)
                wavs[key].add(audio_bytes, sequence)

    except KeyboardInterrupt:
        pass
    finally:
        await consumer.stop()

        # ── Final summary ──
        print("\n" + "=" * 70)
        print("SUMMARY")
        print("=" * 70)
        for sid, s in stats.items():
            print(f"\nSession: {sid}")
            for ch in ("input", "output"):
                if s.chunks[ch] == 0:
                    continue
                total_bytes = s.bytes[ch]
                sr = s.sample_rate[ch] or 1
                duration = total_bytes / (sr * 1 * 2)
                print(
                    f"  {ch:6s}  chunks={s.chunks[ch]:>5}  "
                    f"bytes={total_bytes:>9,}  "
                    f"duration={duration:.1f}s  "
                    f"drops={s.drops[ch]}"
                )

        # ── Flush WAV files ──
        if MODE == "save" and wavs:
            print("\nWriting WAV files...")
            for wav in wavs.values():
                wav.save()

        print("\nDone.")


if __name__ == "__main__":
    asyncio.run(main())
