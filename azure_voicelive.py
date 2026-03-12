

##########

########## THIS WAS WORKING FINE BUT SAMPLE RATE CONVERSION ISSUE WAS THERE BECAUSE VOICELIVE SUPPORTS 24000 SAMPLE RATE

# #
# # azure_voicelive.py - Pipecat plugin for Azure Voice Live API
# #
# # Install: pip install azure-ai-voicelive[aiohttp] azure-identity pipecat-ai
# #
# # Compatible with Pipecat 0.0.102+
# #

# """Azure Voice Live API service implementation for Pipecat.

# Drop-in replacement for AzureRealtimeBetaLLMService using Azure's
# fully-managed Voice Live speech-to-speech API.
# """

# from __future__ import annotations

# import asyncio
# import base64
# import json
# import time
# import uuid
# from dataclasses import dataclass, field
# from typing import Any, Callable, Dict, List, Optional, Union

# from loguru import logger
# from pydantic import BaseModel, Field

# from pipecat.frames.frames import (
#     CancelFrame,
#     EndFrame,
#     Frame,
#     InputAudioRawFrame,
#     InputTextRawFrame,
#     InterruptionFrame,
#     LLMFullResponseEndFrame,
#     LLMFullResponseStartFrame,
#     LLMMessagesAppendFrame,
#     LLMSetToolsFrame,
#     LLMTextFrame,
#     StartFrame,
#     TranscriptionFrame,
#     TTSAudioRawFrame,
#     TTSStartedFrame,
#     TTSStoppedFrame,
#     TTSTextFrame,
#     UserStartedSpeakingFrame,
#     UserStoppedSpeakingFrame,
#     BotStartedSpeakingFrame,
#     BotStoppedSpeakingFrame,
# )
# from pipecat.processors.aggregators.openai_llm_context import (
#     OpenAILLMContext,
#     OpenAILLMContextFrame,
# )
# from pipecat.processors.frame_processor import FrameDirection
# from pipecat.services.llm_service import FunctionCallParams, LLMService

# # Conditional imports — handle differences across Pipecat versions
# try:
#     from pipecat.frames.frames import AggregationType
#     HAS_AGGREGATION_TYPE = True
# except ImportError:
#     HAS_AGGREGATION_TYPE = False

# try:
#     from pipecat.frames.frames import LLMContextFrame
#     HAS_LLM_CONTEXT_FRAME = True
# except ImportError:
#     HAS_LLM_CONTEXT_FRAME = False

# try:
#     from pipecat.processors.aggregators.llm_context import LLMContext
#     from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
#     from pipecat.processors.aggregators.llm_response import (
#         LLMAssistantAggregatorParams,
#         LLMUserAggregatorParams,
#     )
#     HAS_UNIVERSAL_AGGREGATOR = True
# except ImportError:
#     HAS_UNIVERSAL_AGGREGATOR = False

# try:
#     from pipecat.utils.time import time_now_iso8601
# except ImportError:
#     from datetime import datetime, timezone
#     def time_now_iso8601():
#         return datetime.now(timezone.utc).isoformat()

# # Azure Voice Live SDK imports
# try:
#     from azure.core.credentials import AzureKeyCredential
#     from azure.core.credentials_async import AsyncTokenCredential
#     from azure.ai.voicelive.aio import connect as voicelive_connect
#     from azure.ai.voicelive.models import (
#         AudioEchoCancellation,
#         AudioNoiseReduction,
#         AudioInputTranscriptionOptions,
#         AzureStandardVoice,
#         FunctionCallOutputItem,
#         FunctionTool,
#         InputAudioFormat,
#         ItemType,
#         Modality,
#         OutputAudioFormat,
#         RequestSession,
#         ServerEventType,
#         ServerVad,
#         Tool,
#         ToolChoiceLiteral,
#     )
# except ModuleNotFoundError as e:
#     logger.error(f"Exception: {e}")
#     logger.error(
#         "In order to use Azure Voice Live, you need to "
#         "`pip install azure-ai-voicelive[aiohttp] azure-identity`."
#     )
#     raise Exception(f"Missing module: {e}")


# # ─────────────────────────────────────────────────────────────
# # Constants
# # ─────────────────────────────────────────────────────────────

# MAX_CONSECUTIVE_FAILURES = 3
# CONNECTION_ESTABLISHED_THRESHOLD = 10.0


# # ─────────────────────────────────────────────────────────────
# # Configuration
# # ─────────────────────────────────────────────────────────────

# class AzureVoiceLiveVADParams(BaseModel):
#     """Voice Activity Detection parameters."""
#     threshold: float = Field(default=0.5)
#     prefix_padding_ms: int = Field(default=300)
#     silence_duration_ms: int = Field(default=500)


# class InputParams(BaseModel):
#     """Input parameters for Azure Voice Live."""
#     echo_cancellation: bool = Field(default=True)
#     noise_reduction: bool = Field(default=True)
#     noise_reduction_type: str = Field(default="azure_deep_noise_suppression")
#     vad: Optional[AzureVoiceLiveVADParams] = Field(default=None)
#     enable_input_transcription: bool = Field(default=True)
#     transcription_model: str = Field(default="whisper-1")
#     transcription_language: str = Field(default="")
#     extra: Optional[Dict[str, Any]] = Field(default_factory=dict)


# @dataclass
# class _VoiceLiveSettings:
#     """Internal settings container (no dependency on pipecat.services.settings)."""
#     model: str = "gpt-4o"
#     temperature: Optional[float] = None
#     echo_cancellation: bool = True
#     noise_reduction: bool = True
#     noise_reduction_type: str = "azure_deep_noise_suppression"
#     vad: Optional[AzureVoiceLiveVADParams] = None
#     enable_input_transcription: bool = True
#     transcription_model: str = "whisper-1"
#     transcription_language: str = ""


# # ─────────────────────────────────────────────────────────────
# # Main Service
# # ─────────────────────────────────────────────────────────────

# class AzureVoiceLiveLLMService(LLMService):
#     """Pipecat LLMService for Azure Voice Live API.

#     Drop-in replacement for AzureRealtimeBetaLLMService. Supports the same
#     pipeline patterns, context aggregators, function calling, and metrics.

#     Pipeline::

#         transport.input() → context_aggregator.user() →
#         AzureVoiceLiveLLMService → metrics → transcript →
#         transport.output() → context_aggregator.assistant()
#     """

#     def __init__(
#         self,
#         *,
#         endpoint: str,
#         credential: Union["AzureKeyCredential", "AsyncTokenCredential"],
#         model: str = "gpt-4o",
#         voice: str = "en-US-Ava:DragonHDLatestNeural",
#         system_instruction: Optional[str] = None,
#         instructions: Optional[str] = None,
#         tools: Optional[List[dict]] = None,
#         params: Optional[InputParams] = None,
#         inference_on_context_initialization: bool = True,
#         start_audio_paused: bool = False,
#         temperature: Optional[float] = None,
#         **kwargs,
#     ):
#         """Initialize the Azure Voice Live LLM service.

#         Args:
#             endpoint: Azure Voice Live endpoint URL.
#             credential: Azure API key credential or async token credential.
#             model: Model to use (gpt-4o, gpt-realtime, gpt-4.1, gpt-5, etc.).
#             voice: Voice ID — Azure voices like "en-US-Ava:DragonHDLatestNeural"
#                 or OpenAI voices like "alloy", "echo", "shimmer".
#             system_instruction: System prompt. Alias: ``instructions``.
#             instructions: Alias for system_instruction (compat with AzureRealtimeBeta).
#             tools: Tools/functions (OpenAI-format dicts from tool_schema.txt).
#             params: Audio/VAD/transcription parameters.
#             inference_on_context_initialization: Auto-generate response on first context.
#             start_audio_paused: Whether to start with audio input paused.
#             temperature: Generation temperature (stored, not all models use it).
#             **kwargs: Passed to LLMService.
#         """
#         params = params or InputParams()

#         # LLMService in pipecat 0.0.102 accepts **kwargs
#         super().__init__(**kwargs)

#         self._settings = _VoiceLiveSettings(
#             model=model,
#             temperature=temperature,
#             echo_cancellation=params.echo_cancellation,
#             noise_reduction=params.noise_reduction,
#             noise_reduction_type=params.noise_reduction_type,
#             vad=params.vad,
#             enable_input_transcription=params.enable_input_transcription,
#             transcription_model=params.transcription_model,
#             transcription_language=params.transcription_language,
#         )

#         self._endpoint = endpoint
#         self._credential = credential
#         self._voice = voice
#         self._system_instruction = system_instruction or instructions or ""
#         self._tools_from_init = tools
#         self._inference_on_context_initialization = inference_on_context_initialization
#         self._audio_input_paused = start_audio_paused
#         self._context: Optional[OpenAILLMContext] = None

#         # Connection state
#         self._connection = None
#         self._connection_context_manager = None
#         self._connection_task: Optional[asyncio.Task] = None
#         self._session_ready = False
#         self._disconnecting = False
#         self._run_llm_when_session_ready = False

#         # Speech/response state
#         self._user_is_speaking = False
#         self._bot_is_responding = False
#         self._bot_text_buffer = ""

#         self._sample_rate = 24000

#         # Reconnection tracking
#         self._consecutive_failures = 0
#         self._connection_start_time = None

#         # Function calling
#         self._function_handlers: Dict[str, Callable] = {}
#         self._pending_function_calls: Dict[str, Dict[str, Any]] = {}

#         # Bookkeeping for ending gracefully
#         self._end_frame_pending_bot_turn_finished: Optional[EndFrame] = None

#     # ─── Function Registration ────────────────────────────

#     def register_function(self, name: str, handler: Callable):
#         """Register a function handler (FunctionCallParams style).

#         Same API as AzureRealtimeBetaLLMService — existing handlers work unchanged.
#         """
#         self._function_handlers[name] = handler
#         logger.debug(f"Registered function handler: {name}")

#     def can_generate_metrics(self) -> bool:
#         return True

#     def set_audio_input_paused(self, paused: bool):
#         self._audio_input_paused = paused

#     # ─── Lifecycle ────────────────────────────────────────

#     async def start(self, frame: StartFrame):
#         await super().start(frame)
#         await self._connect()

#     async def stop(self, frame: EndFrame):
#         await super().stop(frame)
#         await self._disconnect()

#     async def cancel(self, frame: CancelFrame):
#         await super().cancel(frame)
#         await self._disconnect()

#     # ─── Frame Processing ─────────────────────────────────

#     async def process_frame(self, frame: Frame, direction: FrameDirection):
#         # Defer EndFrame if bot is still responding
#         if isinstance(frame, EndFrame):
#             if self._bot_is_responding:
#                 logger.debug("Deferring EndFrame until bot turn is finished")
#                 self._end_frame_pending_bot_turn_finished = frame
#                 return

#         await super().process_frame(frame, direction)

#         if isinstance(frame, TranscriptionFrame):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, OpenAILLMContextFrame):
#             await self._handle_context(frame.context)

#         elif HAS_LLM_CONTEXT_FRAME and isinstance(frame, LLMContextFrame):
#             await self._handle_context(frame.context)

#         elif isinstance(frame, InputAudioRawFrame):
#             await self._send_user_audio(frame)
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, InputTextRawFrame):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, InterruptionFrame):
#             await self._handle_interruption()
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, UserStartedSpeakingFrame):
#             self._user_is_speaking = True
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, UserStoppedSpeakingFrame):
#             self._user_is_speaking = False
#             await self.start_ttfb_metrics()
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, (BotStartedSpeakingFrame, BotStoppedSpeakingFrame)):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, LLMMessagesAppendFrame):
#             pass  # Voice Live manages its own context

#         elif isinstance(frame, LLMSetToolsFrame):
#             pass  # TODO: runtime tool updates

#         else:
#             await self.push_frame(frame, direction)

#     # ─── Interruption ─────────────────────────────────────

#     async def _handle_interruption(self):
#         if self._bot_is_responding:
#             await self._set_bot_is_responding(False)
#             await self.push_frame(TTSStoppedFrame())

#     async def _set_bot_is_responding(self, responding: bool):
#         if self._bot_is_responding == responding:
#             return
#         self._bot_is_responding = responding

#         if not self._bot_is_responding and self._end_frame_pending_bot_turn_finished:
#             await self.queue_frame(self._end_frame_pending_bot_turn_finished)
#             self._end_frame_pending_bot_turn_finished = None

#     # ─── Connection ───────────────────────────────────────

#     async def _connect(self):
#         if self._connection:
#             return

#         logger.info(
#             f"Connecting to Azure Voice Live: endpoint={self._endpoint} model={self._settings.model}"
#         )
#         try:
#             self._connection_task = self.create_task(self._connection_task_handler())
#         except Exception as e:
#             await self.push_error(error_msg=f"Connection error: {e}", exception=e)

#     async def _connection_task_handler(self):
#         try:
#             self._connection_context_manager = voicelive_connect(
#                 endpoint=self._endpoint,
#                 credential=self._credential,
#                 model=self._settings.model,
#             )
#             connection = await self._connection_context_manager.__aenter__()
#             self._connection = connection

#             logger.info("Connected to Azure Voice Live")
#             self._connection_start_time = time.time()

#             # Configure session
#             await self._setup_session()

#             # Process events from Voice Live
#             async for event in connection:
#                 self._check_and_reset_failure_counter()
#                 try:
#                     await self._handle_event(event)
#                 except Exception as e:
#                     logger.exception(f"Error handling event: {e}")

#         except Exception as e:
#             if not self._disconnecting:
#                 should_reconnect = await self._handle_connection_error(e)
#                 if should_reconnect:
#                     await self._reconnect()

#     async def _setup_session(self):
#         if not self._connection:
#             return

#         # Voice config
#         voice_config = self._build_voice_config()
#         logger.info(f"Voice Live voice config: {voice_config}")

#         # VAD / turn detection
#         vad_params = self._settings.vad or AzureVoiceLiveVADParams()
#         turn_detection = ServerVad(
#             threshold=vad_params.threshold,
#             prefix_padding_ms=vad_params.prefix_padding_ms,
#             silence_duration_ms=vad_params.silence_duration_ms,
#         )

#         session_kwargs: Dict[str, Any] = {
#             "modalities": [Modality.TEXT, Modality.AUDIO],
#             "voice": voice_config,
#             "input_audio_format": InputAudioFormat.PCM16,
#             "output_audio_format": OutputAudioFormat.PCM16,
#             "turn_detection": turn_detection,
#         }

#         # System instruction
#         if self._system_instruction:
#             session_kwargs["instructions"] = self._system_instruction

#         # Audio enhancements
#         if self._settings.echo_cancellation:
#             session_kwargs["input_audio_echo_cancellation"] = AudioEchoCancellation()
#         if self._settings.noise_reduction:
#             session_kwargs["input_audio_noise_reduction"] = AudioNoiseReduction(
#                 type=self._settings.noise_reduction_type
#             )

#         # Transcription
#         if self._settings.enable_input_transcription:
#             session_kwargs["input_audio_transcription"] = AudioInputTranscriptionOptions(
#                 model=self._settings.transcription_model,
#                 language=self._settings.transcription_language,
#             )

#         # Tools — convert OpenAI-format dicts to FunctionTool objects
#         if self._tools_from_init:
#             tools = self._convert_tools(self._tools_from_init)
#             if tools:
#                 session_kwargs["tools"] = tools
#                 session_kwargs["tool_choice"] = ToolChoiceLiteral.AUTO

#         try:
#             session_config = RequestSession(**session_kwargs)
#             await self._connection.session.update(session=session_config)
#             logger.info("Voice Live session configured")
#         except Exception as e:
#             logger.error(f"Failed to configure session: {e}")
#             # Try again without voice (let server use default)
#             logger.info("Retrying session setup with default voice...")
#             try:
#                 session_kwargs.pop("voice", None)
#                 session_config = RequestSession(**session_kwargs)
#                 await self._connection.session.update(session=session_config)
#                 logger.info("Voice Live session configured (with default voice)")
#             except Exception as e2:
#                 logger.error(f"Session setup failed even with defaults: {e2}")
#                 await self.push_error(error_msg=f"Session setup failed: {e2}", exception=e2)

#     def _convert_tools(self, tools_list: List[dict]) -> List[FunctionTool]:
#         """Convert OpenAI-format tool dicts to Azure FunctionTool objects."""
#         result = []
#         for t in tools_list:
#             # Handle both {"type": "function", "function": {...}} and flat format
#             if "function" in t:
#                 func = t["function"]
#             else:
#                 func = t
#             result.append(
#                 FunctionTool(
#                     name=func.get("name", ""),
#                     description=func.get("description", ""),
#                     parameters=func.get("parameters", {}),
#                 )
#             )
#         return result

#     def _build_voice_config(self) -> Union[AzureStandardVoice, str]:
#         voice = self._voice
#         if "-" in voice and any(
#             voice.startswith(p)
#             for p in [
#                 "en-", "fr-", "de-", "es-", "it-", "ja-", "ko-",
#                 "zh-", "hi-", "pt-", "ar-", "ru-", "nl-", "pl-",
#                 "tr-", "th-", "vi-", "sv-", "da-", "fi-", "nb-",
#             ]
#         ):
#             return AzureStandardVoice(name=voice)
#         return voice

