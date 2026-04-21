import asyncio
import audioop
import json
import os
import sys
import time
import uuid
import wave
from datetime import datetime

from dotenv import load_dotenv
from loguru import logger

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.audio.interruptions.min_words_interruption_strategy import MinWordsInterruptionStrategy
from pipecat.frames.frames import LLMRunFrame, LLMMessagesAppendFrame, OutputAudioRawFrame, UserSpeakingFrame, UserStartedSpeakingFrame, UserStoppedSpeakingFrame, BotStartedSpeakingFrame, BotStoppedSpeakingFrame
from pipecat.audio.mixers.soundfile_mixer import SoundfileMixer
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.processors.transcript_processor import TranscriptProcessor
from pipecat.serializers.genesys import GenesysAudioHookSerializer
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.llm_service import FunctionCallParams

from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

from metrics_tracker import TurnTracker
from metrics_collector import MetricsCollector, wrap_tool
from logs_payload import dump_session_logs
from audio_upload_util import AudioUploader
from session_registry import session_registry
from salesforce_client import call_salesforce_case_update

from pipecat_config import (
    HUMAN_TRANSFER_TOOL_SCHEMA,
    DISCONNECT_TOOL_SCHEMA,
    PLAY_AUDIO_TOOL_SCHEMA,
    UPDATE_CALL_DATA_TOOL_SCHEMA,
    load_config_from_redis,
    build_pipecat_tools_from_redis,
    build_redis_tool_handler,
    sanitize_tool_name,
    pre_fetch_caller_data,
)
from routing_enums import INTENT_SKILL_MAP, INTENT_TRANSFER_REASON_MAP, CallCategory, TransferReason, resolve_disposition
from pipeline_factory import build_pipeline_from_config, AudioInputGate
# from worker_helper import build_retrieve_booking_handler

# ──────────────────────────────────────────────────────────────
# [CHANGE] Import WebSocket broadcaster + pipeline observer
# ──────────────────────────────────────────────────────────────
from transcription_broadcaster import broadcaster, TranscriptionBroadcastObserver
from pipecat.observers.base_observer import BaseObserver


# ──────────────────────────────────────────────────────────────
# [CHANGE] Import Kafka producer for real-time transcription
# ──────────────────────────────────────────────────────────────
from transcription_kafka_producer import kafka_producer
from audio_stream_processor import AudioStreamProcessor

load_dotenv(override=True)
logger.remove(0)
logger.add(sys.stderr, level="INFO", filter=lambda record: record["name"] != "pipecat.serializers.genesys")
logger.add("debug.log", level="DEBUG", rotation="10 MB", retention="1 week")



########################################################################
# ──────────────────────────────────────────────────────────────
# ─── OpenTelemetry ───
# ──────────────────────────────────────────────────────────────

import logging as _logging
_stdlib_bridge = _logging.getLogger("bot_fast_api")

def _loguru_to_otel(message):
    record = message.record
    level_name = record["level"].name
    stdlib_level = getattr(_logging, level_name, _logging.INFO)
    _stdlib_bridge.log(stdlib_level, record["message"])

logger.add(_loguru_to_otel, level="INFO", format="{message}")

#########################################################################

# ──────────────────────────────────────────────────────────────
# Module-level WAV cache — loaded once at import time.
# Avoids 100–500ms blocking disk I/O per tool call.
# ──────────────────────────────────────────────────────────────
_HOLD_MUSIC_PCM_CACHE: dict[str, bytes] = {}  # path → raw 16-bit mono PCM


def _get_cached_wav_pcm(hold_music_path: str, output_sample_rate: int = 24000) -> bytes:
    """Return pre-loaded PCM bytes for *hold_music_path*, loading on first call."""
    key = f"{hold_music_path}:{output_sample_rate}"
    if key not in _HOLD_MUSIC_PCM_CACHE:
        if not os.path.isfile(hold_music_path):
            logger.error(f"[hold_music] WAV file not found at startup: {hold_music_path}")
            _HOLD_MUSIC_PCM_CACHE[key] = b""
        else:
            _HOLD_MUSIC_PCM_CACHE[key] = _load_wav_pcm(hold_music_path, output_sample_rate)
            logger.info(f"[hold_music] Cached {len(_HOLD_MUSIC_PCM_CACHE[key])} bytes from {hold_music_path}")
    return _HOLD_MUSIC_PCM_CACHE[key]

for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
    if not os.getenv(var):
        raise EnvironmentError(f"Environment variable {var} not set!")

# S3 audio buffer size — 5MB matches S3 minimum multipart chunk size
AUDIO_BUFFER_SIZE = 5 * 1024 * 1024
# S3 key prefix for audio recordings (picked from .env)
S3_KEY_PREFIX = os.getenv("S3_KEY_PREFIX", "conversations")
IDLE_TIMEOUT_SECS = int(os.getenv("IDLE_TIMEOUT_SECS", "60"))
# logger.info(f"IDLE_TIMEOUT_SECS loaded: {IDLE_TIMEOUT_SECS}")


class BotSpeakingObserver(BaseObserver):
    """Sets bot_stopped_event when BotStoppedSpeakingFrame passes through (used by transfer/disconnect).
    Also opens audio_gate on the FIRST BotStartedSpeakingFrame (greeting has started — user can speak).
    Sets/clears bot_speaking_event to allow hold music to pause during bot speech.

    Nudge state refs (all single-element lists for nonlocal mutation across closure boundary):
      - bot_busy_ref:       [bool]  — set True on BotStartedSpeakingFrame, False on BotStoppedSpeakingFrame
      - bot_busy_since_ref: [float] — stamped with time.monotonic() when bot_busy set True
      - last_user_speech_ref: [float] — stamped on UserStartedSpeakingFrame (VAD, no transcript lag)
      - nudge_count_ref:    [int]   — reset to 0 on UserStartedSpeakingFrame
      - user_speaking_ref:  [bool]  — True while VAD detects user speech, prevents nudge mid-speech
    """

    def __init__(self, bot_stopped_event: asyncio.Event, audio_gate=None, bot_speaking_event: asyncio.Event = None,
                 whatsapp_music_stop_ref: list = None, bot_busy_ref: list = None,
                 bot_busy_since_ref: list = None, last_user_speech_ref: list = None,
                 nudge_count_ref: list = None, user_speaking_ref: list = None):
        super().__init__()
        self._stopped = bot_stopped_event
        self._speaking = bot_speaking_event
        self._audio_gate = audio_gate
        self._gate_opened = False  # latch — opens only once (greeting turn)
        self._whatsapp_music_stop_ref = whatsapp_music_stop_ref
        self._bot_busy_ref = bot_busy_ref
        self._bot_busy_since_ref = bot_busy_since_ref
        self._last_user_speech_ref = last_user_speech_ref
        self._nudge_count_ref = nudge_count_ref
        self._user_speaking_ref = user_speaking_ref

    async def on_push_frame(self, src, dst, frame, direction, timestamp):
        if isinstance(frame, BotStartedSpeakingFrame):
            if self._speaking:
                self._speaking.set()
            # Mark bot as busy immediately on first audio frame — no transcript lag
            if self._bot_busy_ref is not None:
                self._bot_busy_ref[0] = True
                if self._bot_busy_since_ref is not None:
                    self._bot_busy_since_ref[0] = time.monotonic()
            # NOTE: do NOT set whatsapp_music_stop_ref here.
            # The music loop pauses automatically via bot_speaking_event.is_set() — it does
            # not need to be permanently stopped on every bot speech. Permanent stop is
            # handled exclusively by transfer_to_agent / disconnect_call handlers, and by
            # _wrap_handler_with_mixer when a new tool call takes over audio.
            if self._audio_gate and not self._gate_opened:
                self._gate_opened = True
                asyncio.create_task(self._open_gate_after_delay(8))
        elif isinstance(frame, BotStoppedSpeakingFrame):
            if self._speaking:
                self._speaking.clear()
            self._stopped.set()
            # Bot finished speaking — start the silence clock NOW (frame-based, no transcript lag)
            if self._bot_busy_ref is not None:
                self._bot_busy_ref[0] = False
            if self._last_user_speech_ref is not None:
                self._last_user_speech_ref[0] = time.monotonic()
            logger.debug("[BotSpeakingObserver] BotStoppedSpeakingFrame — silence clock started")
        elif isinstance(frame, UserStartedSpeakingFrame):
            # VAD fired — user started speaking right now, no transcript lag
            # Reset nudge state immediately so on_idle_timeout doesn't fire mid-speech
            now = time.monotonic()
            if self._user_speaking_ref is not None:
                self._user_speaking_ref[0] = True
            if self._last_user_speech_ref is not None:
                self._last_user_speech_ref[0] = now
            if self._nudge_count_ref is not None:
                self._nudge_count_ref[0] = 0
            if self._bot_busy_ref is not None:
                self._bot_busy_ref[0] = True
            if self._bot_busy_since_ref is not None:
                self._bot_busy_since_ref[0] = now
            logger.debug("[BotSpeakingObserver] UserStartedSpeakingFrame — nudge state reset, user speaking flagged")
        elif isinstance(frame, UserStoppedSpeakingFrame):
            if self._user_speaking_ref is not None:
                self._user_speaking_ref[0] = False
            # Reset silence clock from the moment the user stopped speaking —
            # this prevents on_idle_timeout firing immediately if the bot takes
            # time to process the utterance before BotStartedSpeakingFrame arrives.
            if self._last_user_speech_ref is not None:
                self._last_user_speech_ref[0] = time.monotonic()
            logger.debug("[BotSpeakingObserver] UserStoppedSpeakingFrame — user speaking flag cleared, silence clock reset")

    async def _open_gate_after_delay(self, seconds: int):
        await asyncio.sleep(seconds)
        if self._audio_gate:
            self._audio_gate.open()
            logger.info(f"[BotSpeakingObserver] Gate opened after {seconds}s delay")


