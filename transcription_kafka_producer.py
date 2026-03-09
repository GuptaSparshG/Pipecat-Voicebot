# """
# Kafka producer for real-time transcription events.

# Configured for AWS MSK with SASL_SSL + SCRAM-SHA-512 authentication.
# All credentials and config are loaded from environment variables.

# Required .env variables:
#     KAFKA_BOOTSTRAP_SERVERS=broker1:9096,broker2:9096,broker3:9096
#     KAFKA_TRANSCRIPTION_TOPIC=call-transcriptions
#     KAFKA_USERNAME=your-username
#     KAFKA_PASSWORD=your-password
#     KAFKA_SECURITY_PROTOCOL=SASL_SSL
#     KAFKA_SASL_MECHANISM=SCRAM-SHA-512

# Usage:
#     from transcription_kafka_producer import kafka_producer

#     await kafka_producer.start()
#     await kafka_producer.publish(session_id, role, text)
#     await kafka_producer.stop()
# """

# import json
# import logging
# import os
# import ssl
# from datetime import datetime

# from aiokafka import AIOKafkaProducer

# logger = logging.getLogger(__name__)

# # ── All config from environment variables — nothing hardcoded ──
# KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "")
# KAFKA_TOPIC = os.getenv("KAFKA_TRANSCRIPTION_TOPIC", "call-transcriptions")
# KAFKA_USERNAME = os.getenv("KAFKA_USERNAME", "")
# KAFKA_PASSWORD = os.getenv("KAFKA_PASSWORD", "")
# KAFKA_SECURITY_PROTOCOL = os.getenv("KAFKA_SECURITY_PROTOCOL", "SASL_SSL")
# KAFKA_SASL_MECHANISM = os.getenv("KAFKA_SASL_MECHANISM", "SCRAM-SHA-512")
# # Optional: path to custom CA cert if MSK uses private CA
# KAFKA_SSL_CA_FILE = os.getenv("KAFKA_SSL_CA_FILE", "")


# def _create_ssl_context():
#     """Create SSL context for MSK SASL_SSL connection."""
#     ssl_context = ssl.create_default_context()
#     if KAFKA_SSL_CA_FILE:
#         ssl_context.load_verify_locations(KAFKA_SSL_CA_FILE)
#     return ssl_context


# class TranscriptionKafkaProducer:
#     """Async Kafka producer for transcription events (AWS MSK compatible)."""

#     def __init__(self):
#         self._producer: AIOKafkaProducer | None = None
#         self._started = False

#     async def start(self):
#         """Initialize and start the Kafka producer. Call once at server startup."""
#         if not KAFKA_BOOTSTRAP_SERVERS:
#             logger.warning("[Kafka] KAFKA_BOOTSTRAP_SERVERS not set — producer disabled")
#             return

#         if not KAFKA_USERNAME or not KAFKA_PASSWORD:
#             logger.warning("[Kafka] KAFKA_USERNAME or KAFKA_PASSWORD not set — producer disabled")
#             return

#         try:
#             self._producer = AIOKafkaProducer(
#                 bootstrap_servers=KAFKA_BOOTSTRAP_SERVERS,
#                 # ── SASL_SSL Auth for AWS MSK ──
#                 security_protocol=KAFKA_SECURITY_PROTOCOL,
#                 sasl_mechanism=KAFKA_SASL_MECHANISM,
#                 sasl_plain_username=KAFKA_USERNAME,
#                 sasl_plain_password=KAFKA_PASSWORD,
#                 ssl_context=_create_ssl_context(),
#                 # ── Serialization ──
#                 value_serializer=lambda v: json.dumps(v).encode("utf-8"),
#                 key_serializer=lambda k: k.encode("utf-8") if k else None,
#                 # ── Reliability ──
#                 acks="all",
#                 retries=3,
#                 retry_backoff_ms=200,
#                 request_timeout_ms=30000,
#             )
#             await self._producer.start()
#             self._started = True
#             logger.info(
#                 f"[Kafka] Producer started — "
#                 f"brokers={KAFKA_BOOTSTRAP_SERVERS.split(',')[0]}..., "
#                 f"topic={KAFKA_TOPIC}, "
#                 f"auth={KAFKA_SASL_MECHANISM}"
#             )
#         except Exception as e:
#             logger.error(f"[Kafka] Failed to start producer: {e}")
#             self._started = False