#     async def _disconnect(self):
#         logger.info("Disconnecting from Azure Voice Live")
#         try:
#             self._disconnecting = True
#             await self.stop_all_metrics()

#             if self._connection_task:
#                 await self.cancel_task(self._connection_task, timeout=1.0)
#                 self._connection_task = None

#             if self._connection_context_manager:
#                 try:
#                     await self._connection_context_manager.__aexit__(None, None, None)
#                 except Exception:
#                     pass
#                 self._connection = None
#                 self._connection_context_manager = None

#             self._session_ready = False
#             self._disconnecting = False
#         except Exception as e:
#             await self.push_error(error_msg=f"Error disconnecting: {e}", exception=e)

#     async def _reconnect(self):
#         await self._disconnect()
#         await self._connect()

#     def _check_and_reset_failure_counter(self):
#         if (
#             self._connection_start_time
#             and self._consecutive_failures > 0
#             and time.time() - self._connection_start_time >= CONNECTION_ESTABLISHED_THRESHOLD
#         ):
#             logger.info(
#                 f"Connection stable for {CONNECTION_ESTABLISHED_THRESHOLD}s, "
#                 f"resetting failure counter from {self._consecutive_failures} to 0"
#             )
#             self._consecutive_failures = 0

#     async def _handle_connection_error(self, error: Exception) -> bool:
#         self._consecutive_failures += 1
#         logger.warning(
#             f"Connection error ({self._consecutive_failures}/{MAX_CONSECUTIVE_FAILURES}): {error}"
#         )
#         if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
#             await self.push_error(
#                 error_msg=f"Max failures ({MAX_CONSECUTIVE_FAILURES}) reached",
#                 exception=error,
#             )
#             return False
#         logger.info(f"Attempting reconnection ({self._consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})")
#         return True

#     # ─── Sending Audio ────────────────────────────────────

#     async def _send_user_audio(self, frame: InputAudioRawFrame):
#         if self._audio_input_paused or self._disconnecting or not self._connection:
#             return
#         try:
#             audio_b64 = base64.b64encode(frame.audio).decode("utf-8")
#             await self._connection.input_audio_buffer.append(audio=audio_b64)
#         except Exception as e:
#             await self._handle_send_error(e)

#     async def _handle_send_error(self, error: Exception):
#         if self._disconnecting or not self._connection:
#             return
#         await self.push_error(error_msg=f"Send error: {error}")

#     # ─── Event Handling ───────────────────────────────────

#     async def _handle_event(self, event):
#         etype = event.type
#         # Convert to string for comparison with raw event types
#         etype_str = etype.value if hasattr(etype, "value") else str(etype)

#         # ── Session Created (initial handshake) ──
#         if etype_str == "session.created" or (
#             hasattr(ServerEventType, "SESSION_CREATED")
#             and etype == ServerEventType.SESSION_CREATED
#         ):
#             logger.info("Voice Live session created")
#             return

#         # ── Session Updated (config applied) ──
#         if etype == ServerEventType.SESSION_UPDATED:
#             self._session_ready = True
#             logger.info(f"Voice Live session ready: {event.session.id}")

#             if self._run_llm_when_session_ready:
#                 self._run_llm_when_session_ready = False
#                 await self._create_initial_response()

#         # ── User Speech (server-side VAD) ──
#         elif etype == ServerEventType.INPUT_AUDIO_BUFFER_SPEECH_STARTED:
#             logger.debug("VAD: user started speaking")
#             self._user_is_speaking = True
#             if self._bot_is_responding:
#                 await self.push_interruption_task_frame_and_wait()

#         elif etype == ServerEventType.INPUT_AUDIO_BUFFER_SPEECH_STOPPED:
#             logger.debug("VAD: user stopped speaking")
#             self._user_is_speaking = False
#             await self.start_ttfb_metrics()

#         # ── Input Transcription ──
#         elif etype == ServerEventType.CONVERSATION_ITEM_INPUT_AUDIO_TRANSCRIPTION_COMPLETED:
#             if hasattr(event, "transcript") and event.transcript:
#                 logger.debug(f"[Transcription:user] [{event.transcript}]")
#                 transcription_frame = TranscriptionFrame(
#                     text=event.transcript,
#                     user_id="",
#                     timestamp=time_now_iso8601(),
#                 )
#                 # Push UPSTREAM for context aggregator
#                 await self.push_frame(transcription_frame, FrameDirection.UPSTREAM)
#                 # Push DOWNSTREAM for TranscriptProcessor and RTVI
#                 await self.push_frame(transcription_frame, FrameDirection.DOWNSTREAM)

#         # ── Response Created ──
#         elif etype == ServerEventType.RESPONSE_CREATED:
#             logger.debug("Response created")

#         # ── Audio Delta (streaming audio output) ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_DELTA:
#             await self.stop_ttfb_metrics()

#             if not self._bot_is_responding:
#                 await self._set_bot_is_responding(True)
#                 await self.push_frame(TTSStartedFrame())
#                 await self.push_frame(LLMFullResponseStartFrame())

#             if hasattr(event, "delta") and event.delta:
#                 audio_bytes = (
#                     event.delta
#                     if isinstance(event.delta, bytes)
#                     else base64.b64decode(event.delta)
#                 )
#                 await self.push_frame(
#                     TTSAudioRawFrame(
#                         audio=audio_bytes,
#                         sample_rate=self._sample_rate,
#                         num_channels=1,
#                     )
#                 )

#         # ── Audio Done ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_DONE:
#             pass  # Wait for RESPONSE_DONE

#         # ── Text Delta ──
#         elif etype == ServerEventType.RESPONSE_TEXT_DELTA:
#             if hasattr(event, "delta") and event.delta:
#                 if not self._bot_is_responding:
#                     await self._set_bot_is_responding(True)
#                     await self.push_frame(LLMFullResponseStartFrame())
#                 self._bot_text_buffer += event.delta
#                 await self.push_frame(LLMTextFrame(text=event.delta))

#         # ── Output Audio Transcription ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_TRANSCRIPT_DELTA:
#             if hasattr(event, "delta") and event.delta:
#                 text = event.delta

#                 if not self._bot_is_responding:
#                     await self._set_bot_is_responding(True)
#                     await self.push_frame(TTSStartedFrame())
#                     await self.push_frame(LLMFullResponseStartFrame())

#                 # LLMTextFrame for RTVI
#                 llm_frame = LLMTextFrame(text=text)
#                 if hasattr(llm_frame, "append_to_context"):
#                     llm_frame.append_to_context = False
#                 await self.push_frame(llm_frame)

#                 # TTSTextFrame for context aggregator
#                 tts_kwargs = {"text": text}
#                 if HAS_AGGREGATION_TYPE:
#                     tts_frame = TTSTextFrame(text, aggregated_by=AggregationType.SENTENCE)
#                 else:
#                     tts_frame = TTSTextFrame(text)
#                 if hasattr(tts_frame, "includes_inter_frame_spaces"):
#                     tts_frame.includes_inter_frame_spaces = True
#                 await self.push_frame(tts_frame)

#         # ── Response Done (turn complete) ──
#         elif etype == ServerEventType.RESPONSE_DONE:
#             self._bot_text_buffer = ""

#             if self._bot_is_responding:
#                 await self._set_bot_is_responding(False)
#                 await self.push_frame(TTSStoppedFrame())
#                 await self.push_frame(LLMFullResponseEndFrame())

#             # Execute pending function calls whose arguments are ready
#             for call_id, fc_info in list(self._pending_function_calls.items()):
#                 if "arguments" in fc_info:
#                     await self._execute_function_call(fc_info)
#                     del self._pending_function_calls[call_id]

#         # ── Function Call Detection ──
#         elif etype == ServerEventType.CONVERSATION_ITEM_CREATED:
#             if hasattr(event, "item") and event.item.type == ItemType.FUNCTION_CALL:
#                 item = event.item
#                 self._pending_function_calls[item.call_id] = {
#                     "name": item.name,
#                     "call_id": item.call_id,
#                     "item_id": item.id,
#                 }
#                 logger.info(f"Function call initiated: {item.name} (call_id={item.call_id})")

#         elif etype == ServerEventType.RESPONSE_FUNCTION_CALL_ARGUMENTS_DONE:
#             call_id = event.call_id
#             if call_id in self._pending_function_calls:
#                 self._pending_function_calls[call_id]["arguments"] = event.arguments
#                 logger.info(f"Function arguments received for {call_id}")

#         # ── Errors ──
#         elif etype == ServerEventType.ERROR:
#             msg = event.error.message if hasattr(event, "error") else str(event)
#             if "no active response" not in msg.lower():
#                 logger.error(f"Voice Live error: {msg}")

#         else:
#             # Known events we can safely ignore (suppress noisy logs)
#             _ignored = {
#                 "response.output_item.added",
#                 "response.output_item.done",
#                 "response.content_part.added",
#                 "response.content_part.done",
#                 "response.audio_transcript.done",
#                 "response.function_call_arguments.delta",
#                 "input_audio_buffer.committed",
#             }
#             if etype_str not in _ignored:
#                 logger.debug(f"Unhandled Voice Live event: {etype_str}")

#     # ─── Function Call Execution ──────────────────────────

#     async def _execute_function_call(self, fc_info: Dict[str, Any]):
#         """Execute function call with FunctionCallParams (same as AzureRealtimeBeta)."""
#         name = fc_info["name"]
#         call_id = fc_info["call_id"]
#         item_id = fc_info["item_id"]
#         arguments_str = fc_info.get("arguments", "{}")

#         try:
#             arguments = json.loads(arguments_str) if isinstance(arguments_str, str) else arguments_str
#         except json.JSONDecodeError:
#             arguments = {}

#         handler = self._function_handlers.get(name)
#         if not handler:
#             logger.warning(f"No handler registered for function: {name}")
#             await self._send_function_output(call_id, item_id, {"error": f"Unknown function: {name}"})
#             return

#         # Result callback sends result back to Voice Live
#         async def result_callback(result):
#             logger.info(f"Function {name} completed, sending result to Voice Live")
#             await self._send_function_output(call_id, item_id, result)

#         # FunctionCallParams — same interface as AzureRealtimeBetaLLMService
#         params = FunctionCallParams(
#             function_name=name,
#             tool_call_id=call_id,
#             arguments=arguments,
#             result_callback=result_callback,
#             llm=self,
#             context=self._context,
#         )

#         try:
#             await handler(params)
#         except Exception as e:
#             logger.exception(f"Error executing function {name}")
#             await self._send_function_output(call_id, item_id, {"error": str(e)})

#     async def _send_function_output(self, call_id: str, item_id: str, result: Any):
#         """Send function result back to Voice Live and trigger follow-up response."""
#         if not self._connection:
#             return

#         output_str = json.dumps(result) if not isinstance(result, str) else result
#         output_item = FunctionCallOutputItem(call_id=call_id, output=output_str)

#         try:
#             await self._connection.conversation.item.create(
#                 previous_item_id=item_id,
#                 item=output_item,
#             )
#             await self._connection.response.create()
#             logger.info(f"Function result sent and response triggered (call_id={call_id})")
#         except Exception as e:
#             await self._handle_send_error(e)

#     # ─── Context Handling ─────────────────────────────────

#     async def _handle_context(self, context):
#         """Handle context from OpenAILLMContextFrame or LLMContextFrame."""
#         if not self._context:
#             self._context = context

#             # Extract system instruction from context messages if not already set
#             messages = context.messages if hasattr(context, "messages") else []
#             for msg in messages:
#                 if msg.get("role") == "system":
#                     content = msg.get("content", "")
#                     if content and not self._system_instruction:
#                         self._system_instruction = str(content)
#                         if self._session_ready:
#                             await self._reconnect()
#                             return

#             await self._create_initial_response()
#         else:
#             self._context = context

#     async def _create_initial_response(self):
#         if self._disconnecting:
#             return
#         if not self._session_ready:
#             self._run_llm_when_session_ready = True
#             return

#         if self._inference_on_context_initialization:
#             try:
#                 await self._connection.response.create()
#                 logger.debug("Triggered initial response")
#             except Exception as e:
#                 logger.warning(f"Failed to trigger initial response: {e}")

#     # ─── Public API ───────────────────────────────────────

#     async def trigger_response(self):
#         """Manually trigger a response."""
#         if self._connection and self._session_ready:
#             await self._connection.response.create()

#     async def update_instructions(self, instructions: str):
#         """Update system instructions (requires reconnect)."""
#         self._system_instruction = instructions
#         if self._session_ready:
#             await self._reconnect()

#     # ─── Context Aggregator ───────────────────────────────

#     def create_context_aggregator(
#         self,
#         context: OpenAILLMContext,
#         *,
#         assistant_expects_stripped_words: bool = False,
#         **kwargs,
#     ):
#         """Create context aggregator pair.

#         Works with both old-style and new-style Pipecat aggregators.
#         """
#         # Try the universal aggregator first, but catch incompatibilities
#         # in transitional Pipecat versions
#         if HAS_UNIVERSAL_AGGREGATOR:
#             try:
#                 new_context = LLMContext.from_openai_context(context)
#                 return LLMContextAggregatorPair(new_context)
#             except (TypeError, AttributeError) as e:
#                 logger.warning(
#                     f"Universal aggregator failed ({e}), falling back to OpenAI-style"
#                 )

#         # Fallback — use OpenAI-style aggregators (works on all versions)
#         try:
#             from pipecat.services.openai.llm import (
#                 OpenAIUserContextAggregator,
#                 OpenAIAssistantContextAggregator,
#             )
#         except ImportError:
#             from pipecat.services.openai_llm_context import (
#                 OpenAIUserContextAggregator,
#                 OpenAIAssistantContextAggregator,
#             )

#         class _ContextPair:
#             def __init__(self, user_agg, assistant_agg):
#                 self._user = user_agg
#                 self._assistant = assistant_agg

#             def user(self):
#                 return self._user

#             def assistant(self):
#                 return self._assistant

#         return _ContextPair(
#             user_agg=OpenAIUserContextAggregator(context),
#             assistant_agg=OpenAIAssistantContextAggregator(context),
#         )






################################


################################


#
# azure_voicelive.py - Pipecat plugin for Azure Voice Live API
#
# Install: pip install azure-ai-voicelive[aiohttp] azure-identity pipecat-ai
#
# Compatible with Pipecat 0.0.102+
#


###### In this Sample 24000 Is converted with in plugin

# """Azure Voice Live API service implementation for Pipecat.

# Drop-in replacement for AzureRealtimeBetaLLMService using Azure's
# fully-managed Voice Live speech-to-speech API.
# """

# from __future__ import annotations

# import asyncio
# import base64
# import json
# import time
# import uuid
# from dataclasses import dataclass, field
# from typing import Any, Callable, Dict, List, Optional, Union

# from loguru import logger
# from pydantic import BaseModel, Field

# from pipecat.frames.frames import (
#     CancelFrame,
#     EndFrame,
#     Frame,
#     InputAudioRawFrame,
#     InputTextRawFrame,
#     InterruptionFrame,
#     LLMFullResponseEndFrame,
#     LLMFullResponseStartFrame,
#     LLMMessagesAppendFrame,
#     LLMSetToolsFrame,
#     LLMTextFrame,
#     StartFrame,
#     TranscriptionFrame,
#     TTSAudioRawFrame,
#     TTSStartedFrame,
#     TTSStoppedFrame,
#     TTSTextFrame,
#     UserStartedSpeakingFrame,
#     UserStoppedSpeakingFrame,
#     BotStartedSpeakingFrame,
#     BotStoppedSpeakingFrame,
# )
# from pipecat.processors.aggregators.openai_llm_context import (
#     OpenAILLMContext,
#     OpenAILLMContextFrame,
# )
# from pipecat.processors.frame_processor import FrameDirection
# from pipecat.services.llm_service import FunctionCallParams, LLMService

# # Conditional imports — handle differences across Pipecat versions
# try:
#     from pipecat.frames.frames import AggregationType
#     HAS_AGGREGATION_TYPE = True
# except ImportError:
#     HAS_AGGREGATION_TYPE = False

# try:
#     from pipecat.frames.frames import LLMContextFrame
#     HAS_LLM_CONTEXT_FRAME = True
# except ImportError:
#     HAS_LLM_CONTEXT_FRAME = False

# try:
#     from pipecat.processors.aggregators.llm_context import LLMContext
#     from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
#     from pipecat.processors.aggregators.llm_response import (
#         LLMAssistantAggregatorParams,
#         LLMUserAggregatorParams,
#     )
#     HAS_UNIVERSAL_AGGREGATOR = True
# except ImportError:
#     HAS_UNIVERSAL_AGGREGATOR = False

# try:
#     from pipecat.utils.time import time_now_iso8601
# except ImportError:
#     from datetime import datetime, timezone
#     def time_now_iso8601():
#         return datetime.now(timezone.utc).isoformat()