def _wrap_handler_with_mixer(handler, task_ref: list, hold_music_path: str = "", bot_speaking_event: asyncio.Event = None, whatsapp_music_stop_ref: list = None, bot_busy_ref: list = None, bot_busy_since_ref: list = None):
    """Wrap a tool handler so hold music plays after the preceding TTS (e.g. MSG_HOLD_SHORT)
    finishes and stops once the bot begins speaking the tool result.

    Design:
    - HTTP call starts immediately as a background task — no latency penalty from the TTS guard.
    - Phase 1: wait briefly for in-flight TTS to START (covers the race where RESPONSE_DONE fires
      before BotStartedSpeakingFrame — Azure fires the function call before TTS audio begins).
    - Phase 2: wait for in-flight TTS to FINISH before starting music.
    - Music starts only after preceding TTS is fully done — no overlap, no music-before-message.
    - bot_busy_ref is held True for the full tool processing window (Phase 2 end → result TTS
      start) so the nudge timer cannot fire during tool HTTP call execution.
    - _bot_spoke_monitor created after Phase 2 so it captures only the result speech, not
      MSG_HOLD_SHORT. Used in finally to stop music without a stale 5-second hang.
    """
    async def wrapper(params: FunctionCallParams):
        # Stop any persistent WhatsApp hold music — this tool is taking over audio
        if whatsapp_music_stop_ref and whatsapp_music_stop_ref[0]:
            whatsapp_music_stop_ref[0].set()
            logger.info("[hold_music] Stopped persistent WhatsApp music — new tool call starting")

        # Start the HTTP call immediately as a background task so it runs in parallel
        # with the TTS guard below. No latency penalty for waiting on MSG_HOLD_SHORT.
        _http_task = asyncio.create_task(handler(params))

        # Phase 1: wait briefly for in-flight TTS to START.
        # RESPONSE_DONE fires before BotStartedSpeakingFrame — if we skip straight to Phase 2
        # the is_set() check would be False and music would start before MSG_HOLD_SHORT plays.
        if bot_speaking_event and not bot_speaking_event.is_set():
            try:
                await asyncio.wait_for(bot_speaking_event.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass  # no TTS started within 2s — proceed (LLM may have skipped MSG_HOLD_SHORT)

        # Phase 2: wait for in-flight TTS to FINISH before starting music.
        if bot_speaking_event and bot_speaking_event.is_set():
            deadline = asyncio.get_event_loop().time() + 10.0
            while bot_speaking_event.is_set():
                if asyncio.get_event_loop().time() > deadline:
                    logger.warning("[hold_music] Timeout waiting for in-flight speech to finish — starting music anyway")
                    break
                await asyncio.sleep(0.020)
            logger.info("[hold_music] In-flight speech finished — starting hold music now")

        # Mark bot as busy for the HTTP processing window.
        # BotStoppedSpeakingFrame (MSG_HOLD_SHORT end) clears _bot_busy, leaving a gap where
        # the nudge timer could fire during tool HTTP call execution. Holding it True here
        # blocks nudges until BotStartedSpeakingFrame fires for the result TTS — at which
        # point BotSpeakingObserver takes over and manages _bot_busy normally.
        # The finally block clears it as a fallback in case result TTS never fires.
        if bot_busy_ref:
            bot_busy_ref[0] = True
            if bot_busy_since_ref:
                bot_busy_since_ref[0] = time.monotonic()
            logger.debug("[hold_music] bot_busy set True — tool HTTP in flight, nudge suppressed")

        # One-shot monitor: latches the NEXT time bot_speaking_event is set after music starts.
        # Created here (after MSG_HOLD_SHORT cleared) so it only captures the result speech.
        # In finally we check .done() instead of calling wait() blind, which would hang for
        # up to 5 seconds if the bot already spoke and stopped before _http_task returned.
        _bot_spoke_monitor = asyncio.create_task(bot_speaking_event.wait()) if bot_speaking_event else None

        _stop = asyncio.Event()
        _music_task = None
        if task_ref[0] and hold_music_path:
            _music_task = asyncio.create_task(
                _stream_hold_music_loop(task_ref, hold_music_path, _stop, bot_speaking_event=bot_speaking_event)
            )
        try:
            await _http_task
        finally:
            # Stop music once the bot has started speaking the tool result.
            # _bot_spoke_monitor.done() == True means bot already started speaking at some
            # point after music started (and may have finished before we got here) — stop immediately.
            # _bot_spoke_monitor.done() == False means LLM is still processing — wait up to 5s.
            if _bot_spoke_monitor:
                try:
                    if not _bot_spoke_monitor.done():
                        await asyncio.wait_for(_bot_spoke_monitor, timeout=5.0)
                except asyncio.TimeoutError:
                    logger.warning("[hold_music] Timeout waiting for bot to start speaking — stopping music anyway")
                except asyncio.CancelledError:
                    pass
                finally:
                    if not _bot_spoke_monitor.done():
                        _bot_spoke_monitor.cancel()
                        try:
                            await _bot_spoke_monitor
                        except (asyncio.CancelledError, Exception):
                            pass
            elif bot_speaking_event:
                try:
                    await asyncio.wait_for(bot_speaking_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    logger.warning("[hold_music] Timeout waiting for bot to start speaking — stopping music anyway")
            _stop.set()
            if _music_task:
                _music_task.cancel()
                try:
                    await _music_task
                except asyncio.CancelledError:
                    pass
            # Fallback: clear bot_busy if result TTS never started (e.g. tool error, LLM skip).
            # In the normal path BotStartedSpeakingFrame already set it True again, so this
            # only matters when the LLM produces no speech after the tool result.
            if bot_busy_ref and not (bot_speaking_event and bot_speaking_event.is_set()):
                bot_busy_ref[0] = False
                logger.debug("[hold_music] bot_busy cleared in fallback — no result TTS detected")
    return wrapper



def _make_persistent_music_handler(handler, task_ref: list, hold_music_path: str, bot_speaking_event: asyncio.Event, whatsapp_music_stop_ref: list):
    """Wrap send_whatsapp_message so music starts after the bot finishes speaking the post-tool response.

    Unlike _wrap_handler_with_mixer, music is NOT stopped when the handler returns.
    It runs until whatsapp_music_stop_ref[0] is set externally (by transfer, disconnect, or a new tool call).
    Pauses automatically during any future bot speech (e.g. MSG_HOLD_SHORT). Resumes when bot stops.

    Music is intentionally delayed until AFTER the bot finishes speaking the Step B confirmation message
    ("I'm waiting for your PNR on WhatsApp..."), so music begins at the true start of the silent wait window.
    """
    async def wrapper(params: FunctionCallParams):
        # Create a fresh stop event for this WhatsApp music session
        stop_event = asyncio.Event()
        whatsapp_music_stop_ref[0] = stop_event

        # Run the HTTP call first
        await handler(params)

        # Wait for the LLM to start speaking its post-tool response (covers LLM processing latency)
        if bot_speaking_event:
            try:
                await asyncio.wait_for(bot_speaking_event.wait(), timeout=5.0)
                logger.info("[hold_music] WhatsApp: bot started speaking post-tool response — waiting for it to finish")
            except asyncio.TimeoutError:
                logger.info("[hold_music] WhatsApp: bot did not start speaking within 5s — starting music anyway")

            # Now wait for the bot to finish speaking before starting music
            deadline = asyncio.get_event_loop().time() + 15.0
            while bot_speaking_event.is_set():
                if asyncio.get_event_loop().time() > deadline:
                    logger.warning("[hold_music] WhatsApp: timeout waiting for bot to stop speaking — starting music anyway")
                    break
                await asyncio.sleep(0.020)
            logger.info("[hold_music] WhatsApp: bot finished speaking — starting persistent hold music now")

        if task_ref[0] and hold_music_path:
            asyncio.create_task(
                _stream_hold_music_loop(task_ref, hold_music_path, stop_event, bot_speaking_event=bot_speaking_event)
            )
            logger.info("[hold_music] Persistent WhatsApp hold music started")
        # Do NOT stop music here — it persists until whatsapp_music_stop_ref[0].set() is called
    return wrapper


def _load_wav_pcm(hold_music_path: str, output_sample_rate: int) -> bytes:
    """Load and process WAV to raw 16-bit mono PCM. Runs in a thread executor."""
    with wave.open(hold_music_path, "rb") as wf:
        src_rate = wf.getframerate()
        src_channels = wf.getnchannels()
        src_width = wf.getsampwidth()
        raw_pcm = wf.readframes(wf.getnframes())
    if src_channels == 2:
        raw_pcm = audioop.tomono(raw_pcm, src_width, 0.5, 0.5)
    if src_rate != output_sample_rate:
        raw_pcm, _ = audioop.ratecv(raw_pcm, src_width, 1, src_rate, output_sample_rate, None)
    if src_width != 2:
        raw_pcm = audioop.lin2lin(raw_pcm, src_width, 2)
    return raw_pcm


def _ensure_mixer_wav(src_path: str, target_rate: int = 24000) -> str:
    """Return path to a mono 16-bit WAV at target_rate, converting src_path once if needed."""
    out_path = src_path.rsplit(".", 1)[0] + f"_mixer_{target_rate}.wav"
    if not os.path.isfile(out_path):
        pcm = _load_wav_pcm(src_path, target_rate)
        with wave.open(out_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(target_rate)
            wf.writeframes(pcm)
    return out_path


async def _stream_hold_music_loop(task_ref: list, hold_music_path: str, stop_event: asyncio.Event, bot_speaking_event: asyncio.Event = None, output_sample_rate: int = 24000):
    """Stream hold music in a loop until stop_event is set. Fire-and-forget via asyncio.create_task().

    Uses the module-level WAV cache — no disk I/O on hot path.
    Automatically pauses when bot_speaking_event is set (bot is speaking) and resumes when cleared.
    """
    task = task_ref[0]
    if task is None:
        logger.warning("[hold_music] Task not ready — cannot stream hold music")
        return
    try:
        # Retrieve pre-loaded PCM from module-level cache (sync, no I/O on hot path)
        raw_pcm = _get_cached_wav_pcm(hold_music_path, output_sample_rate)
        if not raw_pcm:
            logger.error(f"[hold_music] Empty PCM cache for {hold_music_path} — aborting")
            return
        if stop_event.is_set():
            return  # cancelled before we started

        chunk_bytes = output_sample_rate * 2 * 20 // 1000  # 20ms @ 16-bit mono
        logger.info("[hold_music] Starting hold music loop")
        while not stop_event.is_set():
            for i in range(0, len(raw_pcm), chunk_bytes):
                if stop_event.is_set():
                    return
                if bot_speaking_event and bot_speaking_event.is_set():
                    await asyncio.sleep(0.020)  # bot is speaking — pause music, do not push frames
                    continue
                chunk = raw_pcm[i:i + chunk_bytes]
                if chunk:
                    frame = OutputAudioRawFrame(audio=chunk, sample_rate=output_sample_rate, num_channels=1)
                    await task.queue_frame(frame)
                await asyncio.sleep(0.020)
        logger.info("[hold_music] Hold music loop stopped")
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.error(f"[hold_music] Streaming error: {e}")


############# MAKE Transfer while sending Intent ################

def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer, call_data: dict, bot_stopped_speaking: asyncio.Event, task_ref: list = None, hold_music_path: str = "", whatsapp_music_stop_ref: list = None, turn_tracker=None, bot_speaking: asyncio.Event = None, audio_gate=None, llm=None):
    async def transfer_to_agent(params: FunctionCallParams):
        start_time = datetime.utcnow()
        # Stop persistent WhatsApp hold music if running
        if whatsapp_music_stop_ref and whatsapp_music_stop_ref[0]:
            whatsapp_music_stop_ref[0].set()
            logger.info("[transfer_to_agent] Stopped persistent WhatsApp music")
        reason = params.arguments.get("reason", "Customer requested a human agent")
        intent = params.arguments.get("intent", "Other_Query")
        language = params.arguments.get("language", "English")
        pnr = params.arguments.get("pnr", "") or ""
        first_name = params.arguments.get("FirstName", "") or ""
        last_name = params.arguments.get("LastName", "") or ""
        category = params.arguments.get("Category", "") or ""
        sub_category = params.arguments.get("Sub_Category", "") or ""
        reasons = params.arguments.get("Reasons", "") or ""

        # Validate intent against INTENT_SKILL_MAP; fall back to Default if unknown
        if intent not in INTENT_SKILL_MAP:
            logger.warning(f"[transfer_to_agent] Unknown intent '{intent}', defaulting to Default")
            intent = "Other_Query"

        category, sub_category, reasons = resolve_disposition(intent, category, sub_category, reasons)

        routing = INTENT_SKILL_MAP[intent]
        queue = routing["Queue"].value
        skill = routing["Skill"].value
        queue_name = routing["QueueName"]

        logger.info(f"[transfer_to_agent] reason='{reason}', intent='{intent}', Queue='{queue}', Skill='{skill}'")
        print(f"[transfer_to_agent] >>> TRANSFER TRIGGERED | reason='{reason}' | intent='{intent}' | Queue='{queue}' | Skill='{skill}'", flush=True)

        # Capture call_data immediately — before any awaits — so on_pipeline_finished
        # always sees the intent even if the pipeline tears down during the handler.
        _reason_category, _reason_detail = INTENT_TRANSFER_REASON_MAP.get(
            intent, (CallCategory.COMMUNICATION_FAILURE, TransferReason.OTHER)
        )
        call_data["intents"] = [intent]
        call_data["human_transfer"] = True
        call_data["transfer_reason_category"] = _reason_category.value
        call_data["transfer_reason"] = _reason_detail.value
        call_data["transfer_triggered_at"] = datetime.utcnow()
        call_data["PNR"] = pnr
        call_data["FirstName"] = first_name
        call_data["LastName"] = last_name
        call_data["Language"] = language
        call_data["Category"] = category
        call_data["Sub_Category"] = sub_category
        call_data["Reasons"] = reasons
        call_data["LOB_Queue__c"] = queue_name
        # Close audio gate + pause Azure audio input — two-layer block during farewell + transfer.
        # Gate drops InputAudioRawFrame at pipeline level; set_audio_input_paused stops frames
        # reaching Azure's VAD over the WebSocket. Together they prevent interruption and
        # stale user speech from triggering a new LLM turn after the tool fires.
        if audio_gate:
            audio_gate.close()
        if hasattr(llm, 'set_audio_input_paused'):
            llm.set_audio_input_paused(True)
        logger.info("[transfer_to_agent] Audio gate closed + Azure audio paused — user input fully blocked during transfer")
        # HARD RULE: farewell message MUST be fully spoken before transfer is sent.
        # bot_stopped_speaking fires when BotStoppedSpeakingFrame passes through the pipeline.
        # No music. No result_callback (would trigger a second LLM message via response.create()).
        # Check if TTS already finished before the handler started — but ONLY if bot is not
        # currently speaking. If bot_speaking is set, TTS is actively playing right now and
        # bot_stopped_speaking is stale from the previous turn. Trusting it would cut the message off.
        bot_is_currently_speaking = bot_speaking and bot_speaking.is_set()
        tts_already_done = bot_stopped_speaking.is_set() and not bot_is_currently_speaking
        bot_stopped_speaking.clear()

        if tts_already_done:
            # Transfer message TTS completed before handler started — proceed immediately.
            logger.info("[transfer_to_agent] TTS already complete before handler started — skipping wait")
        else:
            # TTS still in progress — two-stage wait: start → finish.
            # Step 1 — wait for TTS to START (guards against stale bot_stopped_speaking from a prior turn).
            if bot_speaking:
                try:
                    await asyncio.wait_for(bot_speaking.wait(), timeout=5.0)
                    logger.info("[transfer_to_agent] Transfer message started speaking — waiting for finish")
                except asyncio.TimeoutError:
                    logger.warning("[transfer_to_agent] Transfer message never started within 5s — proceeding anyway")
            # Step 2 — wait for TTS to FINISH before sending the Genesys transfer.
            try:
                await asyncio.wait_for(bot_stopped_speaking.wait(), timeout=10.0)
                logger.info("[transfer_to_agent] Bot finished speaking — sending transfer")
            except asyncio.TimeoutError:
                logger.warning("[transfer_to_agent] Timeout waiting for bot to stop speaking — sending transfer anyway")

        # Set output variables — Genesys Architect flow reads these
        output_vars = {
            "Agent_Transfer": "true",
            "Queue": queue,
            "Skill": skill,
            "Language": language,
            "PNR": pnr,
            "FirstName": first_name,
            "LastName": last_name,
        }

        print(f"[transfer_to_agent] Output variables set for transfer: {output_vars}")

        serializer.set_output_variables(output_vars)

        # Send disconnect with output_variables so Architect can route
        disconnect_msg = serializer.create_disconnect_message(
            reason="completed",
            action="transfer",
            output_variables=output_vars,
            info=reason,
        )
        try:
            await websocket_client.send_text(json.dumps(disconnect_msg))
            logger.info(f"[transfer_to_agent] Disconnect sent with intent='{json.dumps(disconnect_msg)}'")
        except Exception as e:
            logger.error(f"[transfer_to_agent] Failed: {e}")
        finally:
            output_vars["intents"] = [intent]
            output_vars["human_transfer"] = True
            serializer.set_output_variables(output_vars)
            if turn_tracker:
                try:
                    turn_tracker.record_tool_call(
                        "transfer_to_agent",
                        params.arguments,
                        {"status": "transfer_initiated", "intent": intent, "queue": queue, "skill": skill},
                        start_time=start_time,
                    )
                except Exception:
                    pass
            if task_ref and task_ref[0]:
                await task_ref[0].cancel()            

    return transfer_to_agent


def make_disconnect_call_handler(websocket_client, serializer: GenesysAudioHookSerializer, call_data: dict, bot_stopped_speaking: asyncio.Event, task_ref: list = None, hold_music_path: str = "", whatsapp_music_stop_ref: list = None, turn_tracker=None, bot_speaking: asyncio.Event = None, audio_gate=None, llm=None):
    async def disconnect_call(params: FunctionCallParams):
        start_time = datetime.utcnow()
        # Stop persistent WhatsApp hold music if running
        if whatsapp_music_stop_ref and whatsapp_music_stop_ref[0]:
            whatsapp_music_stop_ref[0].set()
            logger.info("[disconnect_call] Stopped persistent WhatsApp music")
        reason = params.arguments.get("reason", "Query resolved")
        raw_intents = params.arguments.get("intents", [])
        if isinstance(raw_intents, str):
            raw_intents = [raw_intents]
        intents = [i for i in raw_intents if i in INTENT_SKILL_MAP] or ["Other_Query"]
        pnr = params.arguments.get("pnr", "") or ""
        first_name = params.arguments.get("FirstName", "") or ""
        last_name = params.arguments.get("LastName", "") or ""
        language = params.arguments.get("language", "") or ""
        category = params.arguments.get("Category", "") or ""
        sub_category = params.arguments.get("Sub_Category", "") or ""
        reasons = params.arguments.get("Reasons", "") or ""

        primary_intent = intents[0] if intents else "Other_Query"
        category, sub_category, reasons = resolve_disposition(primary_intent, category, sub_category, reasons)

        logger.info(f"[disconnect_call] reason='{reason}', intents={intents}, pnr='{pnr}', language='{language}', category='{category}', sub_category='{sub_category}', reasons='{reasons}'")
        logger.info(f"[disconnect_call] {params.arguments}")
        # Update call_data before disconnect so on_pipeline_finished sees the values
        serializer.set_output_variables({"intents": intents, "PNR": pnr, "FirstName": first_name, "LastName": last_name})
        call_data["intents"] = intents
        call_data["PNR"] = pnr
        call_data["FirstName"] = first_name
        call_data["LastName"] = last_name
        call_data["Language"] = language
        call_data["Category"] = category
        call_data["Sub_Category"] = sub_category
        call_data["Reasons"] = reasons
        call_data["LOB_Queue__c"] = INTENT_SKILL_MAP[intents[0]]["QueueName"]
        call_data["Status"] = "Closed"

        # Block user audio immediately — same two-layer approach as transfer_to_agent.
        # This prevents barge-in from interrupting MSG_GOODBYE TTS.
        if audio_gate:
            audio_gate.close()
            logger.info("[disconnect_call] Audio gate closed — user input blocked during goodbye")
        if llm and hasattr(llm, 'set_audio_input_paused'):
            llm.set_audio_input_paused(True)
            logger.info("[disconnect_call] Azure audio paused — user audio blocked at WebSocket level")

        # Wait for MSG_GOODBYE TTS to finish before sending disconnect.
        # Guard against stale bot_stopped_speaking from a prior turn — if bot is currently
        # speaking, the event is stale and must not be used as an early exit.
        bot_is_currently_speaking = bot_speaking and bot_speaking.is_set()
        tts_already_done = bot_stopped_speaking.is_set() and not bot_is_currently_speaking
        bot_stopped_speaking.clear()

        if tts_already_done:
            logger.info("[disconnect_call] MSG_GOODBYE TTS already complete before handler started — skipping wait")
        elif bot_speaking:
            # TTS still in progress — wait up to 2s for it to start, then up to 10s to finish.
            # The 2s start-wait guards the ~100-200ms lag between tool call and BotStartedSpeakingFrame.
            try:
                await asyncio.wait_for(bot_speaking.wait(), timeout=2.0)
                logger.info("[disconnect_call] MSG_GOODBYE TTS started — waiting for it to finish")
                await asyncio.wait_for(bot_stopped_speaking.wait(), timeout=10.0)
                logger.info("[disconnect_call] MSG_GOODBYE finished — proceeding to disconnect")
            except asyncio.TimeoutError:
                logger.warning("[disconnect_call] TTS wait timeout — sending disconnect anyway")

        disconnect_msg = serializer.create_disconnect_message(
            reason="completed",
            action="disconnect",
            output_variables={"Agent_Transfer": "false"},
            info=reason,
        )
        result_summary = "error"
        try:
            await websocket_client.send_text(json.dumps(disconnect_msg))
            logger.info(f"[disconnect_call] Disconnect sent, message is {json.dumps(disconnect_msg)}")
            result_summary = "disconnect_sent"
        except Exception as e:
            logger.error(f"[disconnect_call] Failed: {e}")
            result_summary = f"exception: {e}"
        finally:
            if turn_tracker:
                try:
                    turn_tracker.record_tool_call(
                        "disconnect_call",
                        params.arguments,
                        {"status": result_summary, "intents": intents, "reason": reason},
                        start_time=start_time,
                    )
                except Exception:
                    pass
            if task_ref and task_ref[0]:
                await task_ref[0].cancel()        

    return disconnect_call

def make_update_call_data_handler(call_data: dict, turn_tracker=None):
    """Lightweight handler — no async work, captures known call details into call_data immediately."""
    async def update_call_data(params: FunctionCallParams):
        start_time = datetime.utcnow()
        raw_intents = params.arguments.get("intents", [])
        if isinstance(raw_intents, str):
            raw_intents = [raw_intents]
        intents = [i for i in raw_intents if i in INTENT_SKILL_MAP] or ["Other_Query"]
        pnr = params.arguments.get("pnr", "") or ""
        first_name = params.arguments.get("FirstName", "") or ""
        last_name = params.arguments.get("LastName", "") or ""
        language = params.arguments.get("language", "") or ""

        call_data["intents"] = intents
        if pnr:
            call_data["PNR"] = pnr
        if first_name:
            call_data["FirstName"] = first_name
        if last_name:
            call_data["LastName"] = last_name
        if language:
            call_data["Language"] = language

        logger.info(f"[update_call_data] intents={intents}, pnr='{pnr}', name='{first_name} {last_name}', language='{language}'")

        if turn_tracker:
            try:
                turn_tracker.record_tool_call(
                    "update_call_data",
                    params.arguments,
                    {"intents": intents, "pnr": pnr},
                    start_time=start_time,
                )
            except Exception:
                pass

    return update_call_data    


def make_play_audio_handler(task_ref: list, audio_file_path: str, output_sample_rate: int = 24000):
    """Play a WAV file to the caller by injecting OutputAudioRawFrame into the pipeline.

    Args:
        task_ref: A one-element list [PipelineTask | None] set after task creation.
        audio_file_path: Absolute path to the WAV file.
        output_sample_rate: Pipeline output sample rate (default 24000 Hz).
    """
    _lock = asyncio.Lock()  # Prevents concurrent/overlapping play_audio calls

    async def play_audio(params: FunctionCallParams):
        if _lock.locked():
            logger.warning("[play_audio] Already playing — skipping overlapping call")
            await params.result_callback({"status": "skipped", "reason": "already_playing"})
            return

        async with _lock:
            duration = int(params.arguments.get("duration", 11))
            task = task_ref[0]

            if task is None:
                logger.warning("[play_audio] Task not ready — skipping (no sleep)")
                await params.result_callback({"status": "skipped_no_task"})
                return

            try:
                # Use cached PCM — no disk I/O on hot path; returns b"" if file missing
                raw_pcm = _get_cached_wav_pcm(audio_file_path, output_sample_rate)
                if not raw_pcm:
                    logger.error(f"[play_audio] Empty PCM cache for {audio_file_path}")
                    await params.result_callback({"status": "file_not_found"})
                    return
                # Trim to requested duration (bytes = sample_rate * 2 bytes * seconds)
                max_bytes = output_sample_rate * 2 * duration
                raw_pcm = raw_pcm[:max_bytes]

                # Push in 20ms chunks (960 bytes at 24kHz 16-bit mono)
                chunk_bytes = output_sample_rate * 2 * 20 // 1000  # 20ms
                chunk_sleep = 0.020  # 20ms

                for i in range(0, len(raw_pcm), chunk_bytes):
                    chunk = raw_pcm[i:i + chunk_bytes]
                    if not chunk:
                        break
                    frame = OutputAudioRawFrame(audio=chunk, sample_rate=output_sample_rate, num_channels=1)
                    await task.queue_frame(frame)
                    await asyncio.sleep(chunk_sleep)

                logger.info(f"[play_audio] Played {audio_file_path} for {duration}s")
                await params.result_callback({"status": "played", "duration": duration})

            except Exception as e:
                logger.error(f"[play_audio] Error: {e}")
                await params.result_callback({"status": "error", "message": str(e)})

    return play_audio


#######################################################################


########################
# BOT ENTRYPOINTS
########################

async def run_bot_rtvi(websocket_client, mobile_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = ""):
    """For the pipecat web client (RTVI + Protobuf)

    Args:
        websocket_client: The WebSocket connection from the client
        mobile_number: Optional mobile number from the client for tracking
        track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
    """

    # session_id = str(uuid.uuid4())[:12]
    start_time = datetime.utcnow()
    turn_tracker = TurnTracker()

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
    #          Falls back to session_id if track_id not provided.
    #          session_id stays untouched for logs, audio, etc.
    # ──────────────────────────────────────────────────────────────
    broadcast_id = track_id or session_id

    if mobile_number:
        logger.info(f"Session {session_id} started for mobile: {mobile_number} email: {email}")

    # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
    system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)

    # ── [HERO BRAND] Override system prompt from Hero_Prompt.md ──
    # To switch back to IndiGo: comment out the next 3 lines.
    # OLD (IndiGo): system_prompt loaded from Redis above — kept intact, just overridden here.
    _base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(_base, "Hero_Prompt.md"), "r", encoding="utf-8") as _f:
        system_prompt = _f.read()

    logger.info(f"Loaded system prompt: {system_prompt[:100]}...  voice={voice}")

    tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
    tools = ToolsSchema(standard_tools=function_schemas)

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            # serializer=ProtobufFrameSerializer(),
            serializer=ProtobufFrameSerializer(
            params=FrameSerializer.InputParams(ignore_rtvi_messages=False)## Added this for web Call Transcription ##
        ),
        ),
    )

    transcript = TranscriptProcessor()
    metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

    # ── Audio recording setup ──
    # buffer_size=0 → on_audio_data fires only once when stop_recording() is called
    audio_buffer = AudioBufferProcessor()
    audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
    audio_flush_complete = asyncio.Event()

    # ── Real-time audio streaming to Kafka (admin live-listen) ──
    audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

    # ── Nudge + uninterruptible-greeting state (same as run_bot/Genesys) ──
    _bot_stopped_speaking = asyncio.Event()
    _bot_speaking = asyncio.Event()
    _bot_busy_ref = [False]
    _bot_busy_since_ref = [time.monotonic()]
    _nudge_count_ref = [0]
    _last_user_speech_ref = [time.monotonic()]
    _user_speaking_ref = [False]
    _greeting_spoken = False
    NUDGE_INTERVAL = 6    # seconds of user silence before nudge
    MAX_NUDGES = 3        # stop nudging after this many unanswered prompts

    # AudioInputGate blocks user audio until the greeting is fully spoken.
    # BotSpeakingObserver opens it 8 s after the first BotStartedSpeakingFrame.
    audio_gate = AudioInputGate()

    initial_message = "Hi"
    pipeline, llm = build_pipeline_from_config(
        config=full_config,
        voice=voice,
        ws_transport=ws_transport,
        system_prompt=system_prompt,
        tools_list=tools_list,
        tools_schema=tools,
        initial_message=initial_message,
        after_llm_processors=[metrics_collector, transcript.user()],
        after_output_processors=[audio_streamer, audio_buffer, transcript.assistant()],
        audio_gate=audio_gate,  # NEW — uninterruptible greeting gate
    )

    # Register async tool handlers
    if hasattr(llm, "register_function"):
        if isinstance(redis_tools, dict):
            for tool_name, tool_config in redis_tools.items():
                s_name = sanitize_tool_name(tool_name)
                handler = build_redis_tool_handler(tool_name, tool_config)
                llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
        else:
            logger.warning("[run_bot_rtvi] Tools loaded from default file — no HTTP handlers registered")
        # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
    # ──────────────────────────────────────────────────────────────
    stt_observer = TranscriptionBroadcastObserver(broadcast_id)

    bot_speaking_observer = BotSpeakingObserver(
        _bot_stopped_speaking,
        audio_gate=audio_gate,
        bot_speaking_event=_bot_speaking,
        bot_busy_ref=_bot_busy_ref,
        bot_busy_since_ref=_bot_busy_since_ref,
        last_user_speech_ref=_last_user_speech_ref,
        nudge_count_ref=_nudge_count_ref,
        user_speaking_ref=_user_speaking_ref,
    )

    # old: observers=[stt_observer], no idle timeout
    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
            observers=[stt_observer, bot_speaking_observer],
            allow_interruptions=True,
        ),
        idle_timeout_secs=NUDGE_INTERVAL,   # NEW — triggers on_idle_timeout after 6 s silence
        cancel_on_idle_timeout=False,       # NEW — keep running, just nudge
        idle_timeout_frames=(),             # NEW — fires on any silence
    )