#     async def stop(self):
#         """Flush and stop the Kafka producer. Call at server shutdown."""
#         if self._producer and self._started:
#             try:
#                 await self._producer.stop()
#                 logger.info("[Kafka] Producer stopped")
#             except Exception as e:
#                 logger.error(f"[Kafka] Failed to stop producer: {e}")
#             finally:
#                 self._started = False

#     async def publish(self, session_id: str, role: str, text: str, is_interim: bool = False):
#         """
#         Publish a transcription event to Kafka.

#         Args:
#             session_id: The call session ID (used as Kafka key for partition ordering)
#             role: "user" or "assistant"
#             text: The transcription text
#             is_interim: True if partial/interim transcription
#         """
#         if not self._started or not self._producer:
#             return

#         message = {
#             "event": "transcription",
#             "session_id": session_id,
#             "role": role,
#             "text": text,
#             "is_interim": is_interim,
#             "timestamp": datetime.utcnow().isoformat(),
#         }

#         try:
#             await self._producer.send(
#                 KAFKA_TOPIC,
#                 key=session_id,
#                 value=message,
#             )
#         except Exception as e:
#             logger.error(f"[Kafka] Failed to publish transcription for session {session_id}: {e}")

#     async def publish_session_event(self, session_id: str, event_type: str, metadata: dict = None):
#         """
#         Publish session lifecycle events (started, ended) to Kafka.

#         Args:
#             session_id: The call session ID
#             event_type: "session_started" or "session_ended"
#             metadata: Optional dict with extra info (type, identifier, phone, etc.)
#         """
#         if not self._started or not self._producer:
#             return

#         message = {
#             "event": event_type,
#             "session_id": session_id,
#             "timestamp": datetime.utcnow().isoformat(),
#             **(metadata or {}),
#         }

#         try:
#             await self._producer.send(
#                 KAFKA_TOPIC,
#                 key=session_id,
#                 value=message,
#             )
#             logger.info(f"[Kafka] Published {event_type} for session {session_id}")
#         except Exception as e:
#             logger.error(f"[Kafka] Failed to publish {event_type} for session {session_id}: {e}")


# # ── Singleton instance ──
# kafka_producer = TranscriptionKafkaProducer()


##########


"""
Kafka producer for real-time transcription events.

Supports two modes controlled by a single .env flag:

  KAFKA_LOCAL=true  → connects to localhost:9092, no auth (Docker/dev)
  KAFKA_LOCAL=false → connects to MSK with SASL_SSL + SCRAM-SHA-512 (production)

Required .env:
    KAFKA_ENABLED=true                  # Set false to disable Kafka entirely
    KAFKA_LOCAL=true                    # true = local Docker, false = MSK

    # Only needed when KAFKA_LOCAL=false (MSK production):
    KAFKA_BOOTSTRAP_SERVERS=broker1:9096,broker2:9096,broker3:9096
    KAFKA_TRANSCRIPTION_TOPIC=call-transcriptions
    KAFKA_USERNAME=your-username
    KAFKA_PASSWORD=your-password
    KAFKA_SECURITY_PROTOCOL=SASL_SSL
    KAFKA_SASL_MECHANISM=SCRAM-SHA-512
"""

import base64
import json
import logging
import os
import re
import ssl
from datetime import datetime
from typing import Tuple

from aiokafka import AIOKafkaProducer

logger = logging.getLogger(__name__)

# ── Master switches ──
KAFKA_ENABLED = os.getenv("KAFKA_ENABLED", "false").lower() == "true"
KAFKA_LOCAL = os.getenv("KAFKA_LOCAL", "false").lower() == "true"

# ── Local config (used when KAFKA_LOCAL=true) ──
KAFKA_LOCAL_BOOTSTRAP = os.getenv("KAFKA_LOCAL_BOOTSTRAP_SERVERS", "localhost:9092")

# ── MSK config (used when KAFKA_LOCAL=false) ──
KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "")
KAFKA_SECURITY_PROTOCOL = os.getenv("KAFKA_SECURITY_PROTOCOL", "SASL_SSL")
KAFKA_SASL_MECHANISM = os.getenv("KAFKA_SASL_MECHANISM", "SCRAM-SHA-512")
KAFKA_SSL_CA_FILE = os.getenv("KAFKA_SSL_CA_FILE", "")

# ── Auth: KAFKA_JAAS_CONFIG takes priority over individual username/password vars ──
# Same env var used by the Java/Spring service (sasl.jaas.config).
# Format: org.apache.kafka.common.security.scram.ScramLoginModule required username="u" password="p";
KAFKA_JAAS_CONFIG = os.getenv("KAFKA_JAAS_CONFIG", "")
KAFKA_USERNAME = os.getenv("KAFKA_USERNAME", "")
KAFKA_PASSWORD = os.getenv("KAFKA_PASSWORD", "")