# # Azure Voice Live SDK imports
# try:
#     from azure.core.credentials import AzureKeyCredential
#     from azure.core.credentials_async import AsyncTokenCredential
#     from azure.ai.voicelive.aio import connect as voicelive_connect
#     from azure.ai.voicelive.models import (
#         AudioEchoCancellation,
#         AudioNoiseReduction,
#         AudioInputTranscriptionOptions,
#         AzureStandardVoice,
#         FunctionCallOutputItem,
#         FunctionTool,
#         InputAudioFormat,
#         ItemType,
#         Modality,
#         OutputAudioFormat,
#         RequestSession,
#         ServerEventType,
#         ServerVad,
#         Tool,
#         ToolChoiceLiteral,
#     )
# except ModuleNotFoundError as e:
#     logger.error(f"Exception: {e}")
#     logger.error(
#         "In order to use Azure Voice Live, you need to "
#         "`pip install azure-ai-voicelive[aiohttp] azure-identity`."
#     )
#     raise Exception(f"Missing module: {e}")


# # ─────────────────────────────────────────────────────────────
# # Constants
# # ─────────────────────────────────────────────────────────────

# MAX_CONSECUTIVE_FAILURES = 3
# CONNECTION_ESTABLISHED_THRESHOLD = 10.0


# # ─────────────────────────────────────────────────────────────
# # Configuration
# # ─────────────────────────────────────────────────────────────

# class AzureVoiceLiveVADParams(BaseModel):
#     """Voice Activity Detection parameters."""
#     threshold: float = Field(default=0.5)
#     prefix_padding_ms: int = Field(default=300)
#     silence_duration_ms: int = Field(default=500)


# class InputParams(BaseModel):
#     """Input parameters for Azure Voice Live."""
#     echo_cancellation: bool = Field(default=True)
#     noise_reduction: bool = Field(default=True)
#     noise_reduction_type: str = Field(default="azure_deep_noise_suppression")
#     vad: Optional[AzureVoiceLiveVADParams] = Field(default=None)
#     enable_input_transcription: bool = Field(default=True)
#     transcription_model: str = Field(default="whisper-1")
#     transcription_language: str = Field(default="")
#     extra: Optional[Dict[str, Any]] = Field(default_factory=dict)


# @dataclass
# class _VoiceLiveSettings:
#     """Internal settings container (no dependency on pipecat.services.settings)."""
#     model: str = "gpt-4o"
#     temperature: Optional[float] = None
#     echo_cancellation: bool = True
#     noise_reduction: bool = True
#     noise_reduction_type: str = "azure_deep_noise_suppression"
#     vad: Optional[AzureVoiceLiveVADParams] = None
#     enable_input_transcription: bool = True
#     transcription_model: str = "whisper-1"
#     transcription_language: str = ""


# # ─────────────────────────────────────────────────────────────
# # Main Service
# # ─────────────────────────────────────────────────────────────

# class AzureVoiceLiveLLMService(LLMService):
#     """Pipecat LLMService for Azure Voice Live API.

#     Drop-in replacement for AzureRealtimeBetaLLMService. Supports the same
#     pipeline patterns, context aggregators, function calling, and metrics.

#     Pipeline::

#         transport.input() → context_aggregator.user() →
#         AzureVoiceLiveLLMService → metrics → transcript →
#         transport.output() → context_aggregator.assistant()
#     """

#     def __init__(
#         self,
#         *,
#         endpoint: str,
#         credential: Union["AzureKeyCredential", "AsyncTokenCredential"],
#         model: str = "gpt-4o",
#         voice: str = "en-US-Ava:DragonHDLatestNeural",
#         system_instruction: Optional[str] = None,
#         instructions: Optional[str] = None,
#         tools: Optional[List[dict]] = None,
#         params: Optional[InputParams] = None,
#         inference_on_context_initialization: bool = True,
#         start_audio_paused: bool = False,
#         temperature: Optional[float] = None,
#         **kwargs,
#     ):
#         """Initialize the Azure Voice Live LLM service.

#         Args:
#             endpoint: Azure Voice Live endpoint URL.
#             credential: Azure API key credential or async token credential.
#             model: Model to use (gpt-4o, gpt-realtime, gpt-4.1, gpt-5, etc.).
#             voice: Voice ID — Azure voices like "en-US-Ava:DragonHDLatestNeural"
#                 or OpenAI voices like "alloy", "echo", "shimmer".
#             system_instruction: System prompt. Alias: ``instructions``.
#             instructions: Alias for system_instruction (compat with AzureRealtimeBeta).
#             tools: Tools/functions (OpenAI-format dicts from tool_schema.txt).
#             params: Audio/VAD/transcription parameters.
#             inference_on_context_initialization: Auto-generate response on first context.
#             start_audio_paused: Whether to start with audio input paused.
#             temperature: Generation temperature (stored, not all models use it).
#             **kwargs: Passed to LLMService.
#         """
#         params = params or InputParams()

#         # LLMService in pipecat 0.0.102 accepts **kwargs
#         super().__init__(**kwargs)

#         self._settings = _VoiceLiveSettings(
#             model=model,
#             temperature=temperature,
#             echo_cancellation=params.echo_cancellation,
#             noise_reduction=params.noise_reduction,
#             noise_reduction_type=params.noise_reduction_type,
#             vad=params.vad,
#             enable_input_transcription=params.enable_input_transcription,
#             transcription_model=params.transcription_model,
#             transcription_language=params.transcription_language,
#         )

#         self._endpoint = endpoint
#         self._credential = credential
#         self._voice = voice
#         self._system_instruction = system_instruction or instructions or ""
#         self._tools_from_init = tools
#         self._inference_on_context_initialization = inference_on_context_initialization
#         self._audio_input_paused = start_audio_paused
#         self._context: Optional[OpenAILLMContext] = None

#         # Connection state
#         self._connection = None
#         self._connection_context_manager = None
#         self._connection_task: Optional[asyncio.Task] = None
#         self._session_ready = False
#         self._disconnecting = False
#         self._run_llm_when_session_ready = False

#         # Speech/response state
#         self._user_is_speaking = False
#         self._bot_is_responding = False
#         self._bot_text_buffer = ""

#         self._sample_rate = 24000

#         # Reconnection tracking
#         self._consecutive_failures = 0
#         self._connection_start_time = None

#         # Function calling
#         self._function_handlers: Dict[str, Callable] = {}
#         self._pending_function_calls: Dict[str, Dict[str, Any]] = {}

#         # Bookkeeping for ending gracefully
#         self._end_frame_pending_bot_turn_finished: Optional[EndFrame] = None

#     # ─── Function Registration ────────────────────────────

#     def register_function(self, name: str, handler: Callable):
#         """Register a function handler (FunctionCallParams style).

#         Same API as AzureRealtimeBetaLLMService — existing handlers work unchanged.
#         """
#         self._function_handlers[name] = handler
#         logger.debug(f"Registered function handler: {name}")

#     def can_generate_metrics(self) -> bool:
#         return True

#     def set_audio_input_paused(self, paused: bool):
#         self._audio_input_paused = paused

#     # ─── Lifecycle ────────────────────────────────────────

#     async def start(self, frame: StartFrame):
#         await super().start(frame)
#         await self._connect()

#     async def stop(self, frame: EndFrame):
#         await super().stop(frame)
#         await self._disconnect()

#     async def cancel(self, frame: CancelFrame):
#         await super().cancel(frame)
#         await self._disconnect()

#     # ─── Frame Processing ─────────────────────────────────

#     async def process_frame(self, frame: Frame, direction: FrameDirection):
#         # Defer EndFrame if bot is still responding
#         if isinstance(frame, EndFrame):
#             if self._bot_is_responding:
#                 logger.debug("Deferring EndFrame until bot turn is finished")
#                 self._end_frame_pending_bot_turn_finished = frame
#                 return

#         await super().process_frame(frame, direction)

#         if isinstance(frame, TranscriptionFrame):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, OpenAILLMContextFrame):
#             await self._handle_context(frame.context)

#         elif HAS_LLM_CONTEXT_FRAME and isinstance(frame, LLMContextFrame):
#             await self._handle_context(frame.context)

#         elif isinstance(frame, InputAudioRawFrame):
#             # Log sample rate on first audio frame for debugging
#             if not hasattr(self, "_logged_input_rate"):
#                 incoming_rate = getattr(frame, "sample_rate", "unknown")
#                 logger.info(f"First audio frame received: sample_rate={incoming_rate}, size={len(frame.audio)} bytes")
#                 self._logged_input_rate = True
#             await self._send_user_audio(frame)
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, InputTextRawFrame):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, InterruptionFrame):
#             await self._handle_interruption()
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, UserStartedSpeakingFrame):
#             self._user_is_speaking = True
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, UserStoppedSpeakingFrame):
#             self._user_is_speaking = False
#             await self.start_ttfb_metrics()
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, (BotStartedSpeakingFrame, BotStoppedSpeakingFrame)):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, LLMMessagesAppendFrame):
#             pass  # Voice Live manages its own context

#         elif isinstance(frame, LLMSetToolsFrame):
#             pass  # TODO: runtime tool updates

#         else:
#             await self.push_frame(frame, direction)

#     # ─── Interruption ─────────────────────────────────────

#     async def _handle_interruption(self):
#         if self._bot_is_responding:
#             await self._set_bot_is_responding(False)
#             await self.push_frame(TTSStoppedFrame())

#     async def _set_bot_is_responding(self, responding: bool):
#         if self._bot_is_responding == responding:
#             return
#         self._bot_is_responding = responding

#         if not self._bot_is_responding and self._end_frame_pending_bot_turn_finished:
#             await self.queue_frame(self._end_frame_pending_bot_turn_finished)
#             self._end_frame_pending_bot_turn_finished = None

#     # ─── Connection ───────────────────────────────────────

#     async def _connect(self):
#         if self._connection:
#             return

#         logger.info(
#             f"Connecting to Azure Voice Live: endpoint={self._endpoint} model={self._settings.model}"
#         )
#         try:
#             self._connection_task = self.create_task(self._connection_task_handler())
#         except Exception as e:
#             await self.push_error(error_msg=f"Connection error: {e}", exception=e)

#     async def _connection_task_handler(self):
#         try:
#             self._connection_context_manager = voicelive_connect(
#                 endpoint=self._endpoint,
#                 credential=self._credential,
#                 model=self._settings.model,
#             )
#             connection = await self._connection_context_manager.__aenter__()
#             self._connection = connection

#             logger.info("Connected to Azure Voice Live")
#             self._connection_start_time = time.time()

#             # Configure session
#             await self._setup_session()

#             # Process events from Voice Live
#             async for event in connection:
#                 self._check_and_reset_failure_counter()
#                 try:
#                     await self._handle_event(event)
#                 except Exception as e:
#                     logger.exception(f"Error handling event: {e}")

#         except Exception as e:
#             if not self._disconnecting:
#                 should_reconnect = await self._handle_connection_error(e)
#                 if should_reconnect:
#                     await self._reconnect()

#     async def _setup_session(self):
#         if not self._connection:
#             return

#         # Voice config
#         voice_config = self._build_voice_config()
#         logger.info(f"Voice Live voice config: {voice_config}")

#         # VAD / turn detection
#         vad_params = self._settings.vad or AzureVoiceLiveVADParams()
#         turn_detection = ServerVad(
#             threshold=vad_params.threshold,
#             prefix_padding_ms=vad_params.prefix_padding_ms,
#             silence_duration_ms=vad_params.silence_duration_ms,
#         )

#         session_kwargs: Dict[str, Any] = {
#             "modalities": [Modality.TEXT, Modality.AUDIO],
#             "voice": voice_config,
#             "input_audio_format": InputAudioFormat.PCM16,
#             "output_audio_format": OutputAudioFormat.PCM16,
#             "turn_detection": turn_detection,
#         }

#         # System instruction
#         if self._system_instruction:
#             session_kwargs["instructions"] = self._system_instruction

#         # Audio enhancements
#         if self._settings.echo_cancellation:
#             session_kwargs["input_audio_echo_cancellation"] = AudioEchoCancellation()
#         if self._settings.noise_reduction:
#             session_kwargs["input_audio_noise_reduction"] = AudioNoiseReduction(
#                 type=self._settings.noise_reduction_type
#             )

#         # Transcription
#         if self._settings.enable_input_transcription:
#             session_kwargs["input_audio_transcription"] = AudioInputTranscriptionOptions(
#                 model=self._settings.transcription_model,
#                 language=self._settings.transcription_language,
#             )

#         # Tools — convert OpenAI-format dicts to FunctionTool objects
#         if self._tools_from_init:
#             tools = self._convert_tools(self._tools_from_init)
#             if tools:
#                 session_kwargs["tools"] = tools
#                 session_kwargs["tool_choice"] = ToolChoiceLiteral.AUTO

#         try:
#             session_config = RequestSession(**session_kwargs)
#             await self._connection.session.update(session=session_config)
#             logger.info("Voice Live session configured")
#         except Exception as e:
#             logger.error(f"Failed to configure session: {e}")
#             # Try again without voice (let server use default)
#             logger.info("Retrying session setup with default voice...")
#             try:
#                 session_kwargs.pop("voice", None)
#                 session_config = RequestSession(**session_kwargs)
#                 await self._connection.session.update(session=session_config)
#                 logger.info("Voice Live session configured (with default voice)")
#             except Exception as e2:
#                 logger.error(f"Session setup failed even with defaults: {e2}")
#                 await self.push_error(error_msg=f"Session setup failed: {e2}", exception=e2)

#     def _convert_tools(self, tools_list: List[dict]) -> List[FunctionTool]:
#         """Convert OpenAI-format tool dicts to Azure FunctionTool objects."""
#         result = []
#         for t in tools_list:
#             # Handle both {"type": "function", "function": {...}} and flat format
#             if "function" in t:
#                 func = t["function"]
#             else:
#                 func = t
#             result.append(
#                 FunctionTool(
#                     name=func.get("name", ""),
#                     description=func.get("description", ""),
#                     parameters=func.get("parameters", {}),
#                 )
#             )
#         return result

#     def _build_voice_config(self) -> Union[AzureStandardVoice, str]:
#         voice = self._voice
#         if "-" in voice and any(
#             voice.startswith(p)
#             for p in [
#                 "en-", "fr-", "de-", "es-", "it-", "ja-", "ko-",
#                 "zh-", "hi-", "pt-", "ar-", "ru-", "nl-", "pl-",
#                 "tr-", "th-", "vi-", "sv-", "da-", "fi-", "nb-",
#             ]
#         ):
#             return AzureStandardVoice(name=voice)
#         return voice

#     async def _disconnect(self):
#         logger.info("Disconnecting from Azure Voice Live")
#         try:
#             self._disconnecting = True
#             await self.stop_all_metrics()

#             if self._connection_task:
#                 await self.cancel_task(self._connection_task, timeout=1.0)
#                 self._connection_task = None

#             if self._connection_context_manager:
#                 try:
#                     await self._connection_context_manager.__aexit__(None, None, None)
#                 except Exception:
#                     pass
#                 self._connection = None
#                 self._connection_context_manager = None

#             self._session_ready = False
#             self._disconnecting = False
#         except Exception as e:
#             await self.push_error(error_msg=f"Error disconnecting: {e}", exception=e)

#     async def _reconnect(self):
#         await self._disconnect()
#         await self._connect()

#     def _check_and_reset_failure_counter(self):
#         if (
#             self._connection_start_time
#             and self._consecutive_failures > 0
#             and time.time() - self._connection_start_time >= CONNECTION_ESTABLISHED_THRESHOLD
#         ):
#             logger.info(
#                 f"Connection stable for {CONNECTION_ESTABLISHED_THRESHOLD}s, "
#                 f"resetting failure counter from {self._consecutive_failures} to 0"
#             )
#             self._consecutive_failures = 0

#     async def _handle_connection_error(self, error: Exception) -> bool:
#         self._consecutive_failures += 1
#         logger.warning(
#             f"Connection error ({self._consecutive_failures}/{MAX_CONSECUTIVE_FAILURES}): {error}"
#         )
#         if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
#             await self.push_error(
#                 error_msg=f"Max failures ({MAX_CONSECUTIVE_FAILURES}) reached",
#                 exception=error,
#             )
#             return False
#         logger.info(f"Attempting reconnection ({self._consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})")
#         return True

#     # ─── Sending Audio ────────────────────────────────────

#     async def _send_user_audio(self, frame: InputAudioRawFrame):
#         if self._audio_input_paused or self._disconnecting or not self._connection:
#             return
#         try:
#             audio = frame.audio
#             incoming_rate = getattr(frame, "sample_rate", 0) or 0

#             # Resample if the incoming audio is not 24kHz
#             if incoming_rate > 0 and incoming_rate != self._sample_rate:
#                 audio = self._resample_audio(audio, incoming_rate, self._sample_rate)

#             audio_b64 = base64.b64encode(audio).decode("utf-8")
#             await self._connection.input_audio_buffer.append(audio=audio_b64)
#         except Exception as e:
#             await self._handle_send_error(e)

#     @staticmethod
#     def _resample_audio(audio_bytes: bytes, from_rate: int, to_rate: int) -> bytes:
#         """Resample PCM16 mono audio from one sample rate to another.