################ Added this for web Call Transcription ################
    @task.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        await rtvi.set_bot_ready()

    @task.event_handler("on_idle_timeout")
    async def on_idle_timeout(task):
        nonlocal _greeting_spoken
        if not _greeting_spoken:
            return  # never nudge before the greeting is spoken

        # Safety reset — if bot has been busy >20 s with no response, unblock nudges
        if _bot_busy_ref[0] and (time.monotonic() - _bot_busy_since_ref[0]) > 20:
            logger.warning("[RTVI][nudge] _bot_busy safety timeout — resetting")
            _bot_busy_ref[0] = False

        if _bot_busy_ref[0] or _user_speaking_ref[0]:
            return

        elapsed = time.monotonic() - _last_user_speech_ref[0]
        if elapsed < NUDGE_INTERVAL:
            return

        if _nudge_count_ref[0] >= MAX_NUDGES:
            logger.info("[RTVI][nudge] Max nudges reached — no further nudges")
            return

        _nudge_count_ref[0] += 1
        _bot_busy_ref[0] = True
        _bot_busy_since_ref[0] = time.monotonic()
        logger.info(f"[RTVI][nudge] Nudge #{_nudge_count_ref[0]} — elapsed={elapsed:.1f}s")
        _NUDGE_CUE = "[SILENCE_CHECK]"
        if hasattr(llm, 'inject_text_input'):
            try:
                await llm.inject_text_input(_NUDGE_CUE)
            except Exception as e:
                logger.warning(f"[RTVI][nudge] inject_text_input failed: {e} — trying trigger_response")
                try:
                    await llm.trigger_response()
                except Exception as e2:
                    logger.warning(f"[RTVI][nudge] trigger_response also failed: {e2}")
                    _nudge_count_ref[0] -= 1
        elif hasattr(llm, 'trigger_response'):
            try:
                await llm.trigger_response()
            except Exception as e:
                logger.warning(f"[RTVI][nudge] trigger_response failed: {e}")
                _nudge_count_ref[0] -= 1
        else:
            await task.queue_frames([
                LLMMessagesAppendFrame(messages=[{"role": "user", "content": _NUDGE_CUE}]),
                LLMRunFrame()
            ])

    @audio_buffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        logger.info(f"on_audio_data fired — {len(audio)} bytes")
        audio_uploader.accumulate(audio, sample_rate, num_channels)
        audio_flush_complete.set()
    # ──────────────────────────────────────────────────────────────
    # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
    #          WebSocket and Kafka. User STT is handled by the
    #          pipeline observer above. turn_tracker stays untouched.
    # ──────────────────────────────────────────────────────────────
    