# ── Shared config ──
KAFKA_TOPIC = os.getenv("KAFKA_TRANSCRIPTION_TOPIC", "pc-transcriptions")
KAFKA_AUDIO_TOPIC = os.getenv("KAFKA_AUDIO_TOPIC", "call-audio")


def _parse_jaas_config(jaas: str) -> Tuple[str, str]:
    """Extract username and password from a sasl.jaas.config string."""
    username = re.search(r'username=["\']([^"\']+)["\']', jaas)
    password = re.search(r'password=["\']([^"\']+)["\']', jaas)
    return (
        username.group(1) if username else "",
        password.group(1) if password else "",
    )


def _resolve_credentials() -> Tuple[str, str]:
    """Return (username, password) — jaas config string takes priority."""
    if KAFKA_JAAS_CONFIG:
        u, p = _parse_jaas_config(KAFKA_JAAS_CONFIG)
        if u and p:
            return u, p
        logger.warning("[Kafka] KAFKA_JAAS_CONFIG set but could not parse username/password — falling back to KAFKA_USERNAME/KAFKA_PASSWORD")
    return KAFKA_USERNAME, KAFKA_PASSWORD


def _create_ssl_context():
    """Create SSL context for MSK SASL_SSL connection."""
    ssl_context = ssl.create_default_context()
    if KAFKA_SSL_CA_FILE:
        ssl_context.load_verify_locations(KAFKA_SSL_CA_FILE)
    return ssl_context