#         Uses linear interpolation for upsampling (e.g. 8kHz → 24kHz).
#         """
#         import struct

#         if from_rate == to_rate:
#             return audio_bytes

#         # Decode PCM16 samples
#         num_samples = len(audio_bytes) // 2
#         samples = struct.unpack(f"<{num_samples}h", audio_bytes)

#         # Calculate ratio and output length
#         ratio = to_rate / from_rate
#         out_len = int(num_samples * ratio)

#         # Linear interpolation
#         resampled = []
#         for i in range(out_len):
#             src_pos = i / ratio
#             idx = int(src_pos)
#             frac = src_pos - idx

#             if idx + 1 < num_samples:
#                 val = samples[idx] * (1.0 - frac) + samples[idx + 1] * frac
#             else:
#                 val = samples[-1] if samples else 0

#             # Clamp to int16 range
#             val = max(-32768, min(32767, int(val)))
#             resampled.append(val)

#         return struct.pack(f"<{len(resampled)}h", *resampled)

#     async def _handle_send_error(self, error: Exception):
#         if self._disconnecting or not self._connection:
#             return
#         await self.push_error(error_msg=f"Send error: {error}")

#     # ─── Event Handling ───────────────────────────────────

#     async def _handle_event(self, event):
#         etype = event.type
#         # Convert to string for comparison with raw event types
#         etype_str = etype.value if hasattr(etype, "value") else str(etype)

#         # ── Session Created (initial handshake) ──
#         if etype_str == "session.created" or (
#             hasattr(ServerEventType, "SESSION_CREATED")
#             and etype == ServerEventType.SESSION_CREATED
#         ):
#             logger.info("Voice Live session created")
#             return

#         # ── Session Updated (config applied) ──
#         if etype == ServerEventType.SESSION_UPDATED:
#             self._session_ready = True
#             logger.info(f"Voice Live session ready: {event.session.id}")

#             if self._run_llm_when_session_ready:
#                 self._run_llm_when_session_ready = False
#                 await self._create_initial_response()

#         # ── User Speech (server-side VAD) ──
#         elif etype == ServerEventType.INPUT_AUDIO_BUFFER_SPEECH_STARTED:
#             logger.debug("VAD: user started speaking")
#             self._user_is_speaking = True
#             if self._bot_is_responding:
#                 await self.push_interruption_task_frame_and_wait()

#         elif etype == ServerEventType.INPUT_AUDIO_BUFFER_SPEECH_STOPPED:
#             logger.debug("VAD: user stopped speaking")
#             self._user_is_speaking = False
#             await self.start_ttfb_metrics()

#         # ── Input Transcription ──
#         elif etype == ServerEventType.CONVERSATION_ITEM_INPUT_AUDIO_TRANSCRIPTION_COMPLETED:
#             if hasattr(event, "transcript") and event.transcript:
#                 logger.debug(f"[Transcription:user] [{event.transcript}]")
#                 transcription_frame = TranscriptionFrame(
#                     text=event.transcript,
#                     user_id="",
#                     timestamp=time_now_iso8601(),
#                 )
#                 # Push UPSTREAM for context aggregator
#                 await self.push_frame(transcription_frame, FrameDirection.UPSTREAM)
#                 # Push DOWNSTREAM for TranscriptProcessor and RTVI
#                 await self.push_frame(transcription_frame, FrameDirection.DOWNSTREAM)

#         # ── Response Created ──
#         elif etype == ServerEventType.RESPONSE_CREATED:
#             logger.debug("Response created")

#         # ── Audio Delta (streaming audio output) ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_DELTA:
#             await self.stop_ttfb_metrics()

#             if not self._bot_is_responding:
#                 await self._set_bot_is_responding(True)
#                 await self.push_frame(TTSStartedFrame())
#                 await self.push_frame(LLMFullResponseStartFrame())

#             if hasattr(event, "delta") and event.delta:
#                 audio_bytes = (
#                     event.delta
#                     if isinstance(event.delta, bytes)
#                     else base64.b64decode(event.delta)
#                 )
#                 await self.push_frame(
#                     TTSAudioRawFrame(
#                         audio=audio_bytes,
#                         sample_rate=self._sample_rate,
#                         num_channels=1,
#                     )
#                 )

#         # ── Audio Done ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_DONE:
#             pass  # Wait for RESPONSE_DONE

#         # ── Text Delta ──
#         elif etype == ServerEventType.RESPONSE_TEXT_DELTA:
#             if hasattr(event, "delta") and event.delta:
#                 if not self._bot_is_responding:
#                     await self._set_bot_is_responding(True)
#                     await self.push_frame(LLMFullResponseStartFrame())
#                 self._bot_text_buffer += event.delta
#                 await self.push_frame(LLMTextFrame(text=event.delta))

#         # ── Output Audio Transcription ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_TRANSCRIPT_DELTA:
#             if hasattr(event, "delta") and event.delta:
#                 text = event.delta

#                 if not self._bot_is_responding:
#                     await self._set_bot_is_responding(True)
#                     await self.push_frame(TTSStartedFrame())
#                     await self.push_frame(LLMFullResponseStartFrame())

#                 # LLMTextFrame for RTVI
#                 llm_frame = LLMTextFrame(text=text)
#                 if hasattr(llm_frame, "append_to_context"):
#                     llm_frame.append_to_context = False
#                 await self.push_frame(llm_frame)

#                 # TTSTextFrame for context aggregator
#                 tts_kwargs = {"text": text}
#                 if HAS_AGGREGATION_TYPE:
#                     tts_frame = TTSTextFrame(text, aggregated_by=AggregationType.SENTENCE)
#                 else:
#                     tts_frame = TTSTextFrame(text)
#                 if hasattr(tts_frame, "includes_inter_frame_spaces"):
#                     tts_frame.includes_inter_frame_spaces = True
#                 await self.push_frame(tts_frame)

#         # ── Response Done (turn complete) ──
#         elif etype == ServerEventType.RESPONSE_DONE:
#             self._bot_text_buffer = ""

#             if self._bot_is_responding:
#                 await self._set_bot_is_responding(False)
#                 await self.push_frame(TTSStoppedFrame())
#                 await self.push_frame(LLMFullResponseEndFrame())

#             # Execute pending function calls whose arguments are ready
#             for call_id, fc_info in list(self._pending_function_calls.items()):
#                 if "arguments" in fc_info:
#                     await self._execute_function_call(fc_info)
#                     del self._pending_function_calls[call_id]

#         # ── Function Call Detection ──
#         elif etype == ServerEventType.CONVERSATION_ITEM_CREATED:
#             if hasattr(event, "item") and event.item.type == ItemType.FUNCTION_CALL:
#                 item = event.item
#                 self._pending_function_calls[item.call_id] = {
#                     "name": item.name,
#                     "call_id": item.call_id,
#                     "item_id": item.id,
#                 }
#                 logger.info(f"Function call initiated: {item.name} (call_id={item.call_id})")

#         elif etype == ServerEventType.RESPONSE_FUNCTION_CALL_ARGUMENTS_DONE:
#             call_id = event.call_id
#             if call_id in self._pending_function_calls:
#                 self._pending_function_calls[call_id]["arguments"] = event.arguments
#                 logger.info(f"Function arguments received for {call_id}")

#         # ── Errors ──
#         elif etype == ServerEventType.ERROR:
#             msg = event.error.message if hasattr(event, "error") else str(event)
#             if "no active response" not in msg.lower():
#                 logger.error(f"Voice Live error: {msg}")

#         else:
#             # Known events we can safely ignore (suppress noisy logs)
#             _ignored = {
#                 "response.output_item.added",
#                 "response.output_item.done",
#                 "response.content_part.added",
#                 "response.content_part.done",
#                 "response.audio_transcript.done",
#                 "response.function_call_arguments.delta",
#                 "input_audio_buffer.committed",
#             }
#             if etype_str not in _ignored:
#                 logger.debug(f"Unhandled Voice Live event: {etype_str}")

#     # ─── Function Call Execution ──────────────────────────

#     async def _execute_function_call(self, fc_info: Dict[str, Any]):
#         """Execute function call with FunctionCallParams (same as AzureRealtimeBeta)."""
#         name = fc_info["name"]
#         call_id = fc_info["call_id"]
#         item_id = fc_info["item_id"]
#         arguments_str = fc_info.get("arguments", "{}")

#         try:
#             arguments = json.loads(arguments_str) if isinstance(arguments_str, str) else arguments_str
#         except json.JSONDecodeError:
#             arguments = {}

#         handler = self._function_handlers.get(name)
#         if not handler:
#             logger.warning(f"No handler registered for function: {name}")
#             await self._send_function_output(call_id, item_id, {"error": f"Unknown function: {name}"})
#             return

#         # Result callback sends result back to Voice Live
#         async def result_callback(result):
#             logger.info(f"Function {name} completed, sending result to Voice Live")
#             await self._send_function_output(call_id, item_id, result)

#         # FunctionCallParams — same interface as AzureRealtimeBetaLLMService
#         params = FunctionCallParams(
#             function_name=name,
#             tool_call_id=call_id,
#             arguments=arguments,
#             result_callback=result_callback,
#             llm=self,
#             context=self._context,
#         )

#         try:
#             await handler(params)
#         except Exception as e:
#             logger.exception(f"Error executing function {name}")
#             await self._send_function_output(call_id, item_id, {"error": str(e)})

#     async def _send_function_output(self, call_id: str, item_id: str, result: Any):
#         """Send function result back to Voice Live and trigger follow-up response."""
#         if not self._connection:
#             return

#         output_str = json.dumps(result) if not isinstance(result, str) else result
#         output_item = FunctionCallOutputItem(call_id=call_id, output=output_str)

#         try:
#             await self._connection.conversation.item.create(
#                 previous_item_id=item_id,
#                 item=output_item,
#             )
#             await self._connection.response.create()
#             logger.info(f"Function result sent and response triggered (call_id={call_id})")
#         except Exception as e:
#             await self._handle_send_error(e)

#     # ─── Context Handling ─────────────────────────────────

#     async def _handle_context(self, context):
#         """Handle context from OpenAILLMContextFrame or LLMContextFrame."""
#         if not self._context:
#             self._context = context

#             # Extract system instruction from context messages if not already set
#             messages = context.messages if hasattr(context, "messages") else []
#             for msg in messages:
#                 if msg.get("role") == "system":
#                     content = msg.get("content", "")
#                     if content and not self._system_instruction:
#                         self._system_instruction = str(content)
#                         if self._session_ready:
#                             await self._reconnect()
#                             return

#             await self._create_initial_response()
#         else:
#             self._context = context

#     async def _create_initial_response(self):
#         if self._disconnecting:
#             return
#         if not self._session_ready:
#             self._run_llm_when_session_ready = True
#             return

#         if self._inference_on_context_initialization:
#             try:
#                 await self._connection.response.create()
#                 logger.debug("Triggered initial response")
#             except Exception as e:
#                 logger.warning(f"Failed to trigger initial response: {e}")

#     # ─── Public API ───────────────────────────────────────

#     async def trigger_response(self):
#         """Manually trigger a response."""
#         if self._connection and self._session_ready:
#             await self._connection.response.create()

#     async def update_instructions(self, instructions: str):
#         """Update system instructions (requires reconnect)."""
#         self._system_instruction = instructions
#         if self._session_ready:
#             await self._reconnect()

#     # ─── Context Aggregator ───────────────────────────────

#     def create_context_aggregator(
#         self,
#         context: OpenAILLMContext,
#         *,
#         assistant_expects_stripped_words: bool = False,
#         **kwargs,
#     ):
#         """Create context aggregator pair.

#         Works with both old-style and new-style Pipecat aggregators.
#         """
#         # Try the universal aggregator first, but catch incompatibilities
#         # in transitional Pipecat versions
#         if HAS_UNIVERSAL_AGGREGATOR:
#             try:
#                 new_context = LLMContext.from_openai_context(context)
#                 return LLMContextAggregatorPair(new_context)
#             except (TypeError, AttributeError) as e:
#                 logger.warning(
#                     f"Universal aggregator failed ({e}), falling back to OpenAI-style"
#                 )

#         # Fallback — use OpenAI-style aggregators (works on all versions)
#         try:
#             from pipecat.services.openai.llm import (
#                 OpenAIUserContextAggregator,
#                 OpenAIAssistantContextAggregator,
#             )
#         except ImportError:
#             from pipecat.services.openai_llm_context import (
#                 OpenAIUserContextAggregator,
#                 OpenAIAssistantContextAggregator,
#             )

#         class _ContextPair:
#             def __init__(self, user_agg, assistant_agg):
#                 self._user = user_agg
#                 self._assistant = assistant_agg

#             def user(self):
#                 return self._user

#             def assistant(self):
#                 return self._assistant

#         return _ContextPair(
#             user_agg=OpenAIUserContextAggregator(context),
#             assistant_agg=OpenAIAssistantContextAggregator(context),
#         )



# #########################
# #### Interruption Issue Solution
# #########################
# """Azure Voice Live API service implementation for Pipecat.

# Drop-in replacement for AzureRealtimeBetaLLMService using Azure's
# fully-managed Voice Live speech-to-speech API.

# Interruption handling (minimal approach):
#   - On SPEECH_STARTED, if bot is responding, cancel the server-side
#     response and push an interruption frame through the pipeline.
#   - On SPEECH_STOPPED, do NOT manually create a new response — the
#     server-side VAD handles that automatically.
# """

# from __future__ import annotations

# import asyncio
# import base64
# import json
# import time
# import uuid
# from dataclasses import dataclass, field
# from typing import Any, Callable, Dict, List, Optional, Union

# from loguru import logger
# from pydantic import BaseModel, Field

# from pipecat.frames.frames import (
#     CancelFrame,
#     EndFrame,
#     Frame,
#     InputAudioRawFrame,
#     InputTextRawFrame,
#     InterruptionFrame,
#     LLMFullResponseEndFrame,
#     LLMFullResponseStartFrame,
#     LLMMessagesAppendFrame,
#     LLMSetToolsFrame,
#     LLMTextFrame,
#     StartFrame,
#     TranscriptionFrame,
#     TTSAudioRawFrame,
#     TTSStartedFrame,
#     TTSStoppedFrame,
#     TTSTextFrame,
#     UserStartedSpeakingFrame,
#     UserStoppedSpeakingFrame,
#     BotStartedSpeakingFrame,
#     BotStoppedSpeakingFrame,
# )
# from pipecat.processors.aggregators.openai_llm_context import (
#     OpenAILLMContext,
#     OpenAILLMContextFrame,
# )
# from pipecat.processors.frame_processor import FrameDirection
# from pipecat.services.llm_service import FunctionCallParams, LLMService

# # Conditional imports — handle differences across Pipecat versions
# try:
#     from pipecat.frames.frames import AggregationType
#     HAS_AGGREGATION_TYPE = True
# except ImportError:
#     HAS_AGGREGATION_TYPE = False

# try:
#     from pipecat.frames.frames import LLMContextFrame
#     HAS_LLM_CONTEXT_FRAME = True
# except ImportError:
#     HAS_LLM_CONTEXT_FRAME = False

# try:
#     from pipecat.processors.aggregators.llm_context import LLMContext
#     from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
#     from pipecat.processors.aggregators.llm_response import (
#         LLMAssistantAggregatorParams,
#         LLMUserAggregatorParams,
#     )
#     HAS_UNIVERSAL_AGGREGATOR = True
# except ImportError:
#     HAS_UNIVERSAL_AGGREGATOR = False

# try:
#     from pipecat.utils.time import time_now_iso8601
# except ImportError:
#     from datetime import datetime, timezone
#     def time_now_iso8601():
#         return datetime.now(timezone.utc).isoformat()

# # Azure Voice Live SDK imports
# try:
#     from azure.core.credentials import AzureKeyCredential
#     from azure.core.credentials_async import AsyncTokenCredential
#     from azure.ai.voicelive.aio import connect as voicelive_connect
#     from azure.ai.voicelive.models import (
#         AudioEchoCancellation,
#         AudioNoiseReduction,
#         AudioInputTranscriptionOptions,
#         AzureStandardVoice,
#         FunctionCallOutputItem,
#         FunctionTool,
#         InputAudioFormat,
#         ItemType,
#         Modality,
#         OutputAudioFormat,
#         RequestSession,
#         ServerEventType,
#         ServerVad,
#         Tool,
#         ToolChoiceLiteral,
#     )
# except ModuleNotFoundError as e:
#     logger.error(f"Exception: {e}")
#     logger.error(
#         "In order to use Azure Voice Live, you need to "
#         "`pip install azure-ai-voicelive[aiohttp] azure-identity`."
#     )
#     raise Exception(f"Missing module: {e}")


# # ─────────────────────────────────────────────────────────────
# # Constants
# # ─────────────────────────────────────────────────────────────

# MAX_CONSECUTIVE_FAILURES = 3
# CONNECTION_ESTABLISHED_THRESHOLD = 10.0


# # ─────────────────────────────────────────────────────────────
# # Configuration
# # ─────────────────────────────────────────────────────────────