#######################################################################
    # @transcript.event_handler("on_transcript_update")
    # async def on_transcript_update(processor, frame):
    #     for msg in frame.messages:
    #         if msg.role == "user":
    #             turn_tracker.record_user_transcription(msg.content)
    #         elif msg.role == "assistant":
    #             turn_tracker.record_assistant_response(msg.content)
    #             # [CHANGE] Broadcast assistant to WebSocket observers
    #             await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
    #             # [CHANGE] Publish assistant to Kafka
    #             await kafka_producer.publish(broadcast_id, "assistant", msg.content)

################### Added this for web Call Transcription #####################
    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        nonlocal _greeting_spoken
        for msg in frame.messages:
            if msg.role == "user":
                # Reinforce nudge reset on transcript arrival (primary reset is via VAD in BotSpeakingObserver)
                now = time.monotonic()
                _nudge_count_ref[0] = 0
                _last_user_speech_ref[0] = now
                _bot_busy_ref[0] = True
                _bot_busy_since_ref[0] = now
                turn_tracker.record_user_transcription(msg.content)
                # ── Push to RTVI web UI ──
                await task.rtvi.send_server_message({
                    "type": "user_transcript",
                    "text": msg.content,
                    "timestamp": datetime.now().isoformat(),
                })
                # [CHANGE] Broadcast user to WebSocket observers
                await broadcaster.broadcast(broadcast_id, "user", msg.content)
                # [CHANGE] Publish user to Kafka
                await kafka_producer.publish(broadcast_id, "user", msg.content)
            elif msg.role == "assistant":
                if not _greeting_spoken:
                    _greeting_spoken = True
                    _nudge_count_ref[0] = 0
                    logger.info("[RTVI] Greeting transcript received — nudge monitoring active")
                turn_tracker.record_assistant_response(msg.content)
                # ── Push to RTVI web UI ──
                await task.rtvi.send_server_message({
                    "type": "bot_transcript",
                    "text": msg.content,
                    "timestamp": datetime.now().isoformat(),
                })
                # [CHANGE] Broadcast assistant to WebSocket observers
                await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
                # [CHANGE] Publish assistant to Kafka
                await kafka_producer.publish(broadcast_id, "assistant", msg.content)
#####################################################################################
    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        await audio_buffer.start_recording()
        await kafka_producer.publish_audio_stream_event(
            broadcast_id, "stream_started", input_sample_rate=16000
        )
        # Inject exact greeting for RTVI (web) flow — no dynamic data available at connect time
        # [HERO BRAND] Greeting override — OLD (IndiGo): "Welcome to IndiGo. इंडिगो में आपका स्वागत है।"
        rtvi_greeting = "Hello, welcome to Hero Fincorp. How may I assist you today?"
        first_turn_instruction = (
            f"[call started — your ONLY allowed opening is EXACTLY: {rtvi_greeting} — "
            f"output those words verbatim, zero additions, zero omissions, zero paraphrasing — "
            f"after the customer responds to the greeting, immediately proceed to Step 2 and ask for their registered phone number — do not address any query they mention]"
        )
        await task.queue_frames([
            LLMMessagesAppendFrame(messages=[{"role": "user", "content": first_turn_instruction}]),
            LLMRunFrame()
        ])

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected — finalizing audio upload & dumping session logs")
        await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")

        # Flush audio buffer and wait for on_audio_data to fire
        audio_flush_complete.clear()
        await audio_buffer.stop_recording()
        try:
            await asyncio.wait_for(audio_flush_complete.wait(), timeout=10.0)
            logger.info("Audio buffer flush complete")
        except asyncio.TimeoutError:
            logger.warning("Timed out waiting for audio buffer flush")

        try:
            await audio_uploader.finalize_upload()
            s3_path = f"s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav"
            logger.info(f"Audio saved: {s3_path}")
        except Exception:
            logger.exception("Failed to finalize audio upload")
        try:
            result = dump_session_logs(
                turn_tracker=turn_tracker,
                session_id=session_id,
                start_time=start_time,
                end_time=datetime.utcnow(),
                phone_no=mobile_number,
                org_id=organization_id
            )
            logger.info(f"📊 Session log result: {result}")
        except Exception:
            logger.exception("Failed to dump session logs")
        # ──────────────────────────────────────────────────────────
        # [CHANGE] Publish session_ended to Kafka
        # ──────────────────────────────────────────────────────────
        await kafka_producer.publish_session_event(broadcast_id, "session_ended")
        # [CHANGE] Cleanup WebSocket broadcaster observers
        await broadcaster.cleanup_session(broadcast_id)
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)


# ──────────────────────────────────────────────────────────────
# WhatsApp Voice Call — SmallWebRTCTransport
# ──────────────────────────────────────────────────────────────

async def run_bot_whatsapp(webrtc_connection, phone_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = ""):
    """For WhatsApp voice calls using SmallWebRTCTransport.

    Args:
        webrtc_connection: SmallWebRTCConnection established by WhatsAppClient
        phone_number: Caller's WhatsApp phone number (from webhook body)
        session_id: Unique session identifier
        organization_id: Organization ID for config lookup
        email: Email key for Redis config lookup
        track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
    """
    from pipecat.transports.base_transport import TransportParams
    from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

    start_time = datetime.utcnow()
    turn_tracker = TurnTracker()
    broadcast_id = track_id or session_id

    if phone_number:
        logger.info(f"[WhatsApp] Session {session_id} started for phone: {phone_number}")

    # ── Load voice/model/tools config from Redis (same as always) ──
    system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)
    logger.info(f"[WhatsApp] Loaded config — voice={voice}")

    # ── [HERO BRAND] Override system prompt from Hero_Prompt.md ──
    # To switch back to IndiGo: comment out the next 3 lines.
    # OLD (IndiGo): system_prompt loaded from Redis above — kept intact, just overridden here.
    _base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(_base, "Hero_Prompt.md"), "r", encoding="utf-8") as _f:
        system_prompt = _f.read()

    tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
    tools = ToolsSchema(standard_tools=function_schemas)

    webrtc_transport = SmallWebRTCTransport(
        webrtc_connection=webrtc_connection,
        params=TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=16000,   # resample from WebRTC 48kHz → 16kHz for Azure VoiceLive
            audio_out_sample_rate=24000,  # Azure VoiceLive outputs at 24kHz
            audio_out_10ms_chunks=2,
        ),
    )

    transcript = TranscriptProcessor()
    metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

    audio_buffer = AudioBufferProcessor()
    audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
    audio_flush_complete = asyncio.Event()

    audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

    # ── Nudge + uninterruptible-greeting state (same as run_bot/Genesys and run_bot_rtvi) ──
    _bot_stopped_speaking = asyncio.Event()
    _bot_speaking = asyncio.Event()
    _bot_busy_ref = [False]
    _bot_busy_since_ref = [time.monotonic()]
    _nudge_count_ref = [0]
    _last_user_speech_ref = [time.monotonic()]
    _user_speaking_ref = [False]
    _greeting_spoken = False
    NUDGE_INTERVAL = 6    # seconds of user silence before nudge
    MAX_NUDGES = 3        # stop nudging after this many unanswered prompts

    # AudioInputGate blocks user audio until the greeting is fully spoken.
    # BotSpeakingObserver opens it 8 s after the first BotStartedSpeakingFrame.
    audio_gate = AudioInputGate()

    pipeline, llm = build_pipeline_from_config(
        config=full_config,
        voice=voice,
        ws_transport=webrtc_transport,
        system_prompt=system_prompt,
        tools_list=tools_list,
        tools_schema=tools,
        initial_message="Hi",
        after_llm_processors=[metrics_collector, transcript.user()],
        after_output_processors=[audio_streamer, audio_buffer, transcript.assistant()],
        audio_gate=audio_gate,  # NEW — uninterruptible greeting gate
    )

    # Register async tool handlers
    if hasattr(llm, "register_function"):
        if isinstance(redis_tools, dict):
            for tool_name, tool_config in redis_tools.items():
                s_name = sanitize_tool_name(tool_name)
                handler = build_redis_tool_handler(tool_name, tool_config)
                llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
        else:
            logger.warning("[run_bot_whatsapp] Tools loaded from default file — no HTTP handlers registered")

    stt_observer = TranscriptionBroadcastObserver(broadcast_id)

    bot_speaking_observer = BotSpeakingObserver(
        _bot_stopped_speaking,
        audio_gate=audio_gate,
        bot_speaking_event=_bot_speaking,
        bot_busy_ref=_bot_busy_ref,
        bot_busy_since_ref=_bot_busy_since_ref,
        last_user_speech_ref=_last_user_speech_ref,
        nudge_count_ref=_nudge_count_ref,
        user_speaking_ref=_user_speaking_ref,
    )

    # old: observers=[stt_observer], no idle timeout
    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
            observers=[stt_observer, bot_speaking_observer],
            allow_interruptions=True,
        ),
        idle_timeout_secs=NUDGE_INTERVAL,   # NEW — triggers on_idle_timeout after 6 s silence
        cancel_on_idle_timeout=False,       # NEW — keep running, just nudge
        idle_timeout_frames=(),             # NEW — fires on any silence
    )

    @task.event_handler("on_idle_timeout")
    async def on_idle_timeout(task):
        nonlocal _greeting_spoken
        if not _greeting_spoken:
            return  # never nudge before the greeting is spoken

        # Safety reset — if bot has been busy >20 s with no response, unblock nudges
        if _bot_busy_ref[0] and (time.monotonic() - _bot_busy_since_ref[0]) > 20:
            logger.warning("[WhatsApp][nudge] _bot_busy safety timeout — resetting")
            _bot_busy_ref[0] = False

        if _bot_busy_ref[0] or _user_speaking_ref[0]:
            return

        elapsed = time.monotonic() - _last_user_speech_ref[0]
        if elapsed < NUDGE_INTERVAL:
            return

        if _nudge_count_ref[0] >= MAX_NUDGES:
            logger.info("[WhatsApp][nudge] Max nudges reached — no further nudges")
            return

        _nudge_count_ref[0] += 1
        _bot_busy_ref[0] = True
        _bot_busy_since_ref[0] = time.monotonic()
        logger.info(f"[WhatsApp][nudge] Nudge #{_nudge_count_ref[0]} — elapsed={elapsed:.1f}s")
        _NUDGE_CUE = "[SILENCE_CHECK]"
        if hasattr(llm, 'inject_text_input'):
            try:
                await llm.inject_text_input(_NUDGE_CUE)
            except Exception as e:
                logger.warning(f"[WhatsApp][nudge] inject_text_input failed: {e} — trying trigger_response")
                try:
                    await llm.trigger_response()
                except Exception as e2:
                    logger.warning(f"[WhatsApp][nudge] trigger_response also failed: {e2}")
                    _nudge_count_ref[0] -= 1
        elif hasattr(llm, 'trigger_response'):
            try:
                await llm.trigger_response()
            except Exception as e:
                logger.warning(f"[WhatsApp][nudge] trigger_response failed: {e}")
                _nudge_count_ref[0] -= 1
        else:
            await task.queue_frames([
                LLMMessagesAppendFrame(messages=[{"role": "user", "content": _NUDGE_CUE}]),
                LLMRunFrame()
            ])

    @audio_buffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        audio_uploader.accumulate(audio, sample_rate, num_channels)
        audio_flush_complete.set()

    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        nonlocal _greeting_spoken
        for msg in frame.messages:
            if msg.role == "user":
                # Reinforce nudge reset on transcript arrival (primary reset is via VAD in BotSpeakingObserver)
                now = time.monotonic()
                _nudge_count_ref[0] = 0
                _last_user_speech_ref[0] = now
                _bot_busy_ref[0] = True
                _bot_busy_since_ref[0] = now
                turn_tracker.record_user_transcription(msg.content)
                await broadcaster.broadcast(broadcast_id, "user", msg.content)
                await kafka_producer.publish(broadcast_id, "user", msg.content)
            elif msg.role == "assistant":
                if not _greeting_spoken:
                    _greeting_spoken = True
                    _nudge_count_ref[0] = 0
                    logger.info("[WhatsApp] Greeting transcript received — nudge monitoring active")
                turn_tracker.record_assistant_response(msg.content)
                await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
                await kafka_producer.publish(broadcast_id, "assistant", msg.content)

    @webrtc_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info(f"[WhatsApp] Client connected — session {session_id}")
        await audio_buffer.start_recording()
        await kafka_producer.publish_audio_stream_event(
            broadcast_id, "stream_started", input_sample_rate=16000
        )
        # ── [HERO BRAND] Greeting override ──
        # OLD (IndiGo): "Welcome to IndiGo. इंडिगो में आपका स्वागत है।"
        rtvi_greeting = "Hello, welcome to Hero Fincorp. How may I assist you today?"
        first_turn_instruction = (
            f"[call started — your ONLY allowed opening is EXACTLY: {rtvi_greeting} — "
            f"output those words verbatim, zero additions, zero omissions, zero paraphrasing — "
            f"after the customer responds to the greeting, immediately proceed to Step 2 and ask for their registered phone number — do not address any query they mention]"
        )
        await task.queue_frames([
            LLMMessagesAppendFrame(messages=[{"role": "user", "content": first_turn_instruction}]),
            LLMRunFrame()
        ])

    @webrtc_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info(f"[WhatsApp] Client disconnected — finalizing session {session_id}")
        await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")

        audio_flush_complete.clear()
        await audio_buffer.stop_recording()
        try:
            await asyncio.wait_for(audio_flush_complete.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            logger.warning("[WhatsApp] Timed out waiting for audio buffer flush")

        try:
            await audio_uploader.finalize_upload()
            s3_path = f"s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav"
            logger.info(f"[WhatsApp] Audio saved: {s3_path}")
        except Exception:
            logger.exception("[WhatsApp] Failed to finalize audio upload")

        try:
            result = dump_session_logs(
                turn_tracker=turn_tracker,
                session_id=session_id,
                start_time=start_time,
                end_time=datetime.utcnow(),
                phone_no=phone_number,
                org_id=organization_id
            )
            logger.info(f"[WhatsApp] Session log result: {result}")
        except Exception:
            logger.exception("[WhatsApp] Failed to dump session logs")

        await kafka_producer.publish_session_event(broadcast_id, "session_ended")
        await broadcaster.cleanup_session(broadcast_id)
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)