class TranscriptionKafkaProducer:
    """Async Kafka producer for transcription events."""

    def __init__(self):
        self._producer: AIOKafkaProducer | None = None
        self._started = False

    async def start(self):
        """Initialize and start the Kafka producer. Call once at server startup."""

        # ── Gate: skip entirely if Kafka is disabled ──
        if not KAFKA_ENABLED:
            logger.info("[Kafka] KAFKA_ENABLED=false — producer disabled")
            return

        try:
            # ── Common config for both modes ──
            producer_kwargs = {
                "value_serializer": lambda v: json.dumps(v).encode("utf-8"),
                "key_serializer": lambda k: k.encode("utf-8") if k else None,
                "request_timeout_ms": 30000,
            }

            if KAFKA_LOCAL:
                # ── Local Docker Kafka — no auth ──
                producer_kwargs["bootstrap_servers"] = KAFKA_LOCAL_BOOTSTRAP
                mode_label = f"LOCAL ({KAFKA_LOCAL_BOOTSTRAP}, no auth)"
            else:
                # ── MSK production — SASL_SSL auth ──
                if not KAFKA_BOOTSTRAP_SERVERS:
                    logger.warning("[Kafka] KAFKA_LOCAL=false but KAFKA_BOOTSTRAP_SERVERS not set — producer disabled")
                    return

                username, password = _resolve_credentials()
                if not username or not password:
                    logger.warning("[Kafka] No credentials found — set KAFKA_JAAS_CONFIG or KAFKA_USERNAME/KAFKA_PASSWORD — producer disabled")
                    return

                producer_kwargs["bootstrap_servers"] = KAFKA_BOOTSTRAP_SERVERS
                producer_kwargs["security_protocol"] = KAFKA_SECURITY_PROTOCOL
                producer_kwargs["sasl_mechanism"] = KAFKA_SASL_MECHANISM
                producer_kwargs["sasl_plain_username"] = username
                producer_kwargs["sasl_plain_password"] = password
                producer_kwargs["ssl_context"] = _create_ssl_context()
                auth_source = "jaas_config" if KAFKA_JAAS_CONFIG else "env_vars"
                mode_label = f"MSK ({KAFKA_BOOTSTRAP_SERVERS.split(',')[0]}..., {KAFKA_SASL_MECHANISM}, auth={auth_source})"

            self._producer = AIOKafkaProducer(**producer_kwargs)
            await self._producer.start()
            self._started = True
            logger.info(f"[Kafka] Producer started — mode={mode_label}, topic={KAFKA_TOPIC}")

        except Exception as e:
            logger.error(f"[Kafka] Failed to start producer: {e}")
            self._started = False

    async def stop(self):
        """Flush and stop the Kafka producer. Call at server shutdown."""
        if self._producer and self._started:
            try:
                await self._producer.stop()
                logger.info("[Kafka] Producer stopped")
            except Exception as e:
                logger.error(f"[Kafka] Failed to stop producer: {e}")
            finally:
                self._started = False

    async def publish(self, session_id: str, role: str, text: str, is_interim: bool = False):
        """
        Publish a transcription event to Kafka.

        Args:
            session_id: The call session ID (used as Kafka key for partition ordering)
            role: "user" or "assistant"
            text: The transcription text
            is_interim: True if partial/interim transcription
        """
        if not self._started or not self._producer:
            return

        message = {
            "event": "transcription",
            "session_id": session_id,
            "role": role,
            "text": text,
            "is_interim": is_interim,
            "timestamp": datetime.utcnow().isoformat(),
        }

        try:
            await self._producer.send(
                KAFKA_TOPIC,
                key=session_id,
                value=message,
            )
        except Exception as e:
            logger.error(f"[Kafka] Failed to publish transcription for session {session_id}: {e}")

    async def publish_audio_stream_event(
        self,
        session_id: str,
        event_type: str,
        input_sample_rate: int = 8000,
        output_sample_rate: int = 24000,
        num_channels: int = 1,
    ):
        """
        Publish stream lifecycle events to the audio Kafka topic.

        Args:
            session_id:          Call session ID
            event_type:          "stream_started" or "stream_ended"
            input_sample_rate:   User audio rate (8000 for Genesys/Twilio, 16000 for Web)
            output_sample_rate:  Bot TTS audio rate (always 24000 for Azure)
            num_channels:        Audio channels (typically 1)
        """
        if not self._started or not self._producer:
            return

        message = {
            "event": event_type,
            "session_id": session_id,
            "sample_rate": output_sample_rate,      # primary rate (bot output)
            "input_sample_rate": input_sample_rate,
            "output_sample_rate": output_sample_rate,
            "num_channels": num_channels,
            "encoding": "pcm_s16le",
            "timestamp": datetime.utcnow().isoformat(),
        }

        try:
            await self._producer.send(
                KAFKA_AUDIO_TOPIC,
                key=session_id,
                value=message,
            )
            logger.info(f"[Kafka] Published {event_type} for session {session_id}")
        except Exception as e:
            logger.error(f"[Kafka] Failed to publish {event_type} for session {session_id}: {e}")

    async def publish_audio(
        self,
        session_id: str,
        channel: str,
        audio: bytes,
        sample_rate: int,
        num_channels: int,
        sequence: int,
    ):
        """
        Publish a raw PCM audio chunk to the audio Kafka topic.

        Args:
            session_id:   Call session ID (Kafka partition key for ordering)
            channel:      "input"  = user audio (8 kHz from Genesys)
                          "output" = bot TTS audio (24 kHz)
            audio:        Raw 16-bit little-endian PCM bytes
            sample_rate:  Samples per second (8000 or 24000)
            num_channels: Number of audio channels (typically 1)
            sequence:     Monotonically increasing counter per channel per session
        """
        if not self._started or not self._producer:
            return

        message = {
            "event": "audio_chunk",
            "session_id": session_id,
            "channel": channel,
            "sample_rate": sample_rate,
            "num_channels": num_channels,
            "bit_depth": 16,
            "sequence": sequence,
            "audio": base64.b64encode(audio).decode("ascii"),
            "timestamp": datetime.utcnow().isoformat(),
        }

        try:
            await self._producer.send(
                KAFKA_AUDIO_TOPIC,
                key=session_id,
                value=message,
            )
        except Exception as e:
            logger.error(
                f"[Kafka] Failed to publish audio chunk "
                f"session={session_id} channel={channel} seq={sequence}: {e}"
            )

    async def publish_session_event(self, session_id: str, event_type: str, metadata: dict = None):
        """
        Publish session lifecycle events (started, ended) to Kafka.

        Args:
            session_id: The call session ID
            event_type: "session_started" or "session_ended"
            metadata: Optional dict with extra info (type, identifier, phone, etc.)
        """
        if not self._started or not self._producer:
            return

        message = {
            "event": event_type,
            "session_id": session_id,
            "timestamp": datetime.utcnow().isoformat(),
            **(metadata or {}),
        }

        try:
            await self._producer.send(
                KAFKA_TOPIC,
                key=session_id,
                value=message,
            )
            logger.info(f"[Kafka] Published {event_type} for session {session_id}")
        except Exception as e:
            logger.error(f"[Kafka] Failed to publish {event_type} for session {session_id}: {e}")


# ── Singleton instance ──
kafka_producer = TranscriptionKafkaProducer()