# class AzureVoiceLiveVADParams(BaseModel):
#     """Voice Activity Detection parameters."""
#     threshold: float = Field(default=0.5)
#     prefix_padding_ms: int = Field(default=300)
#     silence_duration_ms: int = Field(default=500)


# class InputParams(BaseModel):
#     """Input parameters for Azure Voice Live."""
#     echo_cancellation: bool = Field(default=True)
#     noise_reduction: bool = Field(default=True)
#     noise_reduction_type: str = Field(default="azure_deep_noise_suppression")
#     vad: Optional[AzureVoiceLiveVADParams] = Field(default=None)
#     enable_input_transcription: bool = Field(default=True)
#     transcription_model: str = Field(default="whisper-1")
#     transcription_language: str = Field(default="")
#     extra: Optional[Dict[str, Any]] = Field(default_factory=dict)


# @dataclass
# class _VoiceLiveSettings:
#     """Internal settings container (no dependency on pipecat.services.settings)."""
#     model: str = "gpt-4.1"
#     temperature: Optional[float] = None
#     echo_cancellation: bool = True
#     noise_reduction: bool = True
#     noise_reduction_type: str = "azure_deep_noise_suppression"
#     vad: Optional[AzureVoiceLiveVADParams] = None
#     enable_input_transcription: bool = True
#     transcription_model: str = "whisper-1"
#     transcription_language: str = ""


# # ─────────────────────────────────────────────────────────────
# # Main Service
# # ─────────────────────────────────────────────────────────────

# class AzureVoiceLiveLLMService(LLMService):
#     """Pipecat LLMService for Azure Voice Live API.

#     Drop-in replacement for AzureRealtimeBetaLLMService. Supports the same
#     pipeline patterns, context aggregators, function calling, and metrics.

#     Pipeline::

#         transport.input() → context_aggregator.user() →
#         AzureVoiceLiveLLMService → metrics → transcript →
#         transport.output() → context_aggregator.assistant()
#     """

#     def __init__(
#         self,
#         *,
#         endpoint: str,
#         credential: Union["AzureKeyCredential", "AsyncTokenCredential"],
#         model: str = "gpt-4o",
#         voice: str = "en-US-Ava:DragonHDLatestNeural",
#         system_instruction: Optional[str] = None,
#         instructions: Optional[str] = None,
#         tools: Optional[List[dict]] = None,
#         params: Optional[InputParams] = None,
#         inference_on_context_initialization: bool = True,
#         start_audio_paused: bool = False,
#         temperature: Optional[float] = None,
#         **kwargs,
#     ):
#         """Initialize the Azure Voice Live LLM service.

#         Args:
#             endpoint: Azure Voice Live endpoint URL.
#             credential: Azure API key credential or async token credential.
#             model: Model to use (gpt-4o, gpt-realtime, gpt-4.1, gpt-5, etc.).
#             voice: Voice ID — Azure voices like "en-US-Ava:DragonHDLatestNeural"
#                 or OpenAI voices like "alloy", "echo", "shimmer".
#             system_instruction: System prompt. Alias: ``instructions``.
#             instructions: Alias for system_instruction (compat with AzureRealtimeBeta).
#             tools: Tools/functions (OpenAI-format dicts from tool_schema.txt).
#             params: Audio/VAD/transcription parameters.
#             inference_on_context_initialization: Auto-generate response on first context.
#             start_audio_paused: Whether to start with audio input paused.
#             temperature: Generation temperature (stored, not all models use it).
#             **kwargs: Passed to LLMService.
#         """
#         params = params or InputParams()

#         # LLMService in pipecat 0.0.102 accepts **kwargs
#         super().__init__(**kwargs)

#         self._settings = _VoiceLiveSettings(
#             model=model,
#             temperature=temperature,
#             echo_cancellation=params.echo_cancellation,
#             noise_reduction=params.noise_reduction,
#             noise_reduction_type=params.noise_reduction_type,
#             vad=params.vad,
#             enable_input_transcription=params.enable_input_transcription,
#             transcription_model=params.transcription_model,
#             transcription_language=params.transcription_language,
#         )

#         self._endpoint = endpoint
#         self._credential = credential
#         self._voice = voice
#         self._system_instruction = system_instruction or instructions or ""
#         self._tools_from_init = tools
#         self._inference_on_context_initialization = inference_on_context_initialization
#         self._audio_input_paused = start_audio_paused
#         self._context: Optional[OpenAILLMContext] = None

#         # Connection state
#         self._connection = None
#         self._connection_context_manager = None
#         self._connection_task: Optional[asyncio.Task] = None
#         self._session_ready = False
#         self._disconnecting = False
#         self._run_llm_when_session_ready = False

#         # Speech/response state
#         self._user_is_speaking = False
#         self._bot_is_responding = False
#         self._bot_text_buffer = ""

#         self._sample_rate = 24000

#         # Reconnection tracking
#         self._consecutive_failures = 0
#         self._connection_start_time = None

#         # Function calling
#         self._function_handlers: Dict[str, Callable] = {}
#         self._pending_function_calls: Dict[str, Dict[str, Any]] = {}

#         # Bookkeeping for ending gracefully
#         self._end_frame_pending_bot_turn_finished: Optional[EndFrame] = None

#     # ─── Function Registration ────────────────────────────

#     def register_function(self, name: str, handler: Callable):
#         """Register a function handler (FunctionCallParams style).

#         Same API as AzureRealtimeBetaLLMService — existing handlers work unchanged.
#         """
#         self._function_handlers[name] = handler
#         logger.debug(f"Registered function handler: {name}")

#     def can_generate_metrics(self) -> bool:
#         return True

#     def set_audio_input_paused(self, paused: bool):
#         self._audio_input_paused = paused

#     # ─── Lifecycle ────────────────────────────────────────

#     async def start(self, frame: StartFrame):
#         await super().start(frame)
#         await self._connect()

#     async def stop(self, frame: EndFrame):
#         await super().stop(frame)
#         await self._disconnect()

#     async def cancel(self, frame: CancelFrame):
#         await super().cancel(frame)
#         await self._disconnect()

#     # ─── Frame Processing ─────────────────────────────────

#     async def process_frame(self, frame: Frame, direction: FrameDirection):
#         # Defer EndFrame if bot is still responding
#         if isinstance(frame, EndFrame):
#             if self._bot_is_responding:
#                 logger.debug("Deferring EndFrame until bot turn is finished")
#                 self._end_frame_pending_bot_turn_finished = frame
#                 return

#         await super().process_frame(frame, direction)

#         if isinstance(frame, TranscriptionFrame):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, OpenAILLMContextFrame):
#             await self._handle_context(frame.context)

#         elif HAS_LLM_CONTEXT_FRAME and isinstance(frame, LLMContextFrame):
#             await self._handle_context(frame.context)

#         elif isinstance(frame, InputAudioRawFrame):
#             # Log sample rate on first audio frame for debugging
#             if not hasattr(self, "_logged_input_rate"):
#                 incoming_rate = getattr(frame, "sample_rate", "unknown")
#                 logger.info(f"First audio frame received: sample_rate={incoming_rate}, size={len(frame.audio)} bytes")
#                 self._logged_input_rate = True
#             await self._send_user_audio(frame)
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, InputTextRawFrame):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, InterruptionFrame):
#             await self._handle_interruption()
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, UserStartedSpeakingFrame):
#             self._user_is_speaking = True
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, UserStoppedSpeakingFrame):
#             self._user_is_speaking = False
#             await self.start_ttfb_metrics()
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, (BotStartedSpeakingFrame, BotStoppedSpeakingFrame)):
#             await self.push_frame(frame, direction)

#         elif isinstance(frame, LLMMessagesAppendFrame):
#             pass  # Voice Live manages its own context

#         elif isinstance(frame, LLMSetToolsFrame):
#             pass  # TODO: runtime tool updates

#         else:
#             await self.push_frame(frame, direction)

#     # ─── Interruption ─────────────────────────────────────

#     async def _handle_interruption(self):
#         if self._bot_is_responding:
#             await self._set_bot_is_responding(False)
#             await self.push_frame(TTSStoppedFrame())

#     async def _set_bot_is_responding(self, responding: bool):
#         if self._bot_is_responding == responding:
#             return
#         self._bot_is_responding = responding

#         if not self._bot_is_responding and self._end_frame_pending_bot_turn_finished:
#             await self.queue_frame(self._end_frame_pending_bot_turn_finished)
#             self._end_frame_pending_bot_turn_finished = None

#     # ─── Connection ───────────────────────────────────────

#     async def _connect(self):
#         if self._connection:
#             return

#         logger.info(
#             f"Connecting to Azure Voice Live: endpoint={self._endpoint} model={self._settings.model}"
#         )
#         try:
#             self._connection_task = self.create_task(self._connection_task_handler())
#         except Exception as e:
#             await self.push_error(error_msg=f"Connection error: {e}", exception=e)

#     async def _connection_task_handler(self):
#         try:
#             self._connection_context_manager = voicelive_connect(
#                 endpoint=self._endpoint,
#                 credential=self._credential,
#                 model=self._settings.model,
#             )
#             connection = await self._connection_context_manager.__aenter__()
#             self._connection = connection

#             logger.info("Connected to Azure Voice Live")
#             self._connection_start_time = time.time()

#             # Configure session
#             await self._setup_session()

#             # Process events from Voice Live
#             async for event in connection:
#                 self._check_and_reset_failure_counter()
#                 try:
#                     await self._handle_event(event)
#                 except Exception as e:
#                     logger.exception(f"Error handling event: {e}")

#         except Exception as e:
#             if not self._disconnecting:
#                 should_reconnect = await self._handle_connection_error(e)
#                 if should_reconnect:
#                     await self._reconnect()

#     async def _setup_session(self):
#         if not self._connection:
#             return

#         # Voice config
#         voice_config = self._build_voice_config()
#         logger.info(f"Voice Live voice config: {voice_config}")

#         # VAD / turn detection
#         vad_params = self._settings.vad or AzureVoiceLiveVADParams()
#         turn_detection = ServerVad(
#             threshold=vad_params.threshold,
#             prefix_padding_ms=vad_params.prefix_padding_ms,
#             silence_duration_ms=vad_params.silence_duration_ms,
#         )

#         session_kwargs: Dict[str, Any] = {
#             "modalities": [Modality.TEXT, Modality.AUDIO],
#             "voice": voice_config,
#             "input_audio_format": InputAudioFormat.PCM16,
#             "output_audio_format": OutputAudioFormat.PCM16,
#             "turn_detection": turn_detection,
#         }

#         # System instruction
#         if self._system_instruction:
#             session_kwargs["instructions"] = self._system_instruction

#         # Audio enhancements
#         if self._settings.echo_cancellation:
#             session_kwargs["input_audio_echo_cancellation"] = AudioEchoCancellation()
#         if self._settings.noise_reduction:
#             session_kwargs["input_audio_noise_reduction"] = AudioNoiseReduction(
#                 type=self._settings.noise_reduction_type
#             )

#         # Transcription
#         if self._settings.enable_input_transcription:
#             session_kwargs["input_audio_transcription"] = AudioInputTranscriptionOptions(
#                 model=self._settings.transcription_model,
#                 language=self._settings.transcription_language,
#             )

#         # Tools — convert OpenAI-format dicts to FunctionTool objects
#         if self._tools_from_init:
#             tools = self._convert_tools(self._tools_from_init)
#             if tools:
#                 session_kwargs["tools"] = tools
#                 session_kwargs["tool_choice"] = ToolChoiceLiteral.AUTO

#         try:
#             session_config = RequestSession(**session_kwargs)
#             await self._connection.session.update(session=session_config)
#             logger.info("Voice Live session configured")
#         except Exception as e:
#             logger.error(f"Failed to configure session: {e}")
#             # Try again without voice (let server use default)
#             logger.info("Retrying session setup with default voice...")
#             try:
#                 session_kwargs.pop("voice", None)
#                 session_config = RequestSession(**session_kwargs)
#                 await self._connection.session.update(session=session_config)
#                 logger.info("Voice Live session configured (with default voice)")
#             except Exception as e2:
#                 logger.error(f"Session setup failed even with defaults: {e2}")
#                 await self.push_error(error_msg=f"Session setup failed: {e2}", exception=e2)

#     def _convert_tools(self, tools_list: List[dict]) -> List[FunctionTool]:
#         """Convert OpenAI-format tool dicts to Azure FunctionTool objects."""
#         result = []
#         for t in tools_list:
#             # Handle both {"type": "function", "function": {...}} and flat format
#             if "function" in t:
#                 func = t["function"]
#             else:
#                 func = t
#             result.append(
#                 FunctionTool(
#                     name=func.get("name", ""),
#                     description=func.get("description", ""),
#                     parameters=func.get("parameters", {}),
#                 )
#             )
#         return result

#     def _build_voice_config(self) -> Union[AzureStandardVoice, str]:
#         voice = self._voice
#         if "-" in voice and any(
#             voice.startswith(p)
#             for p in [
#                 "en-", "fr-", "de-", "es-", "it-", "ja-", "ko-",
#                 "zh-", "hi-", "pt-", "ar-", "ru-", "nl-", "pl-",
#                 "tr-", "th-", "vi-", "sv-", "da-", "fi-", "nb-",
#             ]
#         ):
#             return AzureStandardVoice(name=voice)
#         return voice

#     async def _disconnect(self):
#         logger.info("Disconnecting from Azure Voice Live")
#         try:
#             self._disconnecting = True
#             await self.stop_all_metrics()

#             if self._connection_task:
#                 await self.cancel_task(self._connection_task, timeout=1.0)
#                 self._connection_task = None

#             if self._connection_context_manager:
#                 try:
#                     await self._connection_context_manager.__aexit__(None, None, None)
#                 except Exception:
#                     pass
#                 self._connection = None
#                 self._connection_context_manager = None

#             self._session_ready = False
#             self._disconnecting = False
#         except Exception as e:
#             await self.push_error(error_msg=f"Error disconnecting: {e}", exception=e)

#     async def _reconnect(self):
#         await self._disconnect()
#         await self._connect()

#     def _check_and_reset_failure_counter(self):
#         if (
#             self._connection_start_time
#             and self._consecutive_failures > 0
#             and time.time() - self._connection_start_time >= CONNECTION_ESTABLISHED_THRESHOLD
#         ):
#             logger.info(
#                 f"Connection stable for {CONNECTION_ESTABLISHED_THRESHOLD}s, "
#                 f"resetting failure counter from {self._consecutive_failures} to 0"
#             )
#             self._consecutive_failures = 0

#     async def _handle_connection_error(self, error: Exception) -> bool:
#         self._consecutive_failures += 1
#         logger.warning(
#             f"Connection error ({self._consecutive_failures}/{MAX_CONSECUTIVE_FAILURES}): {error}"
#         )
#         if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
#             await self.push_error(
#                 error_msg=f"Max failures ({MAX_CONSECUTIVE_FAILURES}) reached",
#                 exception=error,
#             )
#             return False
#         logger.info(f"Attempting reconnection ({self._consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})")
#         return True

#     # ─── Sending Audio ────────────────────────────────────

#     async def _send_user_audio(self, frame: InputAudioRawFrame):
#         if self._audio_input_paused or self._disconnecting or not self._connection:
#             return
#         try:
#             audio = frame.audio
#             incoming_rate = getattr(frame, "sample_rate", 0) or 0

#             # Resample if the incoming audio is not 24kHz
#             if incoming_rate > 0 and incoming_rate != self._sample_rate:
#                 audio = self._resample_audio(audio, incoming_rate, self._sample_rate)

#             audio_b64 = base64.b64encode(audio).decode("utf-8")
#             await self._connection.input_audio_buffer.append(audio=audio_b64)
#         except Exception as e:
#             await self._handle_send_error(e)

#     @staticmethod
#     def _resample_audio(audio_bytes: bytes, from_rate: int, to_rate: int) -> bytes:
#         """Resample PCM16 mono audio from one sample rate to another.

#         Uses linear interpolation for upsampling (e.g. 8kHz → 24kHz).
#         """
#         import struct

#         if from_rate == to_rate:
#             return audio_bytes

#         # Decode PCM16 samples
#         num_samples = len(audio_bytes) // 2
#         samples = struct.unpack(f"<{num_samples}h", audio_bytes)

#         # Calculate ratio and output length
#         ratio = to_rate / from_rate
#         out_len = int(num_samples * ratio)

#         # Linear interpolation
#         resampled = []
#         for i in range(out_len):
#             src_pos = i / ratio
#             idx = int(src_pos)
#             frac = src_pos - idx

#             if idx + 1 < num_samples:
#                 val = samples[idx] * (1.0 - frac) + samples[idx + 1] * frac
#             else:
#                 val = samples[-1] if samples else 0

#             # Clamp to int16 range
#             val = max(-32768, min(32767, int(val)))
#             resampled.append(val)

#         return struct.pack(f"<{len(resampled)}h", *resampled)

#     async def _handle_send_error(self, error: Exception):
#         if self._disconnecting or not self._connection:
#             return
#         await self.push_error(error_msg=f"Send error: {error}")

#     # ─── Event Handling ───────────────────────────────────