# run_bot_twilio — disabled (Twilio integration not in use)
# async def run_bot_twilio(websocket_client, stream_sid: str = "", call_sid: str = "", phone_number: str = "", email: str = "", track_id: str = ""):
#     """For Twilio Media Streams
#
#     Args:
#         websocket_client: The WebSocket connection from Twilio
#         stream_sid: The Twilio Stream SID (from the 'start' event)
#         call_sid: The Twilio Call SID (needed for auto_hang_up)
#         phone_number: Optional caller phone number for tracking
#         email: The email address for Redis configuration
#         track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
#     """
#
#     session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.utcnow()
#     turn_tracker = TurnTracker()
#
#     broadcast_id = track_id or session_id
#
#     logger.info(
#         f"[Twilio] Session {session_id} started | "
#         f"stream_sid={stream_sid} phone={phone_number}"
#     )
#
#     system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)
#
#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools = ToolsSchema(standard_tools=function_schemas)
#
#     twilio_serializer = TwilioFrameSerializer(
#         stream_sid=stream_sid,
#         call_sid=call_sid,
#         account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
#         auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
#     )
#
#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=twilio_serializer,
#         ),
#     )
#
#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)
#
#     # audio_buffer = AudioBufferProcessor(sample_rate=16000)
#     audio_buffer = AudioBufferProcessor(sample_rate=16000, user_continuous_stream=True)
#
#     audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
#     audio_flush_complete = asyncio.Event()
#
#     audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)
#
#     initial_message = "Begin the call. Speak ONLY the exact greeting provided in the call-start instruction — do NOT generate or improvise any other greeting."
#     pipeline, llm = build_pipeline_from_config(
#         config=full_config,
#         voice=voice,
#         ws_transport=ws_transport,
#         system_prompt=system_prompt,
#         tools_list=tools_list,
#         tools_schema=tools,
#         initial_message=initial_message,
#         after_llm_processors=[metrics_collector, transcript.user()],
#         after_output_processors=[audio_streamer, audio_buffer, transcript.assistant()],
#     )
#
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot_twilio] Tools loaded from default file — no HTTP handlers registered")
#
#     stt_observer = TranscriptionBroadcastObserver(broadcast_id)
#
#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#             observers=[stt_observer],
#             allow_interruptions=True,
#             interruption_strategies=[MinWordsInterruptionStrategy(min_words=1)],
#         ),
#         idle_timeout_secs=IDLE_TIMEOUT_SECS,
#         cancel_on_idle_timeout=False,
#     )
#
#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         duration_secs = len(audio) / (sample_rate * num_channels * 2)
#         logger.info(
#             f"[Twilio] on_audio_data — {len(audio)} bytes, "
#             f"sample_rate={sample_rate}, channels={num_channels}, "
#             f"duration={duration_secs:.2f}s"
#         )
#         audio_uploader.accumulate(audio, sample_rate, num_channels)
#         audio_flush_complete.set()
#
#     @task.event_handler("on_idle_timeout")
#     async def on_idle_timeout(task):
#         logger.info("[Twilio] Silence detected — nudging user")
#         if hasattr(llm, 'trigger_response'):
#             await llm.trigger_response()
#         else:
#             nudge = [{"role": "user", "content": "[silence — user has not responded]"}]
#             await task.queue_frames([LLMMessagesAppendFrame(messages=nudge), LLMRunFrame()])
#
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)
#                 await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
#                 await kafka_producer.publish(broadcast_id, "assistant", msg.content)
#
#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("[Twilio] Client connected")
#         await audio_buffer.start_recording()
#         await kafka_producer.publish_audio_stream_event(
#             broadcast_id, "stream_started", input_sample_rate=8000
#         )
#         await task.queue_frames([LLMRunFrame()])
#
#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("[Twilio] Client disconnected — finalizing audio upload & dumping session logs")
#         await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")
#
#         audio_flush_complete.clear()
#         await audio_buffer.stop_recording()
#         try:
#             await asyncio.wait_for(audio_flush_complete.wait(), timeout=10.0)
#             logger.info("[Twilio] Audio buffer flush complete")
#         except asyncio.TimeoutError:
#             logger.warning("[Twilio] Timed out waiting for audio buffer flush")
#
#         try:
#             await audio_uploader.finalize_upload()
#             s3_path = f"s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav"
#             logger.info(f"[Twilio] Audio saved: {s3_path}")
#         except Exception:
#             logger.exception("[Twilio] Failed to finalize audio upload")
#
#         assistant_proc = transcript._assistant_processor
#         if assistant_proc and assistant_proc._current_assistant_text_parts:
#             logger.info("[Twilio] Flushing pending assistant transcript before logging")
#             await assistant_proc._emit_aggregated_assistant_text()
#
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no=phone_number,
#                 start_time=start_time,
#                 end_time=datetime.utcnow(),
#                 org_id=os.getenv("ORGANIZATION_ID", "")
#             )
#             logger.info(f"📊 [Twilio] Session log result: {result}")
#         except Exception:
#             logger.exception("[Twilio] Failed to dump session logs")
#
#         await kafka_producer.publish_session_event(broadcast_id, "session_ended")
#         await broadcaster.cleanup_session(broadcast_id)
#         await task.cancel()
#
#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


async def run_bot(websocket_client, phone_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = "", wss_connect_time: float = 0):
    """For Genesys AudioHook

    Args:
        websocket_client: The WebSocket connection from Genesys
        phone_number: Optional phone number from URL path parameter or query string for tracking
        track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
    """
    logger.info("")
    _prefetch_start = time.monotonic()

    # session_id = str(uuid.uuid4())[:12]
    start_time = datetime.utcnow()
    turn_tracker = TurnTracker()

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
    #          session_id stays untouched for logs, audio, etc.
    # ──────────────────────────────────────────────────────────────
    broadcast_id = track_id or session_id

    if phone_number:
        logger.info(f"Session {session_id} started for phone: {phone_number}")

    # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
    system_prompt, greeting_message, redis_tools, full_config,voice = load_config_from_redis(email)

    # ── Load special-purpose prompts from disk ──
    _base = os.path.dirname(os.path.abspath(__file__))

    # ── [HERO BRAND] Override system prompt from Hero_Prompt.md ──
    # To switch back to IndiGo: comment out the next 2 lines.
    # OLD (IndiGo): system_prompt loaded from Redis above — kept intact, just overridden here.
    with open(os.path.join(_base, "Hero_Prompt.md"), "r", encoding="utf-8") as _f:
        system_prompt = _f.read()

    def _read_prompt(filename) -> str:
        try:
            with open(os.path.join(_base, filename), "r", encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            logger.warning(f"[run_bot] Prompt file not found: {filename}, falling back to system_prompt")
            return ""

    # ── Load message catalog ──
    _messages_catalog: dict = {}
    try:
        with open(os.path.join(_base, "messages.json"), "r", encoding="utf-8") as _mf:
            _messages_catalog = json.load(_mf)
    except FileNotFoundError:
        logger.warning("[run_bot] messages.json not found — message placeholders will not be substituted")

    def _apply_message_catalog(prompt: str) -> str:
        for key, val in _messages_catalog.items():
            placeholder = "{{" + key + "}}"
            bilingual = f'[EN: "{val["en"]}" | HI: "{val["hi"]}"]'
            prompt = prompt.replace(placeholder, bilingual)
        return prompt

    _role_and_objective       = _read_prompt("role_and_objective.md")
    _vip_prompt               = _read_prompt("vip_prompt.md")
    _erm_prompt               = _read_prompt("erm_prompt.md")
    _flight_disruption_prompt = _read_prompt("flight_disruption_prompt.md")
    _overage_prompt           = _read_prompt("overage_prompt.md")
    _blue_chip_prompt         = _read_prompt("blue_chip_prompt.md")
    _sub_case_a_prompt        = _read_prompt("sub_case_a_prompt.md")
    _sub_case_b_prompt        = _read_prompt("sub_case_b_prompt.md")
    _sub_case_c_prompt        = _read_prompt("sub_case_c_prompt.md")
    _pnr_capture_prompt       = _read_prompt("pnr_capture_prompt.md")
    _no_pnr_path_prompt       = _read_prompt("no_pnr_path_prompt.md")
    _authentication_prompt    = _read_prompt("authentication_prompt.md")
    _local_system_prompt      = _read_prompt("system_prompt.md")

    # Build tool schemas — Redis tools + human transfer (file-based)
    tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
    tools_list.append(UPDATE_CALL_DATA_TOOL_SCHEMA)
    function_schemas.append(FunctionSchema(
        name=UPDATE_CALL_DATA_TOOL_SCHEMA["name"],
        description=UPDATE_CALL_DATA_TOOL_SCHEMA["description"],
        properties=UPDATE_CALL_DATA_TOOL_SCHEMA["parameters"]["properties"],
        required=UPDATE_CALL_DATA_TOOL_SCHEMA["parameters"]["required"],
    ))
    tools_list.append(HUMAN_TRANSFER_TOOL_SCHEMA)
    function_schemas.append(FunctionSchema(
        name=HUMAN_TRANSFER_TOOL_SCHEMA["name"],
        description=HUMAN_TRANSFER_TOOL_SCHEMA["description"],
        properties=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["properties"],
        required=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["required"],
    ))
    tools_list.append(DISCONNECT_TOOL_SCHEMA)
    function_schemas.append(FunctionSchema(
        name=DISCONNECT_TOOL_SCHEMA["name"],
        description=DISCONNECT_TOOL_SCHEMA["description"],
        properties=DISCONNECT_TOOL_SCHEMA["parameters"]["properties"],
        required=DISCONNECT_TOOL_SCHEMA["parameters"]["required"],
    ))
    tools_list.append(PLAY_AUDIO_TOOL_SCHEMA)
    function_schemas.append(FunctionSchema(
        name=PLAY_AUDIO_TOOL_SCHEMA["name"],
        description=PLAY_AUDIO_TOOL_SCHEMA["description"],
        properties=PLAY_AUDIO_TOOL_SCHEMA["parameters"]["properties"],
        required=PLAY_AUDIO_TOOL_SCHEMA["parameters"]["required"],
    ))
    tools = ToolsSchema(standard_tools=function_schemas)

    # genesys_serializer = GenesysAudioHookSerializer()
    
    genesys_serializer = GenesysAudioHookSerializer(
        params=GenesysAudioHookSerializer.InputParams(
            sample_rate=8000,
            # num_channels=1,
        )
    )

    _hold_music_path = os.path.join(_base, "Indigo FINAL Master - 201224.wav")
    _hold_music_mixer_wav = _ensure_mixer_wav(_hold_music_path, target_rate=24000)
    _get_cached_wav_pcm(_hold_music_path)  # pre-warm PCM cache for manual streaming (transfer/disconnect)

    mixer = SoundfileMixer(
        sound_files={"hold": _hold_music_mixer_wav},
        default_sound="hold",
        volume=0.5,
        mixing=False,  # disabled until explicitly enabled
        loop=True,
    )

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_out_sample_rate=24000,
            add_wav_header=False,
            serializer=genesys_serializer,
            audio_out_mixer=mixer,
        ),
    )

    transcript = TranscriptProcessor()
    metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

    # ── Audio recording setup ──
    # sample_rate=8000 → Genesys native rate; user audio passes through without upsampling.
    # Bot TTS (24kHz) downsamples cleanly to 8kHz — both tracks at equal narrowband quality.
    # Avoids "thin" user audio caused by upsampling 8kHz→16kHz with no real extra content.
    audio_buffer = AudioBufferProcessor(sample_rate=8000)

    audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
    audio_flush_complete = asyncio.Event()

    # ── Real-time audio streaming to Kafka (admin live-listen) ──
    audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

    initial_message = "[standby — await call-start instruction]"  # on_open owns the greeting; this prevents dual injection
    # Gate delays Azure VoiceLive _connect() until on_open fires with the correct final_prompt.
    # This guarantees _setup_session() always runs AFTER update_instructions() — Path A always.
    llm_connect_gate = asyncio.Event()
    # AudioInputGate blocks user audio from reaching the LLM until the first greeting is spoken.
    audio_gate = AudioInputGate()
    pipeline, llm = build_pipeline_from_config(
        config=full_config,
        voice=voice,
        ws_transport=ws_transport,
        system_prompt=system_prompt,
        tools_list=tools_list,
        tools_schema=tools,
        initial_message=initial_message,
        after_llm_processors=[metrics_collector, transcript.user()],
        after_output_processors=[audio_streamer, audio_buffer, transcript.assistant()],
        connect_gate=llm_connect_gate,
        audio_gate=audio_gate,
    )

    # Deferred task reference — allows hold music handlers to queue frames after task is created
    task_ref = [None]
    # Shared dict written by tool handlers, read in on_pipeline_finished
    call_data: dict = {}
    # Set by BotSpeakingObserver — used to time transfer/disconnect
    _bot_stopped_speaking = asyncio.Event()
    # Set when bot is actively speaking, cleared when stopped — used to pause hold music during speech
    _bot_speaking = asyncio.Event()
    # One-element list holding the stop event for the current persistent WhatsApp hold music task
    _whatsapp_music_stop_ref = [None]
    _bot_busy_ref = [False]
    _bot_busy_since_ref = [time.monotonic()]

    # Register async tool handlers
    if hasattr(llm, "register_function"):
        if isinstance(redis_tools, dict):
            for tool_name, tool_config in redis_tools.items():
                s_name = sanitize_tool_name(tool_name)
                handler = build_redis_tool_handler(tool_name, tool_config)
                if s_name == "send_whatsapp_message":
                    # Persistent music — starts with HTTP call, runs until stopped externally
                    handler = _make_persistent_music_handler(handler, task_ref, _hold_music_path, _bot_speaking, _whatsapp_music_stop_ref)
                else:
                    # Standard music — starts with HTTP call, stops when bot begins speaking
                    handler = _wrap_handler_with_mixer(handler, task_ref, _hold_music_path, bot_speaking_event=_bot_speaking, whatsapp_music_stop_ref=_whatsapp_music_stop_ref, bot_busy_ref=_bot_busy_ref, bot_busy_since_ref=_bot_busy_since_ref)
                llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
        else:
            logger.warning("[run_bot] Tools loaded from default file — no HTTP handlers registered")

        # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))
        # Register human transfer handler (file-based — sends Genesys disconnect event)
        update_call_data_handler = make_update_call_data_handler(call_data, turn_tracker=turn_tracker)
        llm.register_function("update_call_data", wrap_tool(update_call_data_handler, "update_call_data", turn_tracker))
        transfer_handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer, call_data, _bot_stopped_speaking, task_ref, _hold_music_path, whatsapp_music_stop_ref=_whatsapp_music_stop_ref, turn_tracker=turn_tracker, bot_speaking=_bot_speaking, audio_gate=audio_gate, llm=llm)
        llm.register_function("transfer_to_agent", wrap_tool(transfer_handler, "transfer_to_agent", turn_tracker))
        # Register disconnect handler (file-based — ends call cleanly via Genesys)
        disconnect_handler = make_disconnect_call_handler(websocket_client, genesys_serializer, call_data, _bot_stopped_speaking, task_ref, _hold_music_path, whatsapp_music_stop_ref=_whatsapp_music_stop_ref, turn_tracker=turn_tracker, bot_speaking=_bot_speaking, audio_gate=audio_gate, llm=llm)
        llm.register_function("disconnect_call", wrap_tool(disconnect_handler, "disconnect_call", turn_tracker))
        # play_audio removed — hold music is now fully infrastructure-driven

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
    # ──────────────────────────────────────────────────────────────
    stt_observer = TranscriptionBroadcastObserver(broadcast_id)