#     async def _handle_event(self, event):
#         etype = event.type
#         # Convert to string for comparison with raw event types
#         etype_str = etype.value if hasattr(etype, "value") else str(etype)

#         # ── Session Created (initial handshake) ──
#         if etype_str == "session.created" or (
#             hasattr(ServerEventType, "SESSION_CREATED")
#             and etype == ServerEventType.SESSION_CREATED
#         ):
#             logger.info("Voice Live session created")
#             return

#         # ── Session Updated (config applied) ──
#         if etype == ServerEventType.SESSION_UPDATED:
#             self._session_ready = True
#             logger.info(f"Voice Live session ready: {event.session.id}")

#             if self._run_llm_when_session_ready:
#                 self._run_llm_when_session_ready = False
#                 await self._create_initial_response()

#         # ──────────────────────────────────────────────────
#         # User Speech (server-side VAD)
#         #
#         # CHANGED: On barge-in, cancel the server-side response
#         # before pushing the interruption frame. This tells Azure
#         # to stop generating audio/text for the old response.
#         #
#         # We do NOT manually call response.create() anywhere —
#         # the server-side VAD automatically creates a new response
#         # when the user stops speaking.
#         # ──────────────────────────────────────────────────
#         elif etype == ServerEventType.INPUT_AUDIO_BUFFER_SPEECH_STARTED:
#             logger.info("VAD: user started speaking")
#             self._user_is_speaking = True
#             if self._bot_is_responding:
#                 logger.info("VAD: barge-in detected — cancelling server response")
#                 self._bot_is_responding = False
#                 if self._connection:
#                     try:
#                         await self._connection.response.cancel()
#                     except Exception as e:
#                         logger.debug(f"response.cancel() failed: {e}")
#                 await self.push_frame(TTSStoppedFrame())
#             # Always trigger pipeline interruption non-blocking.
#             # Even when _bot_is_responding=False, Genesys may still be
#             # playing buffered audio — this ensures the barge-in signal
#             # is sent immediately without blocking the event loop.
#             asyncio.create_task(self.push_interruption_task_frame_and_wait())


#         elif etype == ServerEventType.INPUT_AUDIO_BUFFER_SPEECH_STOPPED:
#             logger.info("VAD: user stopped speaking")
#             self._user_is_speaking = False
#             await self.start_ttfb_metrics()
#             # NOTE: Do NOT call response.create() here.
#             # The server-side VAD automatically triggers a new response.

#         # ── Input Transcription ──
#         elif etype == ServerEventType.CONVERSATION_ITEM_INPUT_AUDIO_TRANSCRIPTION_COMPLETED:
#             if hasattr(event, "transcript") and event.transcript:
#                 logger.debug(f"[Transcription:user] [{event.transcript}]")
#                 transcription_frame = TranscriptionFrame(
#                     text=event.transcript,
#                     user_id="",
#                     timestamp=time_now_iso8601(),
#                 )
#                 # Push UPSTREAM for context aggregator
#                 await self.push_frame(transcription_frame, FrameDirection.UPSTREAM)
#                 # Push DOWNSTREAM for TranscriptProcessor and RTVI
#                 await self.push_frame(transcription_frame, FrameDirection.DOWNSTREAM)

#         # ── Response Created ──
#         elif etype == ServerEventType.RESPONSE_CREATED:
#             logger.debug("Response created")

#         # ── Audio Delta (streaming audio output) ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_DELTA:
#             await self.stop_ttfb_metrics()
#             if not self._user_is_speaking:   # guard: ignore deltas during barge-in
#                 if not self._bot_is_responding:
#                     await self._set_bot_is_responding(True)
#                     await self.push_frame(TTSStartedFrame())
#                     await self.push_frame(LLMFullResponseStartFrame())

#                 if hasattr(event, "delta") and event.delta:
#                     audio_bytes = (
#                         event.delta
#                         if isinstance(event.delta, bytes)
#                         else base64.b64decode(event.delta)
#                     )
#                     await self.push_frame(
#                         TTSAudioRawFrame(
#                             audio=audio_bytes,
#                             sample_rate=self._sample_rate,
#                             num_channels=1,
#                         )
#                     )

#         # ── Audio Done ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_DONE:
#             pass  # Wait for RESPONSE_DONE

#         # ── Text Delta ──
#         elif etype == ServerEventType.RESPONSE_TEXT_DELTA:
#             if hasattr(event, "delta") and event.delta:
#                 if not self._bot_is_responding:
#                     await self._set_bot_is_responding(True)
#                     await self.push_frame(LLMFullResponseStartFrame())
#                 self._bot_text_buffer += event.delta
#                 await self.push_frame(LLMTextFrame(text=event.delta))

#         # ── Output Audio Transcription ──
#         elif etype == ServerEventType.RESPONSE_AUDIO_TRANSCRIPT_DELTA:
#             if hasattr(event, "delta") and event.delta:
#                 text = event.delta

#                 if not self._bot_is_responding:
#                     await self._set_bot_is_responding(True)
#                     await self.push_frame(TTSStartedFrame())
#                     await self.push_frame(LLMFullResponseStartFrame())

#                 # LLMTextFrame for RTVI
#                 llm_frame = LLMTextFrame(text=text)
#                 if hasattr(llm_frame, "append_to_context"):
#                     llm_frame.append_to_context = False
#                 await self.push_frame(llm_frame)

#                 # TTSTextFrame for context aggregator
#                 if HAS_AGGREGATION_TYPE:
#                     tts_frame = TTSTextFrame(text, aggregated_by=AggregationType.SENTENCE)
#                 else:
#                     tts_frame = TTSTextFrame(text)
#                 if hasattr(tts_frame, "includes_inter_frame_spaces"):
#                     tts_frame.includes_inter_frame_spaces = True
#                 await self.push_frame(tts_frame)

#         # ── Response Done (turn complete) ──
#         elif etype == ServerEventType.RESPONSE_DONE:
#             self._bot_text_buffer = ""

#             if self._bot_is_responding:
#                 await self._set_bot_is_responding(False)
#                 await self.push_frame(TTSStoppedFrame())
#                 await self.push_frame(LLMFullResponseEndFrame())

#             # Execute pending function calls whose arguments are ready
#             for call_id, fc_info in list(self._pending_function_calls.items()):
#                 if "arguments" in fc_info:
#                     await self._execute_function_call(fc_info)
#                     del self._pending_function_calls[call_id]

#         # ── Function Call Detection ──
#         elif etype == ServerEventType.CONVERSATION_ITEM_CREATED:
#             if hasattr(event, "item") and event.item.type == ItemType.FUNCTION_CALL:
#                 item = event.item
#                 self._pending_function_calls[item.call_id] = {
#                     "name": item.name,
#                     "call_id": item.call_id,
#                     "item_id": item.id,
#                 }
#                 logger.info(f"Function call initiated: {item.name} (call_id={item.call_id})")

#         elif etype == ServerEventType.RESPONSE_FUNCTION_CALL_ARGUMENTS_DONE:
#             call_id = event.call_id
#             if call_id in self._pending_function_calls:
#                 self._pending_function_calls[call_id]["arguments"] = event.arguments
#                 logger.info(f"Function arguments received for {call_id}")

#         # ── Errors ──
#         elif etype == ServerEventType.ERROR:
#             msg = event.error.message if hasattr(event, "error") else str(event)
#             if "no active response" not in msg.lower():
#                 logger.error(f"Voice Live error: {msg}")

#         else:
#             # Known events we can safely ignore (suppress noisy logs)
#             _ignored = {
#                 "response.output_item.added",
#                 "response.output_item.done",
#                 "response.content_part.added",
#                 "response.content_part.done",
#                 "response.audio_transcript.done",
#                 "response.function_call_arguments.delta",
#                 "input_audio_buffer.committed",
#             }
#             if etype_str not in _ignored:
#                 logger.debug(f"Unhandled Voice Live event: {etype_str}")

#     # ─── Function Call Execution ──────────────────────────

#     async def _execute_function_call(self, fc_info: Dict[str, Any]):
#         """Execute function call with FunctionCallParams (same as AzureRealtimeBeta)."""
#         name = fc_info["name"]
#         call_id = fc_info["call_id"]
#         item_id = fc_info["item_id"]
#         arguments_str = fc_info.get("arguments", "{}")

#         try:
#             arguments = json.loads(arguments_str) if isinstance(arguments_str, str) else arguments_str
#         except json.JSONDecodeError:
#             arguments = {}

#         handler = self._function_handlers.get(name)
#         if not handler:
#             logger.warning(f"No handler registered for function: {name}")
#             await self._send_function_output(call_id, item_id, {"error": f"Unknown function: {name}"})
#             return

#         # Result callback sends result back to Voice Live
#         async def result_callback(result):
#             logger.info(f"Function {name} completed, sending result to Voice Live")
#             await self._send_function_output(call_id, item_id, result)

#         # FunctionCallParams — same interface as AzureRealtimeBetaLLMService
#         params = FunctionCallParams(
#             function_name=name,
#             tool_call_id=call_id,
#             arguments=arguments,
#             result_callback=result_callback,
#             llm=self,
#             context=self._context,
#         )

#         try:
#             await handler(params)
#         except Exception as e:
#             logger.exception(f"Error executing function {name}")
#             await self._send_function_output(call_id, item_id, {"error": str(e)})

#     async def _send_function_output(self, call_id: str, item_id: str, result: Any):
#         """Send function result back to Voice Live and trigger follow-up response."""
#         if not self._connection:
#             return

#         output_str = json.dumps(result) if not isinstance(result, str) else result
#         output_item = FunctionCallOutputItem(call_id=call_id, output=output_str)

#         try:
#             await self._connection.conversation.item.create(
#                 previous_item_id=item_id,
#                 item=output_item,
#             )
#             await self._connection.response.create()
#             logger.info(f"Function result sent and response triggered (call_id={call_id})")
#         except Exception as e:
#             await self._handle_send_error(e)

#     # ─── Context Handling ─────────────────────────────────

#     async def _handle_context(self, context):
#         """Handle context from OpenAILLMContextFrame or LLMContextFrame."""
#         if not self._context:
#             self._context = context

#             # Extract system instruction from context messages if not already set
#             messages = context.messages if hasattr(context, "messages") else []
#             for msg in messages:
#                 if msg.get("role") == "system":
#                     content = msg.get("content", "")
#                     if content and not self._system_instruction:
#                         self._system_instruction = str(content)
#                         if self._session_ready:
#                             await self._reconnect()
#                             return

#             await self._create_initial_response()
#         else:
#             self._context = context

#     async def _create_initial_response(self):
#         if self._disconnecting:
#             return
#         if not self._session_ready:
#             self._run_llm_when_session_ready = True
#             return

#         if self._inference_on_context_initialization:
#             try:
#                 await self._connection.response.create()
#                 logger.debug("Triggered initial response")
#             except Exception as e:
#                 logger.warning(f"Failed to trigger initial response: {e}")

#     # ─── Public API ───────────────────────────────────────

#     async def trigger_response(self):
#         """Manually trigger a response."""
#         if self._connection and self._session_ready:
#             await self._connection.response.create()

#     async def update_instructions(self, instructions: str):
#         """Update system instructions (requires reconnect)."""
#         self._system_instruction = instructions
#         if self._session_ready:
#             await self._reconnect()

#     # ─── Context Aggregator ───────────────────────────────

#     def create_context_aggregator(
#         self,
#         context: OpenAILLMContext,
#         *,
#         assistant_expects_stripped_words: bool = False,
#         **kwargs,
#     ):
#         """Create context aggregator pair.

#         Works with both old-style and new-style Pipecat aggregators.
#         """
#         # Try the universal aggregator first, but catch incompatibilities
#         # in transitional Pipecat versions
#         if HAS_UNIVERSAL_AGGREGATOR:
#             try:
#                 new_context = LLMContext.from_openai_context(context)
#                 return LLMContextAggregatorPair(new_context)
#             except (TypeError, AttributeError) as e:
#                 logger.warning(
#                     f"Universal aggregator failed ({e}), falling back to OpenAI-style"
#                 )

#         # Fallback — use OpenAI-style aggregators (works on all versions)
#         try:
#             from pipecat.services.openai.llm import (
#                 OpenAIUserContextAggregator,
#                 OpenAIAssistantContextAggregator,
#             )
#         except ImportError:
#             from pipecat.services.openai_llm_context import (
#                 OpenAIUserContextAggregator,
#                 OpenAIAssistantContextAggregator,
#             )

#         class _ContextPair:
#             def __init__(self, user_agg, assistant_agg):
#                 self._user = user_agg
#                 self._assistant = assistant_agg

#             def user(self):
#                 return self._user

#             def assistant(self):
#                 return self._assistant

#         return _ContextPair(
#             user_agg=OpenAIUserContextAggregator(context),
#             assistant_agg=OpenAIAssistantContextAggregator(context),
#         )



###################
###Changed the Pipecat  version to 105 support 
###################

"""Azure Voice Live API service implementation for Pipecat.

Drop-in replacement for AzureRealtimeBetaLLMService using Azure's
fully-managed Voice Live speech-to-speech API.

Interruption handling (minimal approach):
  - On SPEECH_STARTED, if bot is responding, cancel the server-side
    response and push an interruption frame through the pipeline.
  - On SPEECH_STOPPED, do NOT manually create a new response — the
    server-side VAD handles that automatically.

Supported parameters (via InputParams):
  - echo_cancellation / echo_cancellation_type
  - noise_reduction / noise_reduction_type
  - turn_detection_type (e.g. "azure_semantic_vad_multilingual")
  - vad (threshold, prefix_padding_ms, silence_duration_ms)
  - transcription_model ("azure-speech" or "whisper-1")
  - transcription_language (e.g. "en-IN,hi-IN")
  - input_language (e.g. "hi-IN" or "en-IN,hi-IN")
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Union

from loguru import logger
from pydantic import BaseModel, Field

from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InputTextRawFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMMessagesAppendFrame,
    LLMSetToolsFrame,
    LLMTextFrame,
    StartFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
)
from pipecat.processors.aggregators.openai_llm_context import (
    OpenAILLMContext,
    OpenAILLMContextFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import FunctionCallParams, LLMService

# Conditional imports — handle differences across Pipecat versions
try:
    from pipecat.frames.frames import AggregationType
    HAS_AGGREGATION_TYPE = True
except ImportError:
    HAS_AGGREGATION_TYPE = False

try:
    from pipecat.frames.frames import LLMContextFrame
    HAS_LLM_CONTEXT_FRAME = True
except ImportError:
    HAS_LLM_CONTEXT_FRAME = False

try:
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
    from pipecat.processors.aggregators.llm_response import (
        LLMAssistantAggregatorParams,
        LLMUserAggregatorParams,
    )
    HAS_UNIVERSAL_AGGREGATOR = True
except ImportError:
    HAS_UNIVERSAL_AGGREGATOR = False

try:
    from pipecat.utils.time import time_now_iso8601
except ImportError:
    from datetime import datetime, timezone
    def time_now_iso8601():
        return datetime.now(timezone.utc).isoformat()

# Azure Voice Live SDK imports
try:
    from azure.core.credentials import AzureKeyCredential
    from azure.core.credentials_async import AsyncTokenCredential
    from azure.ai.voicelive.aio import connect as voicelive_connect
    from azure.ai.voicelive.models import (
        AudioEchoCancellation,
        AudioNoiseReduction,
        AudioInputTranscriptionOptions,
        AzureStandardVoice,
        FunctionCallOutputItem,
        FunctionTool,
        InputAudioFormat,
        ItemType,
        Modality,
        OutputAudioFormat,
        RequestSession,
        ServerEventType,
        ServerVad,
        Tool,
        ToolChoiceLiteral,
    )
except ModuleNotFoundError as e:
    logger.error(f"Exception: {e}")
    logger.error(
        "In order to use Azure Voice Live, you need to "
        "`pip install azure-ai-voicelive[aiohttp] azure-identity`."
    )
    raise Exception(f"Missing module: {e}")

# Optional: Semantic VAD support (newer SDK versions)
try:
    from azure.ai.voicelive.models import SemanticVad
    HAS_SEMANTIC_VAD = True
except ImportError:
    HAS_SEMANTIC_VAD = False
    logger.debug("SemanticVad not available in this SDK version — will use dict fallback")


# ─────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────

MAX_CONSECUTIVE_FAILURES = 3
CONNECTION_ESTABLISHED_THRESHOLD = 10.0


# ─────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────

class AzureVoiceLiveVADParams(BaseModel):
    """Voice Activity Detection parameters."""
    threshold: float = Field(default=0.5)
    prefix_padding_ms: int = Field(default=300)
    silence_duration_ms: int = Field(default=500)


class InputParams(BaseModel):
    """Input parameters for Azure Voice Live.

    All fields are optional with sensible defaults. Parameters that don't
    exist in older SDK versions are safely ignored during session setup.
    """
    # Echo cancellation
    echo_cancellation: bool = Field(default=True)
    echo_cancellation_type: str = Field(
        default="",
        description="Echo cancellation type, e.g. 'server_echo_cancellation'. Empty = SDK default."
    )

    # Noise reduction
    noise_reduction: bool = Field(default=True)
    noise_reduction_type: str = Field(default="azure_deep_noise_suppression")

    # Turn detection
    turn_detection_type: str = Field(
        default="",
        description="Turn detection type. 'azure_semantic_vad_multilingual' for semantic VAD, "
                    "empty for standard ServerVad."
    )

    # VAD params (used for ServerVad, also passed as fallback for semantic VAD)
    vad: Optional[AzureVoiceLiveVADParams] = Field(default=None)

    # Transcription
    enable_input_transcription: bool = Field(default=True)
    transcription_model: str = Field(
        default="whisper-1",
        description="ASR model: 'azure-speech' or 'whisper-1'"
    )
    transcription_language: str = Field(
        default="",
        description="Transcription language(s), e.g. 'en-IN,hi-IN' or 'hi-IN'"
    )

    # Input language (session-level language setting)
    input_language: str = Field(
        default="",
        description="Input language for the session, e.g. 'hi-IN' or 'en-IN,hi-IN'"
    )

    # Catch-all for future/custom parameters
    extra: Optional[Dict[str, Any]] = Field(default_factory=dict)


@dataclass
class _VoiceLiveSettings:
    """Internal settings container (no dependency on pipecat.services.settings).

    Includes validate_complete() and to_dict() for compatibility with
    newer Pipecat versions that expect these methods on the settings object.
    """
    model: str = "gpt-4o"
    temperature: Optional[float] = None

    # Echo cancellation
    echo_cancellation: bool = True
    echo_cancellation_type: str = ""

    # Noise reduction
    noise_reduction: bool = True
    noise_reduction_type: str = "azure_deep_noise_suppression"

    # Turn detection
    turn_detection_type: str = ""

    # VAD
    vad: Optional[AzureVoiceLiveVADParams] = None

    # Transcription
    enable_input_transcription: bool = True
    transcription_model: str = "whisper-1"
    transcription_language: str = ""

    # Input language
    input_language: str = ""

    def validate_complete(self):
        """Validate settings are complete. Required by newer Pipecat LLMService."""
        pass

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict. May be required by some Pipecat versions."""
        from dataclasses import asdict
        return asdict(self)

    def __getattr__(self, name: str):
        """Gracefully handle attribute access for unknown fields.

        Prevents crashes if a newer Pipecat version calls methods or
        accesses attributes that don't exist on this settings object.
        """
        # Only catch genuinely missing attributes (not dunder/internal)
        if name.startswith("_"):
            raise AttributeError(name)
        logger.debug(f"_VoiceLiveSettings: unknown attribute accessed: {name}")
        return None