########### Added for the nudge detection for Silence monitoring ###########
    # Single-element lists so BotSpeakingObserver can mutate them across the closure boundary
    # Note: _bot_busy_ref and _bot_busy_since_ref declared above the tool handler registration
    # block so _wrap_handler_with_mixer can reference them at registration time.
    _nudge_count_ref = [0]
    _last_user_speech_ref = [time.monotonic()]
    _user_speaking_ref = [False]
    _greeting_spoken = False
    # NUDGE_INTERVAL = 15  # old — was 15s, now unified to 6s across all bot types
    NUDGE_INTERVAL = 6
    # MAX_NUDGES = 2  # old
    MAX_NUDGES = 3
    HARD_TIMEOUT = 180
##############################################################################

    bot_speaking_observer = BotSpeakingObserver(
        _bot_stopped_speaking,
        audio_gate=audio_gate,
        bot_speaking_event=_bot_speaking,
        whatsapp_music_stop_ref=_whatsapp_music_stop_ref,
        bot_busy_ref=_bot_busy_ref,
        bot_busy_since_ref=_bot_busy_since_ref,
        last_user_speech_ref=_last_user_speech_ref,
        nudge_count_ref=_nudge_count_ref,
        user_speaking_ref=_user_speaking_ref,
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
            observers=[stt_observer, bot_speaking_observer],
            allow_interruptions=True,
        ),
        # idle_timeout_secs=IDLE_TIMEOUT_SECS,
        idle_timeout_secs=NUDGE_INTERVAL,### For Nudge Detection Change
        cancel_on_idle_timeout=False, ####True ### For Nudge Detection Change
        idle_timeout_frames=(),### For Nudge Detection Change
    )
    task_ref[0] = task  # Resolve deferred reference for play_audio handler
    # _hold_music_done = asyncio.Event()  # commented — hold music replaced by audio_in mute
    _opening_music_task: Optional[asyncio.Task] = None
    _greeting_task: Optional[asyncio.Task] = None
    ##### For Explicit Human Call transfer
    await session_registry.register(session_id, "genesys", websocket=websocket_client, serializer=genesys_serializer, task=task, extra={"llm": llm, "whatsapp_music_stop_ref": _whatsapp_music_stop_ref, "call_data": call_data, "messages_catalog": _messages_catalog, "bot_stopped_speaking": _bot_stopped_speaking})

    @genesys_serializer.event_handler("on_open")
    async def on_open(serializer, message):
        nonlocal _greeting_task
        logger.info("[Genesys] Connection opened, extracting participant and input variables")
        participant = genesys_serializer.participant
        input_vars = genesys_serializer.input_variables

        caller_number = "unknown"
        called_number = "unknown"
        if participant:
            caller_number = participant.get("ani", "unknown")
            called_number = participant.get("dnis", "unknown")
            logger.info(f"Caller ANI: {caller_number}, DNIS: {called_number}")
            logger.info("Full Participant Object: %s", json.dumps(participant, indent=2))

        if input_vars:
            logger.info(f"Input variables: {input_vars}")

        vars = input_vars or {}
        today_date = datetime.now().strftime("%Y-%m-%d")

        # ── Pre-fetch: await caller data before triggering LLM ──
        prefetch_start = datetime.utcnow()
        loyalty_data, bookings_data = {}, {}

        try:
            loyalty_data, bookings_data = await asyncio.wait_for(
                pre_fetch_caller_data(caller_number), timeout=6.0
            )
            logger.info("[on_open] Pre-fetch completed within 6s")
        except asyncio.TimeoutError:
            logger.warning("[on_open] Pre-fetch timeout after 6s — proceeding with empty context")
        turn_tracker.record_tool_call(
            "pre_fetch_caller_data",
            {"phone_number": caller_number},
            {"loyalty_data": loyalty_data, "bookings_data": bookings_data},
            start_time=prefetch_start,
        )

        def _extract_prefetch(ld, bd):
            gn = ""
            if isinstance(ld, dict):
                lu = (ld.get("value") or [{}])[0]
                gn = lu.get("givenName", "") or ""
                ext = next(
                    (k.rsplit("_", 1)[0] + "_" for k in lu if k.startswith("extension_") and k.endswith("_Tier")),
                    "extension_cf87a316d5104327949bb7b8286980a0_"
                )
                call_data.update({
                    "Loyalty_First_Name__c": lu.get("givenName", "") or "",
                    "Loyalty_Last_Name__c": lu.get("surname", "") or "",
                    "Loyalty_Tier__c": lu.get(f"{ext}Tier", "") or "",
                    "Loyalty_Number__c": lu.get(f"{ext}loyaltyNumber", "") or "",
                    "Loyalty_Email_Id__c": lu.get("mail", "") or "",
                    "Loyalty_Mobile__c": lu.get("mobilePhone", "") or "",
                    "Loyalty_Identifier__c": bool(lu),
                    "PersonBirthdate": lu.get(f"{ext}dob", "") or "",
                    "Gender__c": lu.get(f"{ext}Gender", "") or "",
                })
            bl = []
            if isinstance(bd, list):
                bl = bd
            elif isinstance(bd, dict):
                bl = bd.get("bookings", bd.get("data", []))
                bookings = bd.get("bookings", {})
                print("Bookings data:", json.dumps(bookings, indent=2))
            rl = [b.get("recordLocator", "") for b in bl if isinstance(b, dict) and b.get("recordLocator")]
            top_name = (bd.get("name") or {}) if isinstance(bd, dict) else {}
            call_data["booking_first_name"] = top_name.get("first") or ""
            call_data["booking_last_name"] = top_name.get("last") or ""
            call_data["bookings_list"] = bl
            call_data["record_locators"] = rl
            return gn, bl, rl, len(rl)

        given_name, bookings_list, record_locators, bookings_count = _extract_prefetch(loyalty_data, bookings_data)
        call_data["_input_vars"] = input_vars or {}

        # Store in session registry for cross-prompt/API access
        session_info = session_registry.get(session_id)
        if session_info:
            session_info.extra["record_locators"] = record_locators
            session_info.extra["given_name"] = given_name
            session_info.extra["bookings_count"] = bookings_count
        logger.info(f"[on_open] Pre-fetch: given_name={given_name!r}, record_locators={record_locators}, bookings_count={bookings_count}")

              # ── Greeting message based on SF_language ────────────────────────────
        sf_language = str(vars.get("SF_language", "")).strip().lower()
        _loyalty_value = (loyalty_data.get("value") or []) if isinstance(loyalty_data, dict) else []
        if _loyalty_value:
            given_name = (_loyalty_value[0].get("givenName") or "").strip()
        else:
            given_name = str(vars.get("SF_FirstName", "")).strip().lower()
        if sf_language == "hindi":
            if given_name:
                greeting_message = f"इंडिगो में आपका स्वागत है, {given_name}। कृपया बताएँ कि मैं आपकी कैसे सहायता कर सकती हूँ।  To book a reservation or for any modification we highly recommend you experience our digital platforms, assistance through our call center specialist may attract a facilitation fee, visit www dot goIndiGo dot i n for details by proceeding with this call you give your consent to this call being recorded for training and quality purposes and for compliance with applicable regulatory requirements more details regarding IndiGo's privacy policy are available on our website www dot goIndiGo dot i n"
            else:
                greeting_message = "इंडिगो में आपका स्वागत है। कृपया बताएँ कि मैं आपकी कैसे सहायता कर सकती हूँ।  To book a reservation or for any modification we highly recommend you experience our digital platforms, assistance through our call center specialist may attract a facilitation fee, visit www dot goIndiGo dot i n for details by proceeding with this call you give your consent to this call being recorded for training and quality purposes and for compliance with applicable regulatory requirements more details regarding IndiGo's privacy policy are available on our website www dot goIndiGo dot i n"
        else:
            if given_name:
                greeting_message = f"Welcome to IndiGo, {given_name}. इंडिगो में आपका स्वागत है।  To book a reservation or for any modification we highly recommend you experience our digital platforms, assistance through our call center specialist may attract a facilitation fee, visit www dot goIndiGo dot i n for details by proceeding with this call you give your consent to this call being recorded for training and quality purposes and for compliance with applicable regulatory requirements more details regarding IndiGo's privacy policy are available on our website www dot goIndiGo dot i n"
            else:
                greeting_message = "Welcome to IndiGo. इंडिगो में आपका स्वागत है।  To book a reservation or for any modification we highly recommend you experience our digital platforms, assistance through our call center specialist may attract a facilitation fee, visit www dot goIndiGo dot i n for details by proceeding with this call you give your consent to this call being recorded for training and quality purposes and for compliance with applicable regulatory requirements more details regarding IndiGo's privacy policy are available on our website www dot goIndiGo dot i n"
        # [HERO BRAND] Override greeting — OLD (IndiGo): built from SF_language/given_name above.
        # To switch back to IndiGo: remove the next line.
        greeting_message = "Hello, welcome to Hero Fincorp. How may I assist you today?"
        logger.info(f"[on_open] greeting_message={greeting_message!r}")

        # ── Pre-fetched context block (injected at bottom of prompt) ─────────
        pre_fetched_context = (
            "\n\n## PRE-FETCHED CALLER DATA\n"
            "IMPORTANT: Record locators are for INTERNAL ROUTING USE ONLY. Never speak, read out, or mention any record locator or PNR to the customer under any circumstance.\n"
            f"- givenName: {given_name or '(not found)'}\n"
            f"- Bookings found: {bookings_count}\n"
            f"- Record locators (INTERNAL — DO NOT SPEAK): {json.dumps(record_locators)}\n"
            f"- Full bookings data: {json.dumps(bookings_list)}\n"
        )
        def _wrap_module(name: str, content: str) -> str:
            return f'<module name="{name}">\n\n{content}\n\n</module>'
        
        vars.update({"ERM": "false"})
        # ── Select prompt based on input_vars flags ──────────────────────────
        if str(vars.get("VIP_CIP", "")).lower() == "true" and _vip_prompt:
            active_prompt = _wrap_module("vip", _vip_prompt)
            logger.info("[on_open] Using vip_prompt")

        elif str(vars.get("ERM", "")).lower() == "true" and _erm_prompt:
            active_prompt = _wrap_module("erm", _erm_prompt) + "\n\n## STANDARD FLOW\n\n" + (system_prompt or "")
            logger.info("[on_open] Using erm_prompt + system_prompt fallback")

        elif str(vars.get("Flight_Disruption", "")).lower() == "true" and _flight_disruption_prompt:
            active_prompt = _wrap_module("flight_disruption", _flight_disruption_prompt) + "\n\n" + _wrap_module("system", system_prompt or "")
            logger.info("[on_open] Using flight_disruption_prompt + system_prompt fallback")

        elif str(vars.get("Overage", "")).lower() == "true" and _overage_prompt:
            active_prompt = _wrap_module("overage", _overage_prompt)
            logger.info("[on_open] Using overage_prompt")

        else:
            # ── Standard call: compose modular prompt ────────────────────────
            prompt_parts = []

            # 1. Blue Chip section (only when givenName found)
            if given_name and _blue_chip_prompt:
                blue_chip_section = _blue_chip_prompt.replace("{GREETING_MESSAGE}", greeting_message)
                prompt_parts.append(_wrap_module("blue_chip", blue_chip_section))
                logger.info(f"[on_open] Blue Chip section prepended for givenName={given_name!r}")

            # 2. Sub-case section based on bookings count
            if bookings_count == 1 and _sub_case_a_prompt:
                sub_case = _sub_case_a_prompt.replace("{GREETING_MESSAGE}", greeting_message).replace("{GIVEN_NAME}", given_name)
                prompt_parts.append(_wrap_module("sub_case_a", sub_case))
                logger.info("[on_open] Sub-case A: single booking")
            elif bookings_count > 1 and _sub_case_b_prompt:
                sub_case = _sub_case_b_prompt.replace("{GREETING_MESSAGE}", greeting_message)
                prompt_parts.append(_wrap_module("sub_case_b", sub_case))
                logger.info(f"[on_open] Sub-case B: {bookings_count} bookings")
            elif _sub_case_c_prompt:
                prompt_parts.append(_wrap_module("sub_case_c", _sub_case_c_prompt.replace("{GREETING_MESSAGE}", greeting_message)))
                logger.info("[on_open] Sub-case C: no bookings found")

            # 3. Modular flow prompts — order matters: PNR capture → routing check → authentication
            if _pnr_capture_prompt:
                prompt_parts.append(_wrap_module("pnr_capture", _pnr_capture_prompt))
            if _no_pnr_path_prompt:
                prompt_parts.append(_wrap_module("no_pnr_path", _no_pnr_path_prompt))
            if _authentication_prompt:
                prompt_parts.append(_wrap_module("authentication", _authentication_prompt))

            # 4. Main system prompt — always from local file, never from Redis
            prompt_parts.append(_wrap_module("system", _local_system_prompt or system_prompt or ""))

            active_prompt = "\n\n".join(prompt_parts)
            logger.info("[on_open] Composed modular prompt")

        # Prepend the single Role and Objective block — always first, regardless of path
        if _role_and_objective:
            active_prompt = _wrap_module("role_and_objective", _role_and_objective) + "\n\n" + active_prompt            

        active_prompt = _apply_message_catalog(active_prompt)
        enriched_prompt = active_prompt.replace("{SYSTEM_DATE}", today_date)
        extra = f"\n\nCaller ANI: {caller_number}, DNIS: {called_number}"
        if input_vars:
            """ SF_Language	English/Hindi
                SF_Case	<Case Number>
                CallerNumber	<CustomerANI only> EG- CallingNumber- “+13175550116”, we are only capturing 3175550116
                CountryCode	<Calling number Dialing Code> from above ANI,variable capture "1"
                SF_FirstName	<Customer First Name>
                SF_LastName	<Customer Last Name>
                ERM	true/false
                VIP_CIP	true/false
                Flight_Disruption	true/false
                Overage	true/false
                SF_Account	<Account Number>
                SF_Salutation	<Customer Salutation>"""
            extra += f"\nSession variables: {json.dumps(input_vars)}"
            logger.info(f"[on_open] Input variables included in prompt extra: {input_vars}")

        # Language parameter — initialized from sf_language at call start
        active_language = "Hindi" if sf_language == "hindi" else "English"
        extra += (
            f"\n\n## LANGUAGE PARAMETER\n"
            f"language = {active_language}\n\n"
            f"- This parameter controls the language you MUST respond in for the entire conversation.\n"
            f"- On load, language is set to: **{active_language}** (from SF_language).\n"
            f"- ALWAYS respond in the language specified by this parameter.\n"
            f"- Switch language silently — NEVER say 'language=Hindi', 'switching to Hindi', or any announcement about the language change. Just respond in the new language immediately.\n"
            f"- Switch language when:\n"
            f"  1. The customer speaks in a different language — Hindi, English, or Hinglish — for a sustained exchange (not a single word), OR\n"
            f"  2. The customer explicitly asks to change or switch language (e.g. 'speak in Hindi', 'please reply in English').\n"
            f"- When passing `language` to any tool (e.g. disconnect_call, transfer_to_agent), always use the current value of this parameter.\n"
            f"- Do not mix languages in a single response. Always respond fully in the current language value."
        )

        greeting_rules = (
            "\n\n## GREETING RULES — MANDATORY, NO EXCEPTIONS\n"
            "- NEVER generate, improvise, or invent a greeting of your own.\n"
            "- The ONLY greeting you are allowed to speak is the one explicitly provided in your call-start module.\n"
            "- Do NOT add any words before or after the provided greeting text.\n"
            "- Do NOT paraphrase, translate, shorten, or extend the provided greeting in any way.\n"
            "- This rule overrides every other instruction in this prompt.\n\n"
            "BEHAVIOR:\n"
            "- At call start: follow the greeting instructions in your call-start module (blue_chip or sub_case) exactly — do NOT skip the greeting.\n"
            "- After the greeting has been spoken once: do not repeat it again for any reason.\n"
            "- Respond to the user's query or intent based on the current call state.\n\n"
            "If you generate any greeting text that is not verbatim from your call-start module, it is considered an error."
        )
        silence_check_rule = (
            "\n\n## SILENCE CHECK — MANDATORY\n"
            "If you receive the exact message [SILENCE_CHECK] as a user turn, this is an automated silence probe — not a real customer message.\n"
            "Respond with exactly one sentence in the active language:\n"
            "- English: \"Are you still there?\"\n"
            "- Hindi: \"क्या आप अभी भी हैं?\"\n"
            "Do NOT greet. Do NOT repeat your previous response. Do NOT add any other words.\n"
            "This rule overrides all other instructions when the user message is exactly [SILENCE_CHECK]."
        )
        timeout_disconnect_rule = (
            "\n\n## TIMEOUT DISCONNECT — MANDATORY\n"
            "If you receive the exact message [TIMEOUT_DISCONNECT] as a user turn, the goodbye message has already been spoken.\n"
            "You MUST immediately call disconnect_call with reason=\"No response after repeated attempts\".\n"
            "Do NOT speak anything. Do NOT greet. Do NOT say goodbye again.\n"
            "This rule overrides all other instructions when the user message is exactly [TIMEOUT_DISCONNECT]."
        )
        final_prompt = enriched_prompt + extra + pre_fetched_context + greeting_rules + silence_check_rule + timeout_disconnect_rule

        # [HERO BRAND] Replace IndiGo's complex modular final_prompt with the Hero verification prompt.
        # system_prompt was already overridden at run_bot entry from Hero_Prompt.md.
        # To switch back to IndiGo: comment out the next line.
        final_prompt = system_prompt

        logger.info("*********** START final_prompt ***********")
        #logger.info(f"final_prompt: {final_prompt}")
        logger.info("*********** END final_prompt ***********")
        await llm.update_instructions(final_prompt)
        logger.info("[on_open] System prompt updated with participant/input_vars/pre-fetched data")

        # Switch TTS voice to match the call's language BEFORE opening the gate.
        # The gate ensures _connect()/_setup_session() hasn't fired yet, so this is
        # a zero-reconnect switch — the correct voice is baked into the first session.
        if sf_language == "hindi":
            hindi_voice = os.getenv("AZURE_VOICELIVE_VOICE_HINDI", "hi-IN-Swara:DragonHDLatestNeural")
            logger.info(f"[on_open] sf_language=hindi — switching voice to {hindi_voice!r}")
            await llm.update_voice(hindi_voice)

        # Open the gate — Azure VoiceLive now connects with _system_instruction = final_prompt.
        # _setup_session() is guaranteed to run AFTER this point (Path A always).
        llm_connect_gate.set()
        logger.info(f"[on_open] Connect gate opened — elapsed since run_bot entry={time.monotonic() - _prefetch_start:.3f}s")

        # LLMContextAggregatorPair only sends context frames on user turns (not at startup),
        # so _run_llm_when_session_ready is never set. Trigger the greeting explicitly once
        # the Azure session is ready.
        async def _trigger_greeting_when_ready():
            # await _hold_music_done.wait()  # commented — no hold music, fire greeting as soon as LLM is ready
            for _ in range(200):  # poll up to 10s
                if llm._session_ready:
                    await llm.trigger_response()
                    logger.info("[on_open] Greeting triggered via trigger_response()")
                    return
                await asyncio.sleep(0.05)
            logger.error("[on_open] Azure session never became ready after 10s — no greeting fired")

        _greeting_task = asyncio.create_task(_trigger_greeting_when_ready())
        # update_instructions() above either:
        #   A) updated _system_instruction before _setup_session() ran → session initialises with correct prompt
        #   B) triggered _reconnect() (session was already ready) → reconnect uses correct prompt
        #   C) set _needs_reconnect_on_session_ready (session setup ran but not ready yet) →
        #      on session.updated, azure_voicelive.py reconnects then auto-fires _create_initial_response()
        # In all cases the greeting is driven by the system prompt — no manual trigger needed.


    @audio_buffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        duration_secs = len(audio) / (sample_rate * num_channels * 2)
        logger.info(
            f"on_audio_data — {len(audio)} bytes, "
            f"sample_rate={sample_rate}, channels={num_channels}, "
            f"duration={duration_secs:.2f}s"
        )
        audio_uploader.accumulate(audio, sample_rate, num_channels)
        audio_flush_complete.set()

######## This is for on idle detection normally Human Call Transfer #########

    # @task.event_handler("on_idle_timeout")
    # async def on_idle_timeout(task):
    #     logger.info("[Genesys] Idle timeout — transferring to human agent (Inbound_Desk / Other)")
    #     input_vars = call_data.get("_input_vars", {})
    #     output_vars = {
    #         "Agent_Transfer": "true",
    #         "Queue": "Inbound_Desk",
    #         "Skill": "Other",
    #         "Language": input_vars.get("SF_language", "English"),
    #         "PNR": call_data.get("PNR", ""),
    #         "FirstName": call_data.get("FirstName") or call_data.get("Loyalty_First_Name__c", ""),
    #         "LastName": call_data.get("LastName") or call_data.get("Loyalty_Last_Name__c", ""),
    #     }
    #     genesys_serializer.set_output_variables(output_vars)
    #     disconnect_msg = genesys_serializer.create_disconnect_message(
    #         reason="completed",
    #         action="transfer",
    #         output_variables=output_vars,
    #         info="Idle timeout — no user response",
    #     )
    #     _transfer_start = datetime.utcnow()
    #     try:
    #         await websocket_client.send_text(json.dumps(disconnect_msg))
    #         logger.info("[Genesys] Idle timeout transfer disconnect sent")
    #     except Exception as e:
    #         logger.error(f"[Genesys] Idle timeout transfer failed: {e}")
    #     call_data["human_transfer"] = True
    #     call_data["intents"] = call_data.get("intents") or ["Other_Query"]
    #     turn_tracker.record_tool_call(
    #         "idle_timeout_transfer",
    #         output_vars,
    #         {"status": "transfer_initiated", "reason": "Idle timeout — no user response"},
    #         start_time=_transfer_start,
    #     )
    