# ─────────────────────────────────────────────────────────────
# Main Service
# ─────────────────────────────────────────────────────────────

class AzureVoiceLiveLLMService(LLMService):
    """Pipecat LLMService for Azure Voice Live API.

    Drop-in replacement for AzureRealtimeBetaLLMService. Supports the same
    pipeline patterns, context aggregators, function calling, and metrics.

    Pipeline::

        transport.input() → context_aggregator.user() →
        AzureVoiceLiveLLMService → metrics → transcript →
        transport.output() → context_aggregator.assistant()
    """

    def __init__(
        self,
        *,
        endpoint: str,
        credential: Union["AzureKeyCredential", "AsyncTokenCredential"],
        model: str = "gpt-4o",
        voice: str = "en-US-Ava:DragonHDLatestNeural",
        system_instruction: Optional[str] = None,
        instructions: Optional[str] = None,
        tools: Optional[List[dict]] = None,
        params: Optional[InputParams] = None,
        inference_on_context_initialization: bool = True,
        start_audio_paused: bool = False,
        temperature: Optional[float] = None,
        **kwargs,
    ):
        """Initialize the Azure Voice Live LLM service.

        Args:
            endpoint: Azure Voice Live endpoint URL.
            credential: Azure API key credential or async token credential.
            model: Model to use (gpt-4o, gpt-realtime, gpt-4.1, gpt-5, etc.).
            voice: Voice ID — Azure voices like "en-US-Ava:DragonHDLatestNeural"
                or OpenAI voices like "alloy", "echo", "shimmer".
            system_instruction: System prompt. Alias: ``instructions``.
            instructions: Alias for system_instruction (compat with AzureRealtimeBeta).
            tools: Tools/functions (OpenAI-format dicts from tool_schema.txt).
            params: Audio/VAD/transcription parameters.
            inference_on_context_initialization: Auto-generate response on first context.
            start_audio_paused: Whether to start with audio input paused.
            temperature: Generation temperature (stored, not all models use it).
            **kwargs: Passed to LLMService.
        """
        params = params or InputParams()

        # LLMService in pipecat 0.0.102 accepts **kwargs
        super().__init__(**kwargs)

        self._settings = _VoiceLiveSettings(
            model=model,
            temperature=temperature,
            echo_cancellation=params.echo_cancellation,
            echo_cancellation_type=params.echo_cancellation_type,
            noise_reduction=params.noise_reduction,
            noise_reduction_type=params.noise_reduction_type,
            turn_detection_type=params.turn_detection_type,
            vad=params.vad,
            enable_input_transcription=params.enable_input_transcription,
            transcription_model=params.transcription_model,
            transcription_language=params.transcription_language,
            input_language=params.input_language,
        )

        self._endpoint = endpoint
        self._credential = credential
        self._voice = voice
        self._system_instruction = system_instruction or instructions or ""
        self._tools_from_init = tools
        self._inference_on_context_initialization = inference_on_context_initialization
        self._audio_input_paused = start_audio_paused
        self._context: Optional[OpenAILLMContext] = None

        # Connection state
        self._connection = None
        self._connection_context_manager = None
        self._connection_task: Optional[asyncio.Task] = None
        self._session_ready = False
        self._disconnecting = False
        self._run_llm_when_session_ready = False

        # Speech/response state
        self._user_is_speaking = False
        self._bot_is_responding = False
        self._bot_text_buffer = ""

        self._sample_rate = 24000

        # Reconnection tracking
        self._consecutive_failures = 0
        self._connection_start_time = None

        # Function calling
        self._function_handlers: Dict[str, Callable] = {}
        self._pending_function_calls: Dict[str, Dict[str, Any]] = {}

        # Bookkeeping for ending gracefully
        self._end_frame_pending_bot_turn_finished: Optional[EndFrame] = None

        # Log effective settings for debugging
        logger.info(
            f"AzureVoiceLive initialized: model={model}, "
            f"turn_detection={params.turn_detection_type or 'server_vad'}, "
            f"transcription_model={params.transcription_model}, "
            f"transcription_language={params.transcription_language or 'auto'}, "
            f"input_language={params.input_language or 'default'}, "
            f"echo_cancellation_type={params.echo_cancellation_type or 'default'}, "
            f"noise_reduction_type={params.noise_reduction_type}"
        )

    # ─── Function Registration ────────────────────────────

    def register_function(self, name: str, handler: Callable):
        """Register a function handler (FunctionCallParams style).

        Same API as AzureRealtimeBetaLLMService — existing handlers work unchanged.
        """
        self._function_handlers[name] = handler
        logger.debug(f"Registered function handler: {name}")

    def can_generate_metrics(self) -> bool:
        return True

    def set_audio_input_paused(self, paused: bool):
        self._audio_input_paused = paused

    # ─── Lifecycle ────────────────────────────────────────

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self._connect()

    async def stop(self, frame: EndFrame):
        await super().stop(frame)
        await self._disconnect()

    async def cancel(self, frame: CancelFrame):
        await super().cancel(frame)
        await self._disconnect()

    # ─── Frame Processing ─────────────────────────────────

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        # Defer EndFrame if bot is still responding
        if isinstance(frame, EndFrame):
            if self._bot_is_responding:
                logger.debug("Deferring EndFrame until bot turn is finished")
                self._end_frame_pending_bot_turn_finished = frame
                return

        await super().process_frame(frame, direction)

        if isinstance(frame, TranscriptionFrame):
            await self.push_frame(frame, direction)

        elif isinstance(frame, OpenAILLMContextFrame):
            await self._handle_context(frame.context)

        elif HAS_LLM_CONTEXT_FRAME and isinstance(frame, LLMContextFrame):
            await self._handle_context(frame.context)

        elif isinstance(frame, InputAudioRawFrame):
            # Log sample rate on first audio frame for debugging
            if not hasattr(self, "_logged_input_rate"):
                incoming_rate = getattr(frame, "sample_rate", "unknown")
                logger.info(f"First audio frame received: sample_rate={incoming_rate}, size={len(frame.audio)} bytes")
                self._logged_input_rate = True
            await self._send_user_audio(frame)
            await self.push_frame(frame, direction)

        elif isinstance(frame, InputTextRawFrame):
            await self.push_frame(frame, direction)

        elif isinstance(frame, InterruptionFrame):
            await self._handle_interruption()
            await self.push_frame(frame, direction)

        elif isinstance(frame, UserStartedSpeakingFrame):
            self._user_is_speaking = True
            await self.push_frame(frame, direction)

        elif isinstance(frame, UserStoppedSpeakingFrame):
            self._user_is_speaking = False
            await self.start_ttfb_metrics()
            await self.push_frame(frame, direction)

        elif isinstance(frame, (BotStartedSpeakingFrame, BotStoppedSpeakingFrame)):
            await self.push_frame(frame, direction)

        elif isinstance(frame, LLMMessagesAppendFrame):
            pass  # Voice Live manages its own context

        elif isinstance(frame, LLMSetToolsFrame):
            pass  # TODO: runtime tool updates

        else:
            await self.push_frame(frame, direction)

    # ─── Interruption ─────────────────────────────────────

    async def _handle_interruption(self):
        if self._bot_is_responding:
            await self._set_bot_is_responding(False)
            await self.push_frame(TTSStoppedFrame())

    async def _set_bot_is_responding(self, responding: bool):
        if self._bot_is_responding == responding:
            return
        self._bot_is_responding = responding

        if not self._bot_is_responding and self._end_frame_pending_bot_turn_finished:
            await self.queue_frame(self._end_frame_pending_bot_turn_finished)
            self._end_frame_pending_bot_turn_finished = None

    # ─── Connection ───────────────────────────────────────

    async def _connect(self):
        if self._connection:
            return

        logger.info(
            f"Connecting to Azure Voice Live: endpoint={self._endpoint} model={self._settings.model}"
        )
        try:
            self._connection_task = self.create_task(self._connection_task_handler())
        except Exception as e:
            await self.push_error(error_msg=f"Connection error: {e}", exception=e)

    async def _connection_task_handler(self):
        try:
            self._connection_context_manager = voicelive_connect(
                endpoint=self._endpoint,
                credential=self._credential,
                model=self._settings.model,
            )
            connection = await self._connection_context_manager.__aenter__()
            self._connection = connection

            logger.info("Connected to Azure Voice Live")
            self._connection_start_time = time.time()

            # Configure session
            await self._setup_session()

            # Process events from Voice Live
            async for event in connection:
                self._check_and_reset_failure_counter()
                try:
                    await self._handle_event(event)
                except Exception as e:
                    logger.exception(f"Error handling event: {e}")

        except Exception as e:
            if not self._disconnecting:
                should_reconnect = await self._handle_connection_error(e)
                if should_reconnect:
                    await self._reconnect()

    async def _setup_session(self):
        """Configure the Voice Live session with all audio/VAD/transcription settings.

        Handles backward compatibility: if a parameter or SDK class is not
        available, it falls back gracefully without crashing.
        """
        if not self._connection:
            return

        # Voice config
        voice_config = self._build_voice_config()
        logger.info(f"Voice Live voice config: {voice_config}")

        # ── Turn Detection ──
        turn_detection = self._build_turn_detection()

        session_kwargs: Dict[str, Any] = {
            "modalities": [Modality.TEXT, Modality.AUDIO],
            "voice": voice_config,
            "input_audio_format": InputAudioFormat.PCM16,
            "output_audio_format": OutputAudioFormat.PCM16,
            "turn_detection": turn_detection,
        }

        # System instruction
        if self._system_instruction:
            session_kwargs["instructions"] = self._system_instruction

        # ── Echo Cancellation ──
        if self._settings.echo_cancellation:
            echo_kwargs = {}
            if self._settings.echo_cancellation_type:
                echo_kwargs["type"] = self._settings.echo_cancellation_type
            try:
                session_kwargs["input_audio_echo_cancellation"] = AudioEchoCancellation(**echo_kwargs)
            except TypeError:
                # Older SDK doesn't accept 'type' param — use default
                logger.warning(
                    f"AudioEchoCancellation doesn't accept type='{self._settings.echo_cancellation_type}', "
                    f"using default"
                )
                session_kwargs["input_audio_echo_cancellation"] = AudioEchoCancellation()

        # ── Noise Reduction ──
        if self._settings.noise_reduction:
            session_kwargs["input_audio_noise_reduction"] = AudioNoiseReduction(
                type=self._settings.noise_reduction_type
            )

        # ── Transcription ──
        if self._settings.enable_input_transcription:
            transcription_kwargs: Dict[str, Any] = {
                "model": self._settings.transcription_model,
            }
            if self._settings.transcription_language:
                transcription_kwargs["language"] = self._settings.transcription_language

            try:
                session_kwargs["input_audio_transcription"] = AudioInputTranscriptionOptions(
                    **transcription_kwargs
                )
            except TypeError as e:
                # If 'language' param isn't supported, try without it
                logger.warning(f"AudioInputTranscriptionOptions error: {e}, retrying without language")
                session_kwargs["input_audio_transcription"] = AudioInputTranscriptionOptions(
                    model=self._settings.transcription_model,
                )

        # ── Input Language (session-level) ──
        if self._settings.input_language:
            # Try setting input_language on the session — may not be supported
            # in all SDK versions. We add it and let RequestSession handle it.
            session_kwargs["input_language"] = self._settings.input_language

        # ── Tools ──
        if self._tools_from_init:
            tools = self._convert_tools(self._tools_from_init)
            if tools:
                session_kwargs["tools"] = tools
                session_kwargs["tool_choice"] = ToolChoiceLiteral.AUTO

        # ── Create Session ──
        await self._try_create_session(session_kwargs)

    def _build_turn_detection(self):
        """Build turn detection config based on settings.

        Supports:
        - Standard ServerVad (default)
        - Semantic VAD via SDK class (if available)
        - Semantic VAD via dict fallback (if SDK class not available)
        """
        vad_params = self._settings.vad or AzureVoiceLiveVADParams()
        turn_type = self._settings.turn_detection_type

        if turn_type and turn_type != "server_vad":
            # User wants semantic VAD or other custom type
            logger.info(f"Configuring turn detection: type={turn_type}")

            if HAS_SEMANTIC_VAD and turn_type == "azure_semantic_vad_multilingual":
                try:
                    turn_detection = SemanticVad(type=turn_type)
                    logger.info("Using SemanticVad SDK class")
                    return turn_detection
                except Exception as e:
                    logger.warning(f"SemanticVad class failed: {e}, trying dict fallback")

            # Dict fallback — works if RequestSession accepts arbitrary dicts
            # for turn_detection (some SDK versions do)
            try:
                turn_detection = {
                    "type": turn_type,
                    "threshold": vad_params.threshold,
                    "prefix_padding_ms": vad_params.prefix_padding_ms,
                    "silence_duration_ms": vad_params.silence_duration_ms,
                }
                logger.info(f"Using dict-based turn detection: {turn_detection}")
                return turn_detection
            except Exception as e:
                logger.warning(f"Dict turn detection failed: {e}, falling back to ServerVad")

        # Default: standard ServerVad
        turn_detection = ServerVad(
            threshold=vad_params.threshold,
            prefix_padding_ms=vad_params.prefix_padding_ms,
            silence_duration_ms=vad_params.silence_duration_ms,
        )
        logger.info(
            f"Using ServerVad: threshold={vad_params.threshold}, "
            f"prefix_padding_ms={vad_params.prefix_padding_ms}, "
            f"silence_duration_ms={vad_params.silence_duration_ms}"
        )
        return turn_detection

    async def _try_create_session(self, session_kwargs: Dict[str, Any]):
        """Try to create session with progressive fallbacks.

        Order:
        1. Full config with all params
        2. Without input_language (may not be supported)
        3. Without voice (let server use default)
        4. Minimal config
        """
        fallback_steps = [
            ("full config", None),
            ("without input_language", "input_language"),
            ("without voice", "voice"),
        ]

        for step_name, key_to_remove in fallback_steps:
            try:
                if key_to_remove and key_to_remove in session_kwargs:
                    removed_value = session_kwargs.pop(key_to_remove)
                    logger.info(f"Retrying session setup {step_name} (removed {key_to_remove}={removed_value})")

                session_config = RequestSession(**session_kwargs)
                await self._connection.session.update(session=session_config)
                logger.info(f"Voice Live session configured ({step_name})")
                return
            except Exception as e:
                logger.warning(f"Session setup failed ({step_name}): {e}")
                if key_to_remove is None:
                    # First attempt failed, continue to fallbacks
                    continue

        # Final fallback: minimal config
        try:
            logger.info("Trying minimal session config...")
            minimal_kwargs = {
                "modalities": [Modality.TEXT, Modality.AUDIO],
                "input_audio_format": InputAudioFormat.PCM16,
                "output_audio_format": OutputAudioFormat.PCM16,
            }
            if self._system_instruction:
                minimal_kwargs["instructions"] = self._system_instruction
            session_config = RequestSession(**minimal_kwargs)
            await self._connection.session.update(session=session_config)
            logger.warning("Voice Live session configured with MINIMAL settings (most features disabled)")
        except Exception as e_final:
            logger.error(f"Session setup failed even with minimal config: {e_final}")
            await self.push_error(error_msg=f"Session setup failed: {e_final}", exception=e_final)

    def _convert_tools(self, tools_list: List[dict]) -> List[FunctionTool]:
        """Convert OpenAI-format tool dicts to Azure FunctionTool objects."""
        result = []
        for t in tools_list:
            # Handle both {"type": "function", "function": {...}} and flat format
            if "function" in t:
                func = t["function"]
            else:
                func = t
            result.append(
                FunctionTool(
                    name=func.get("name", ""),
                    description=func.get("description", ""),
                    parameters=func.get("parameters", {}),
                )
            )
        return result

    def _build_voice_config(self) -> Union[AzureStandardVoice, str]:
        voice = self._voice
        if "-" in voice and any(
            voice.startswith(p)
            for p in [
                "en-", "fr-", "de-", "es-", "it-", "ja-", "ko-",
                "zh-", "hi-", "pt-", "ar-", "ru-", "nl-", "pl-",
                "tr-", "th-", "vi-", "sv-", "da-", "fi-", "nb-",
            ]
        ):
            return AzureStandardVoice(name=voice)
        return voice

    async def _disconnect(self):
        logger.info("Disconnecting from Azure Voice Live")
        try:
            self._disconnecting = True
            await self.stop_all_metrics()

            if self._connection_task:
                await self.cancel_task(self._connection_task, timeout=1.0)
                self._connection_task = None

            if self._connection_context_manager:
                try:
                    await self._connection_context_manager.__aexit__(None, None, None)
                except Exception:
                    pass
                self._connection = None
                self._connection_context_manager = None

            self._session_ready = False
            self._disconnecting = False
        except Exception as e:
            await self.push_error(error_msg=f"Error disconnecting: {e}", exception=e)

    async def _reconnect(self):
        await self._disconnect()
        await self._connect()

    def _check_and_reset_failure_counter(self):
        if (
            self._connection_start_time
            and self._consecutive_failures > 0
            and time.time() - self._connection_start_time >= CONNECTION_ESTABLISHED_THRESHOLD
        ):
            logger.info(
                f"Connection stable for {CONNECTION_ESTABLISHED_THRESHOLD}s, "
                f"resetting failure counter from {self._consecutive_failures} to 0"
            )
            self._consecutive_failures = 0

    async def _handle_connection_error(self, error: Exception) -> bool:
        self._consecutive_failures += 1
        logger.warning(
            f"Connection error ({self._consecutive_failures}/{MAX_CONSECUTIVE_FAILURES}): {error}"
        )
        if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            await self.push_error(
                error_msg=f"Max failures ({MAX_CONSECUTIVE_FAILURES}) reached",
                exception=error,
            )
            return False
        logger.info(f"Attempting reconnection ({self._consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})")
        return True

    # ─── Sending Audio ────────────────────────────────────

    async def _send_user_audio(self, frame: InputAudioRawFrame):
        if self._audio_input_paused or self._disconnecting or not self._connection:
            return
        try:
            audio = frame.audio
            incoming_rate = getattr(frame, "sample_rate", 0) or 0

            # Resample if the incoming audio is not 24kHz
            if incoming_rate > 0 and incoming_rate != self._sample_rate:
                audio = self._resample_audio(audio, incoming_rate, self._sample_rate)

            audio_b64 = base64.b64encode(audio).decode("utf-8")
            await self._connection.input_audio_buffer.append(audio=audio_b64)
        except Exception as e:
            await self._handle_send_error(e)

    @staticmethod
    def _resample_audio(audio_bytes: bytes, from_rate: int, to_rate: int) -> bytes:
        """Resample PCM16 mono audio from one sample rate to another.

        Uses linear interpolation for upsampling (e.g. 8kHz → 24kHz).
        """
        import struct

        if from_rate == to_rate:
            return audio_bytes

        # Decode PCM16 samples
        num_samples = len(audio_bytes) // 2
        samples = struct.unpack(f"<{num_samples}h", audio_bytes)

        # Calculate ratio and output length
        ratio = to_rate / from_rate
        out_len = int(num_samples * ratio)

        # Linear interpolation
        resampled = []
        for i in range(out_len):
            src_pos = i / ratio
            idx = int(src_pos)
            frac = src_pos - idx

            if idx + 1 < num_samples:
                val = samples[idx] * (1.0 - frac) + samples[idx + 1] * frac
            else:
                val = samples[-1] if samples else 0

            # Clamp to int16 range
            val = max(-32768, min(32767, int(val)))
            resampled.append(val)

        return struct.pack(f"<{len(resampled)}h", *resampled)

    async def _handle_send_error(self, error: Exception):
        if self._disconnecting or not self._connection:
            return
        await self.push_error(error_msg=f"Send error: {error}")

    # ─── Event Handling ───────────────────────────────────

    async def _handle_event(self, event):
        etype = event.type
        # Convert to string for comparison with raw event types
        etype_str = etype.value if hasattr(etype, "value") else str(etype)

        # ── Session Created (initial handshake) ──
        if etype_str == "session.created" or (
            hasattr(ServerEventType, "SESSION_CREATED")
            and etype == ServerEventType.SESSION_CREATED
        ):
            logger.info("Voice Live session created")
            return

        # ── Session Updated (config applied) ──
        if etype == ServerEventType.SESSION_UPDATED:
            self._session_ready = True
            logger.info(f"Voice Live session ready: {event.session.id}")

            if self._run_llm_when_session_ready:
                self._run_llm_when_session_ready = False
                await self._create_initial_response()

        # ──────────────────────────────────────────────────
        # User Speech (server-side VAD)
        #
        # On barge-in, cancel the server-side response before
        # pushing the interruption frame. This tells Azure to
        # stop generating audio/text for the old response.
        #
        # We do NOT manually call response.create() anywhere —
        # the server-side VAD automatically creates a new response
        # when the user stops speaking.
        # ──────────────────────────────────────────────────
        elif etype == ServerEventType.INPUT_AUDIO_BUFFER_SPEECH_STARTED:
            logger.info("VAD: user started speaking")
            self._user_is_speaking = True
            if self._bot_is_responding:
                logger.info("VAD: barge-in detected — cancelling server response")
                self._bot_is_responding = False
                if self._connection:
                    try:
                        await self._connection.response.cancel()
                    except Exception as e:
                        logger.debug(f"response.cancel() failed: {e}")
                await self.push_frame(TTSStoppedFrame())
            # Always trigger pipeline interruption non-blocking.
            asyncio.create_task(self.push_interruption_task_frame_and_wait())

        elif etype == ServerEventType.INPUT_AUDIO_BUFFER_SPEECH_STOPPED:
            logger.info("VAD: user stopped speaking")
            self._user_is_speaking = False
            await self.start_ttfb_metrics()
            # NOTE: Do NOT call response.create() here.
            # The server-side VAD automatically triggers a new response.

        # ── Input Transcription ──
        elif etype == ServerEventType.CONVERSATION_ITEM_INPUT_AUDIO_TRANSCRIPTION_COMPLETED:
            if hasattr(event, "transcript") and event.transcript:
                logger.debug(f"[Transcription:user] [{event.transcript}]")
                transcription_frame = TranscriptionFrame(
                    text=event.transcript,
                    user_id="",
                    timestamp=time_now_iso8601(),
                )
                # Push UPSTREAM for context aggregator
                await self.push_frame(transcription_frame, FrameDirection.UPSTREAM)
                # Push DOWNSTREAM for TranscriptProcessor and RTVI
                await self.push_frame(transcription_frame, FrameDirection.DOWNSTREAM)

        # ── Response Created ──
        elif etype == ServerEventType.RESPONSE_CREATED:
            logger.debug("Response created")

        # ── Audio Delta (streaming audio output) ──
        elif etype == ServerEventType.RESPONSE_AUDIO_DELTA:
            await self.stop_ttfb_metrics()
            if not self._user_is_speaking:   # guard: ignore deltas during barge-in
                if not self._bot_is_responding:
                    await self._set_bot_is_responding(True)
                    await self.push_frame(TTSStartedFrame())
                    await self.push_frame(LLMFullResponseStartFrame())

                if hasattr(event, "delta") and event.delta:
                    audio_bytes = (
                        event.delta
                        if isinstance(event.delta, bytes)
                        else base64.b64decode(event.delta)
                    )
                    await self.push_frame(
                        TTSAudioRawFrame(
                            audio=audio_bytes,
                            sample_rate=self._sample_rate,
                            num_channels=1,
                        )
                    )

        # ── Audio Done ──
        elif etype == ServerEventType.RESPONSE_AUDIO_DONE:
            pass  # Wait for RESPONSE_DONE

        # ── Text Delta ──
        elif etype == ServerEventType.RESPONSE_TEXT_DELTA:
            if hasattr(event, "delta") and event.delta:
                if not self._bot_is_responding:
                    await self._set_bot_is_responding(True)
                    await self.push_frame(LLMFullResponseStartFrame())
                self._bot_text_buffer += event.delta
                await self.push_frame(LLMTextFrame(text=event.delta))

        # ── Output Audio Transcription ──
        elif etype == ServerEventType.RESPONSE_AUDIO_TRANSCRIPT_DELTA:
            if hasattr(event, "delta") and event.delta:
                text = event.delta

                if not self._bot_is_responding:
                    await self._set_bot_is_responding(True)
                    await self.push_frame(TTSStartedFrame())
                    await self.push_frame(LLMFullResponseStartFrame())

                # LLMTextFrame for RTVI
                llm_frame = LLMTextFrame(text=text)
                if hasattr(llm_frame, "append_to_context"):
                    llm_frame.append_to_context = False
                await self.push_frame(llm_frame)

                # TTSTextFrame for context aggregator
                if HAS_AGGREGATION_TYPE:
                    tts_frame = TTSTextFrame(text, aggregated_by=AggregationType.SENTENCE)
                else:
                    tts_frame = TTSTextFrame(text)
                if hasattr(tts_frame, "includes_inter_frame_spaces"):
                    tts_frame.includes_inter_frame_spaces = True
                await self.push_frame(tts_frame)

        # ── Response Done (turn complete) ──
        elif etype == ServerEventType.RESPONSE_DONE:
            self._bot_text_buffer = ""

            if self._bot_is_responding:
                await self._set_bot_is_responding(False)
                await self.push_frame(TTSStoppedFrame())
                await self.push_frame(LLMFullResponseEndFrame())

            # Execute pending function calls whose arguments are ready
            for call_id, fc_info in list(self._pending_function_calls.items()):
                if "arguments" in fc_info:
                    await self._execute_function_call(fc_info)
                    del self._pending_function_calls[call_id]

        # ── Function Call Detection ──
        elif etype == ServerEventType.CONVERSATION_ITEM_CREATED:
            if hasattr(event, "item") and event.item.type == ItemType.FUNCTION_CALL:
                item = event.item
                self._pending_function_calls[item.call_id] = {
                    "name": item.name,
                    "call_id": item.call_id,
                    "item_id": item.id,
                }
                logger.info(f"Function call initiated: {item.name} (call_id={item.call_id})")

        elif etype == ServerEventType.RESPONSE_FUNCTION_CALL_ARGUMENTS_DONE:
            call_id = event.call_id
            if call_id in self._pending_function_calls:
                self._pending_function_calls[call_id]["arguments"] = event.arguments
                logger.info(f"Function arguments received for {call_id}")

        # ── Errors ──
        elif etype == ServerEventType.ERROR:
            msg = event.error.message if hasattr(event, "error") else str(event)
            if "no active response" not in msg.lower():
                logger.error(f"Voice Live error: {msg}")

        else:
            # Known events we can safely ignore (suppress noisy logs)
            _ignored = {
                "response.output_item.added",
                "response.output_item.done",
                "response.content_part.added",
                "response.content_part.done",
                "response.audio_transcript.done",
                "response.function_call_arguments.delta",
                "input_audio_buffer.committed",
            }
            if etype_str not in _ignored:
                logger.debug(f"Unhandled Voice Live event: {etype_str}")

    # ─── Function Call Execution ──────────────────────────

    async def _execute_function_call(self, fc_info: Dict[str, Any]):
        """Execute function call with FunctionCallParams (same as AzureRealtimeBeta)."""
        name = fc_info["name"]
        call_id = fc_info["call_id"]
        item_id = fc_info["item_id"]
        arguments_str = fc_info.get("arguments", "{}")

        try:
            arguments = json.loads(arguments_str) if isinstance(arguments_str, str) else arguments_str
        except json.JSONDecodeError:
            arguments = {}

        handler = self._function_handlers.get(name)
        if not handler:
            logger.warning(f"No handler registered for function: {name}")
            await self._send_function_output(call_id, item_id, {"error": f"Unknown function: {name}"})
            return

        # Result callback sends result back to Voice Live
        async def result_callback(result):
            logger.info(f"Function {name} completed, sending result to Voice Live")
            await self._send_function_output(call_id, item_id, result)

        # FunctionCallParams — same interface as AzureRealtimeBetaLLMService
        params = FunctionCallParams(
            function_name=name,
            tool_call_id=call_id,
            arguments=arguments,
            result_callback=result_callback,
            llm=self,
            context=self._context,
        )

        try:
            await handler(params)
        except Exception as e:
            logger.exception(f"Error executing function {name}")
            await self._send_function_output(call_id, item_id, {"error": str(e)})

    async def _send_function_output(self, call_id: str, item_id: str, result: Any):
        """Send function result back to Voice Live and trigger follow-up response."""
        if not self._connection:
            return

        output_str = json.dumps(result) if not isinstance(result, str) else result
        output_item = FunctionCallOutputItem(call_id=call_id, output=output_str)

        try:
            await self._connection.conversation.item.create(
                previous_item_id=item_id,
                item=output_item,
            )
            await self._connection.response.create()
            logger.info(f"Function result sent and response triggered (call_id={call_id})")
        except Exception as e:
            await self._handle_send_error(e)

    # ─── Context Handling ─────────────────────────────────

    async def _handle_context(self, context):
        """Handle context from OpenAILLMContextFrame or LLMContextFrame."""
        if not self._context:
            self._context = context

            # Extract system instruction from context messages if not already set
            messages = context.messages if hasattr(context, "messages") else []
            for msg in messages:
                if msg.get("role") == "system":
                    content = msg.get("content", "")
                    if content and not self._system_instruction:
                        self._system_instruction = str(content)
                        if self._session_ready:
                            await self._reconnect()
                            return

            await self._create_initial_response()
        else:
            self._context = context

    async def _create_initial_response(self):
        if self._disconnecting:
            return
        if not self._session_ready:
            self._run_llm_when_session_ready = True
            return

        if self._inference_on_context_initialization:
            try:
                await self._connection.response.create()
                logger.debug("Triggered initial response")
            except Exception as e:
                logger.warning(f"Failed to trigger initial response: {e}")

    # ─── Public API ───────────────────────────────────────

    async def trigger_response(self):
        """Manually trigger a response."""
        if self._connection and self._session_ready:
            await self._connection.response.create()

    async def update_instructions(self, instructions: str):
        """Update system instructions (requires reconnect)."""
        self._system_instruction = instructions
        if self._session_ready:
            await self._reconnect()

    # ─── Context Aggregator ───────────────────────────────

    def create_context_aggregator(
        self,
        context: OpenAILLMContext,
        *,
        assistant_expects_stripped_words: bool = False,
        **kwargs,
    ):
        """Create context aggregator pair.

        Works with both old-style and new-style Pipecat aggregators.
        """
        if HAS_UNIVERSAL_AGGREGATOR:
            try:
                new_context = LLMContext.from_openai_context(context)
                return LLMContextAggregatorPair(new_context)
            except (TypeError, AttributeError) as e:
                logger.warning(
                    f"Universal aggregator failed ({e}), falling back to OpenAI-style"
                )

        # Fallback — use OpenAI-style aggregators (works on all versions)
        try:
            from pipecat.services.openai.llm import (
                OpenAIUserContextAggregator,
                OpenAIAssistantContextAggregator,
            )
        except ImportError:
            from pipecat.services.openai_llm_context import (
                OpenAIUserContextAggregator,
                OpenAIAssistantContextAggregator,
            )

        class _ContextPair:
            def __init__(self, user_agg, assistant_agg):
                self._user = user_agg
                self._assistant = assistant_agg

            def user(self):
                return self._user

            def assistant(self):
                return self._assistant

        return _ContextPair(
            user_agg=OpenAIUserContextAggregator(context),
            assistant_agg=OpenAIAssistantContextAggregator(context),
        )