####################
    @task.event_handler("on_idle_timeout")
    async def on_idle_timeout(task):
        if not _greeting_spoken:
            return

        # Safety reset — if _bot_busy has been True for >20s the LLM never responded
        # (e.g. tool error swallowed silently). Reset so nudges can resume.
        if _bot_busy_ref[0] and (time.monotonic() - _bot_busy_since_ref[0]) > 20:
            logger.warning("[nudge] _bot_busy safety timeout — resetting after 20s with no assistant response")
            _bot_busy_ref[0] = False

        if _bot_busy_ref[0]:
            return

        # Never nudge while user is actively speaking — VAD sets this flag on UserStartedSpeakingFrame
        if _user_speaking_ref[0]:
            logger.debug("[nudge] Skipping — user is currently speaking")
            return

        elapsed = time.monotonic() - _last_user_speech_ref[0]
        input_vars = call_data.get("_input_vars", {})

        # Don't nudge if not enough time has passed since last speech
        if elapsed < NUDGE_INTERVAL:
            return

        def _build_transfer_vars():
            return {
                "Agent_Transfer": "true",
                "Queue": "Inbound_Desk",
                "Skill": "Other",
                "Language": input_vars.get("SF_language", "English"),
                "PNR": call_data.get("PNR", ""),
                "FirstName": call_data.get("FirstName") or call_data.get("Loyalty_First_Name__c", ""),
                "LastName": call_data.get("LastName") or call_data.get("Loyalty_Last_Name__c", ""),
            }

        async def _speak_timeout_goodbye_and_transfer(reason: str, info: str):
            """Speak MSG_TIMEOUT_GOODBYE in the caller's language, wait for it to finish, then transfer."""
            # Two-layer block: gate drops pipeline frames, Azure pause stops WebSocket audio
            audio_gate.close()
            if hasattr(llm, 'set_audio_input_paused'):
                llm.set_audio_input_paused(True)
            logger.info(f"[{reason}] Audio gate closed + Azure audio paused — user input fully blocked during farewell")
            lang_key = "hi" if str(input_vars.get("SF_language", "")).strip().lower() == "hindi" else "en"
            timeout_msg = (_messages_catalog.get("MSG_TIMEOUT_GOODBYE") or {}).get(lang_key, "")
            if timeout_msg:
                _bot_stopped_speaking.clear()
                goodbye_frame = [{"role": "user", "content": f'[system: say exactly this and nothing else: "{timeout_msg}"]'}]
                await task.queue_frames([
                    LLMMessagesAppendFrame(messages=goodbye_frame),
                    LLMRunFrame(),
                ])
                try:
                    await asyncio.wait_for(_bot_stopped_speaking.wait(), timeout=8.0)
                    logger.info(f"[{reason}] Timeout goodbye spoken")
                except asyncio.TimeoutError:
                    logger.warning(f"[{reason}] Timed out waiting for goodbye message — proceeding with transfer")

            output_vars = _build_transfer_vars()
            genesys_serializer.set_output_variables(output_vars)
            disconnect_msg = genesys_serializer.create_disconnect_message(
                reason="completed",
                action="transfer",
                output_variables=output_vars,
                info=info,
            )
            try:
                await websocket_client.send_text(json.dumps(disconnect_msg))
                logger.info(f"[Genesys] {reason} transfer sent after timeout goodbye {json.dumps(disconnect_msg)}")
            except Exception as e:
                logger.error(f"[Genesys] {reason} transfer failed: {e}")
            call_data["human_transfer"] = True
            call_data["intents"] = call_data.get("intents") or ["Other_Query"]
            turn_tracker.record_tool_call(
                reason,
                output_vars,
                {"status": "transfer_initiated", "reason": info},
                start_time=datetime.utcnow(),
            )
            await task.cancel()

        async def _speak_goodbye_and_disconnect(reason: str, info: str):
            """Speak MSG_TIMEOUT_GOODBYE in the caller's language, wait for it to finish, then disconnect."""
            lang_key = "hi" if str(input_vars.get("SF_language", "")).strip().lower() == "hindi" else "en"
            timeout_msg = (_messages_catalog.get("MSG_TIMEOUT_GOODBYE") or {}).get(lang_key, "")
            if timeout_msg:
                _bot_stopped_speaking.clear()
                goodbye_frame = [{"role": "user", "content": f'[system: say exactly this and nothing else: "{timeout_msg}"]'}]
                await task.queue_frames([
                    LLMMessagesAppendFrame(messages=goodbye_frame),
                    LLMRunFrame(),
                ])
                try:
                    await asyncio.wait_for(_bot_stopped_speaking.wait(), timeout=8.0)
                    logger.info(f"[{reason}] Goodbye spoken")
                except asyncio.TimeoutError:
                    logger.warning(f"[{reason}] Timed out waiting for goodbye — proceeding with disconnect")

            disconnect_msg = genesys_serializer.create_disconnect_message(
                reason="completed",
                action="disconnect",
                output_variables={"Agent_Transfer": "false"},
                info=info,
            )
            try:
                await websocket_client.send_text(json.dumps(disconnect_msg))
                logger.info(f"[Genesys] {reason} disconnect sent: {json.dumps(disconnect_msg)}")
            except Exception as e:
                logger.error(f"[Genesys] {reason} disconnect failed: {e}")
            turn_tracker.record_tool_call(
                reason,
                {},
                {"status": "disconnected", "reason": info},
                start_time=datetime.utcnow(),
            )
            await task.cancel()

        # Hard timeout — 3 min total silence
        if elapsed >= HARD_TIMEOUT:
            logger.info(f"[Genesys] Hard timeout ({HARD_TIMEOUT}s) — speaking goodbye then transferring to human agent")
            await _speak_timeout_goodbye_and_transfer("hard_timeout_transfer", "No user response for 3 minutes")
            return

        # Max nudges reached — block user audio, speak MSG_SILENCE_DISCONNECT, wait for TTS, disconnect.
        if _nudge_count_ref[0] >= MAX_NUDGES:
            logger.info(f"[Genesys] {MAX_NUDGES} nudges unanswered — speaking goodbye and disconnecting")
            _bot_busy_ref[0] = True
            _bot_busy_since_ref[0] = time.monotonic()
            # Two-layer audio block — prevent any barge-in during goodbye
            audio_gate.close()
            if hasattr(llm, 'set_audio_input_paused'):
                llm.set_audio_input_paused(True)
            logger.info("[Genesys] Audio gate closed + Azure audio paused")
            # Speak goodbye and wait for TTS to finish — same pattern as _speak_goodbye_and_disconnect
            lang_key = "hi" if str(input_vars.get("SF_language", "")).strip().lower() == "hindi" else "en"
            timeout_msg = (_messages_catalog.get("MSG_SILENCE_DISCONNECT") or {}).get(lang_key, "")
            if timeout_msg:
                _bot_stopped_speaking.clear()
                goodbye_frame = [{"role": "user", "content": f'[system: say exactly this and nothing else: "{timeout_msg}"]'}]
                await task.queue_frames([
                    LLMMessagesAppendFrame(messages=goodbye_frame),
                    LLMRunFrame(),
                ])
                logger.info("[Genesys] MSG_SILENCE_DISCONNECT queued — waiting for TTS to finish")
                try:
                    await asyncio.wait_for(_bot_stopped_speaking.wait(), timeout=10.0)
                    logger.info("[Genesys] MSG_SILENCE_DISCONNECT TTS finished")
                except asyncio.TimeoutError:
                    logger.warning("[Genesys] TTS timeout — proceeding to disconnect")
            # Send disconnect directly from Python — no LLM tool call
            disconnect_msg = genesys_serializer.create_disconnect_message(
                reason="completed",
                action="disconnect",
                output_variables={"Agent_Transfer": "false"},
                info="No response after repeated nudge attempts",
            )
            try:
                await websocket_client.send_text(json.dumps(disconnect_msg))
                logger.info("[Genesys] Nudge disconnect sent")
            except Exception as e:
                logger.error(f"[Genesys] Nudge disconnect failed: {e}")
            turn_tracker.record_tool_call(
                "nudge_disconnect", {},
                {"status": "disconnected", "reason": "No response after repeated nudge attempts"},
                start_time=datetime.utcnow(),
            )
            genesys_serializer._is_open = False
            await task.cancel()
            return

        # Nudge — ask if user is still there
        _nudge_count_ref[0] += 1
        _bot_busy_ref[0] = True
        _bot_busy_since_ref[0] = time.monotonic()
        logger.info(f"[Genesys] Nudge #{_nudge_count_ref[0]} — elapsed={elapsed:.1f}s")
        # [SILENCE_CHECK] is the exact keyword matched by the SILENCE CHECK rule in the system prompt.
        # inject_text_input creates the conversation item AND fires response.create() internally.
        # Do NOT call trigger_response() after — that would fire a second response.create().
        _NUDGE_CUE = "[SILENCE_CHECK]"
        if hasattr(llm, 'inject_text_input'):
            try:
                await llm.inject_text_input(_NUDGE_CUE)
                logger.info(f"[Genesys] Nudge #{_nudge_count_ref[0]} sent via inject_text_input([SILENCE_CHECK])")
            except Exception as e:
                logger.warning(f"[Genesys] Nudge #{_nudge_count_ref[0]} inject_text_input failed: {e} — falling back to trigger_response")
                try:
                    await llm.trigger_response()
                    logger.info(f"[Genesys] Nudge #{_nudge_count_ref[0]} sent via trigger_response (fallback)")
                except Exception as e2:
                    logger.warning(f"[Genesys] Nudge #{_nudge_count_ref[0]} trigger_response also failed: {e2} — skipping")
                    _nudge_count_ref[0] -= 1
        elif hasattr(llm, 'trigger_response'):
            try:
                await llm.trigger_response()
                logger.info(f"[Genesys] Nudge #{_nudge_count_ref[0]} sent via trigger_response")
            except Exception as e:
                logger.warning(f"[Genesys] Nudge #{_nudge_count_ref[0]} trigger_response failed: {e} — skipping")
                _nudge_count_ref[0] -= 1
        else:
            nudge = [{"role": "user", "content": _NUDGE_CUE}]
            await task.queue_frames([
                LLMMessagesAppendFrame(messages=nudge),
                LLMRunFrame()
            ])
            logger.info(f"[Genesys] Nudge #{_nudge_count_ref[0]} sent via LLMMessagesAppendFrame")
#################################################################


        # Previous nudge behaviour (kept for reference):
        # logger.info("[Genesys] Silence detected — nudging user")
        # if hasattr(llm, 'trigger_response'):
        #     await llm.trigger_response()
        # else:
        #     nudge = [{"role": "user", "content": "[silence — user has not responded]"}]
        #     await task.queue_frames([LLMMessagesAppendFrame(messages=nudge), LLMRunFrame()])        
    # ──────────────────────────────────────────────────────────────
    # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
    #          WebSocket and Kafka. User STT handled by observer.
    # ──────────────────────────────────────────────────────────────

    # @transcript.event_handler("on_transcript_update")
    # async def on_transcript_update(processor, frame):
    #     for msg in frame.messages:
    #         if msg.role == "user":
    #             turn_tracker.record_user_transcription(msg.content)
    #         elif msg.role == "assistant":
    #             turn_tracker.record_assistant_response(msg.content)
    #             # [CHANGE] Broadcast assistant to WebSocket observers
    #             await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
    #             # [CHANGE] Publish assistant to Kafka
    #             await kafka_producer.publish(broadcast_id, "assistant", msg.content)

########### Added for the nudge detection for Silence monitoring ###########

####
    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        nonlocal _greeting_spoken
        for msg in frame.messages:
            if msg.role == "user":
                # Real-time state (nudge_count, last_user_speech, bot_busy) already updated
                # by BotSpeakingObserver on UserStartedSpeakingFrame — no transcript lag.
                # Transcript arrival here is a secondary confirmation — reinforce the reset
                # in case VAD frame was missed for any reason.
                now = time.monotonic()
                _nudge_count_ref[0] = 0
                _last_user_speech_ref[0] = now
                _bot_busy_ref[0] = True
                _bot_busy_since_ref[0] = now
                turn_tracker.record_user_transcription(msg.content)
            elif msg.role == "assistant":
                # Silence clock is started by BotStoppedSpeakingFrame (real-time, no lag).
                # Nothing to update here for nudge state.

                # WhatsApp readback detection — Fix 2:
                # If WhatsApp persistent music is running and the assistant transcript contains
                # the NATO readback confirmation question, stop music permanently.
                # The customer is now in the confirm-yes/no window — music must not resume.
                if _whatsapp_music_stop_ref[0] and not _whatsapp_music_stop_ref[0].is_set():
                    _content_lower = msg.content.lower()
                    _READBACK_MARKERS = ("is that correct", "क्या यह सही है")
                    if any(m in _content_lower for m in _READBACK_MARKERS):
                        _whatsapp_music_stop_ref[0].set()
                        logger.info("[transcript] WhatsApp NATO readback detected — stopping persistent music permanently")

                if not _greeting_spoken:
                    _greeting_spoken = True
                    # Gate already opened by BotSpeakingObserver on BotStartedSpeakingFrame.
                    # Silence clock will start on BotStoppedSpeakingFrame when greeting audio ends.
                    _nudge_count_ref[0] = 0
                    logger.info("[transcript] Greeting transcript received — nudge monitoring starts now")
                    elapsed = time.monotonic() - wss_connect_time
                    print(f"\n{'='*60}", flush=True)
                    print(f"[FIRST-TURN]  {datetime.utcnow().isoformat()}Z", flush=True)
                    print(f"  session={session_id}  time_since_wss_connect={elapsed:.3f}s", flush=True)
                    print(f"{'='*60}\n", flush=True)
                turn_tracker.record_assistant_response(msg.content)
                await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
                await kafka_producer.publish(broadcast_id, "assistant", msg.content)
###############################################################################

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        nonlocal _opening_music_task
        logger.info("Genesys client connected")
        await audio_buffer.start_recording()
        await kafka_producer.publish_audio_stream_event(
            broadcast_id, "stream_started", input_sample_rate=8000
        )
        # LLMRunFrame is queued in on_open after participant data is available

        # Hold music commented — replaced by audio_in mute (audio_in_enabled=False until greeting fires).
        # User hears silence; LLM cannot hear user until on_transcript_update unmutes after greeting.
        # async def _play_opening_hold_music():
        #     await task.queue_frame(MixerEnableFrame(True))
        #     await asyncio.sleep(10)
        #     await task.queue_frame(MixerEnableFrame(False))
        #     _hold_music_done.set()
        # _opening_music_task = asyncio.create_task(_play_opening_hold_music())

    _cleanup_ran = False

    @task.event_handler("on_pipeline_finished")
    async def on_finished(task, frame):
        nonlocal _cleanup_ran
        if _cleanup_ran:
            return
        _cleanup_ran = True
        logger.info("Pipeline finished — finalizing audio upload & dumping session logs")

        transfer_triggered_at = call_data.get("transfer_triggered_at")
        sf_extra = {}
        if transfer_triggered_at:
            gap_ms = round((datetime.utcnow() - transfer_triggered_at).total_seconds() * 1000, 2)
            sf_extra["transfer_to_sf_gap_ms"] = gap_ms
            logger.info(f"[salesforce] Gap from transfer to SF API hit: {gap_ms} ms")

        await call_salesforce_case_update(call_data, turn_tracker, extra=sf_extra)

        # Flush audio buffer and wait for on_audio_data to fire
        audio_flush_complete.clear()
        await audio_buffer.stop_recording()
        try:
            await asyncio.wait_for(audio_flush_complete.wait(), timeout=10.0)
            logger.info("Audio buffer flush complete")
        except asyncio.TimeoutError:
            logger.warning("Timed out waiting for audio buffer flush")

        try:
            await audio_uploader.finalize_upload()
            s3_path = f"s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav"
            logger.info(f"Audio saved: {s3_path}")
        except Exception:
            logger.exception("Failed to finalize audio upload")
        finally:
            audio_uploader._audio_bytes = bytearray()  # release buffer immediately, don't wait for GC

        # Flush any buffered assistant text that hasn't been flushed yet
        # (happens when call drops while bot is still speaking — BotStoppedSpeakingFrame never fires)
        assistant_proc = transcript._assistant_processor
        if assistant_proc and assistant_proc._current_assistant_text_parts:
            logger.info("Flushing pending assistant transcript before logging")
            await assistant_proc._emit_aggregated_assistant_text()

        raw_intents = call_data.get("intents", ["Other_Query"])
        intents = {name: [] for name in raw_intents}
        human_transfer = call_data.get("human_transfer", False)
        transfer_reason = call_data.get("transfer_reason")
        if human_transfer:
            call_category = call_data.get("transfer_reason_category", CallCategory.COMMUNICATION_FAILURE.value)
        elif call_data.get("Status") == "Closed":
            call_category = CallCategory.CONTAINED.value
        elif call_data.get("user_disconnected"):
            call_category = CallCategory.USER_DISCONNECTED.value
        else:
            call_category = CallCategory.ERROR.value
        logger.info(f"call_data={call_data}, intents={intents}, call_category={call_category}")

        try:
            result = dump_session_logs(
                turn_tracker=turn_tracker,
                session_id=session_id,
                phone_no=phone_number,
                start_time=start_time,
                end_time=datetime.utcnow(),
                org_id=organization_id,
                intents=intents,
                human_transfer=human_transfer,
                call_category=call_category,
                transfer_reason=transfer_reason,
            )
            logger.info(f"📊 Session log result: {result}")
        except Exception:
            logger.exception("Failed to dump session logs")
        await kafka_producer.publish_session_event(broadcast_id, "session_ended")
        await broadcaster.cleanup_session(broadcast_id)

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Genesys client disconnected")
        if not call_data.get("human_transfer") and call_data.get("Status") != "Closed":
            call_data["user_disconnected"] = True
        # Cancel greeting task if still running (abrupt disconnect before LLM became ready)
        if _greeting_task and not _greeting_task.done():
            _greeting_task.cancel()
        # _opening_music_task cancel commented — hold music removed
        await session_registry.unregister(session_id)
        await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")
        # Wait briefly so any in-flight STT frame (e.g. "thank you" just before hangup)
        # has time to travel through the pipeline and be recorded by on_transcript_update
        # before task.cancel() stops the pipeline.
        await asyncio.sleep(1.5)
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)
