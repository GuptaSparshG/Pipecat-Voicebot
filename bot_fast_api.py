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
from pipecat.frames.frames import LLMRunFrame, LLMMessagesAppendFrame, OutputAudioRawFrame, UserSpeakingFrame, TTSStartedFrame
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
    load_config_from_redis,
    build_pipecat_tools_from_redis,
    build_redis_tool_handler,
    sanitize_tool_name,
    pre_fetch_caller_data,
)
from routing_enums import INTENT_SKILL_MAP, resolve_disposition
from pipeline_factory import build_pipeline_from_config
# from worker_helper import build_retrieve_booking_handler

# ──────────────────────────────────────────────────────────────
# [CHANGE] Import WebSocket broadcaster + pipeline observer
# ──────────────────────────────────────────────────────────────
from transcription_broadcaster import broadcaster, TranscriptionBroadcastObserver
from pipecat.observers.base_observer import BaseObserver, FramePushed


# ──────────────────────────────────────────────────────────────
# [CHANGE] Import Kafka producer for real-time transcription
# ──────────────────────────────────────────────────────────────
from transcription_kafka_producer import kafka_producer
from audio_stream_processor import AudioStreamProcessor

load_dotenv(override=True)
logger.remove(0)
logger.add(sys.stderr, level="INFO", filter=lambda record: record["name"] != "pipecat.serializers.genesys")
logger.add("debug.log", level="DEBUG", rotation="10 MB", retention="1 week")

for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
    if not os.getenv(var):
        raise EnvironmentError(f"Environment variable {var} not set!")

# S3 audio buffer size — 5MB matches S3 minimum multipart chunk size
AUDIO_BUFFER_SIZE = 5 * 1024 * 1024
# S3 key prefix for audio recordings (picked from .env)
S3_KEY_PREFIX = os.getenv("S3_KEY_PREFIX", "conversations")
IDLE_TIMEOUT_SECS = int(os.getenv("IDLE_TIMEOUT_SECS", "60"))
# logger.info(f"IDLE_TIMEOUT_SECS loaded: {IDLE_TIMEOUT_SECS}")


############# MAKE Transfer while sending Intent ################

def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer, call_data: dict):
    async def transfer_to_agent(params: FunctionCallParams):
        reason = params.arguments.get("reason", "Customer requested a human agent")
        intent = params.arguments.get("intent", "Default")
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
            intent = "Default"

        category, sub_category, reasons = resolve_disposition(intent, category, sub_category, reasons)

        routing = INTENT_SKILL_MAP[intent]
        queue = routing["Queue"].value
        skill = routing["Skill"].value
        queue_name = routing["QueueName"]

        logger.info(f"[transfer_to_agent] reason='{reason}', intent='{intent}', Queue='{queue}', Skill='{skill}'")
        print(f"[transfer_to_agent] >>> TRANSFER TRIGGERED | reason='{reason}' | intent='{intent}' | Queue='{queue}' | Skill='{skill}'", flush=True)

        # Let the bot speak the farewell message first, then disconnect
        await params.result_callback({"status": "transfer_initiated", "reason": reason})
        await asyncio.sleep(4)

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
            logger.info(f"[transfer_to_agent] Disconnect sent with intent='{intent}'")
        except Exception as e:
            logger.error(f"[transfer_to_agent] Failed: {e}")
        finally:
            output_vars["intents"] = [intent]
            output_vars["human_transfer"] = True
            serializer.set_output_variables(output_vars)
            call_data["intents"] = [intent]
            call_data["human_transfer"] = True
            call_data["transfer_triggered_at"] = datetime.utcnow()
            call_data["PNR"] = pnr
            call_data["FirstName"] = first_name
            call_data["LastName"] = last_name
            call_data["Language"] = language
            call_data["Category"] = category
            call_data["Sub_Category"] = sub_category
            # call_data["Category"] = queue
            # call_data["Sub_Category"] = skill
            call_data["Reasons"] = reasons
            call_data["LOB_Queue__c"] = queue_name

    return transfer_to_agent


def make_disconnect_call_handler(websocket_client, serializer: GenesysAudioHookSerializer, call_data: dict):
    async def disconnect_call(params: FunctionCallParams):
        reason = params.arguments.get("reason", "Query resolved")
        raw_intents = params.arguments.get("intents", [])
        if isinstance(raw_intents, str):
            raw_intents = [raw_intents]
        intents = [i for i in raw_intents if i in INTENT_SKILL_MAP] or ["Default"]
        pnr = params.arguments.get("pnr", "") or ""
        first_name = params.arguments.get("FirstName", "") or ""
        last_name = params.arguments.get("LastName", "") or ""
        language = params.arguments.get("language", "") or ""
        category = params.arguments.get("Category", "") or ""
        sub_category = params.arguments.get("Sub_Category", "") or ""
        reasons = params.arguments.get("Reasons", "") or ""

        primary_intent = intents[0] if intents else "Default"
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

        # Let the bot finish speaking before disconnecting
        await params.result_callback({"status": "disconnecting", "reason": reason})
        await asyncio.sleep(4)

        disconnect_msg = serializer.create_disconnect_message(
            reason="completed",
            action="disconnect",
            output_variables={},
            info=reason,
        )
        try:
            await websocket_client.send_text(json.dumps(disconnect_msg))
            logger.info("[disconnect_call] Disconnect sent")
        except Exception as e:
            logger.error(f"[disconnect_call] Failed: {e}")

    return disconnect_call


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
                logger.warning("[play_audio] Task not ready — falling back to sleep")
                await asyncio.sleep(duration)
                await params.result_callback({"status": "fallback_sleep", "duration": duration})
                return

            if not os.path.isfile(audio_file_path):
                logger.warning(f"[play_audio] File not found: {audio_file_path} — falling back to sleep")
                await asyncio.sleep(duration)
                await params.result_callback({"status": "file_not_found", "duration": duration})
                return

            try:
                with wave.open(audio_file_path, "rb") as wf:
                    src_rate = wf.getframerate()
                    src_channels = wf.getnchannels()
                    src_width = wf.getsampwidth()           # bytes per sample
                    frames_to_read = src_rate * duration
                    raw_pcm = wf.readframes(frames_to_read)

                # Downmix to mono if stereo
                if src_channels == 2:
                    raw_pcm = audioop.tomono(raw_pcm, src_width, 0.5, 0.5)

                # Resample to pipeline output rate if needed
                if src_rate != output_sample_rate:
                    raw_pcm, _ = audioop.ratecv(raw_pcm, src_width, 1, src_rate, output_sample_rate, None)

                # Convert to 16-bit if needed
                if src_width != 2:
                    raw_pcm = audioop.lin2lin(raw_pcm, src_width, 2)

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
                await asyncio.sleep(duration)
                await params.result_callback({"status": "error", "message": str(e)})

    return play_audio

async def _stream_hold_music_looping(
    task_ref: list,
    audio_path: str,
    sample_rate: int = 8000,
    stop_event: asyncio.Event = None,
):
    """Stream hold music WAV in a loop until stop_event is set or task is cancelled."""
    if not os.path.isfile(audio_path):
        logger.warning(f"[hold_music] File not found: {audio_path} — skipping hold music")
        return
    try:
        with wave.open(audio_path, "rb") as wf:
            src_rate = wf.getframerate()
            src_channels = wf.getnchannels()
            src_width = wf.getsampwidth()
            raw_pcm = wf.readframes(wf.getnframes())
        if src_channels == 2:
            raw_pcm = audioop.tomono(raw_pcm, src_width, 0.5, 0.5)
        if src_rate != sample_rate:
            raw_pcm, _ = audioop.ratecv(raw_pcm, src_width, 1, src_rate, sample_rate, None)
        if src_width != 2:
            raw_pcm = audioop.lin2lin(raw_pcm, src_width, 2)
        chunk_bytes = sample_rate * 2 * 20 // 1000  # 20ms at 16-bit mono
        while True:
            if stop_event and stop_event.is_set():
                logger.info("[hold_music] Stop event set — hold music ending")
                return
            pipeline_task = task_ref[0]
            if pipeline_task is None:
                await asyncio.sleep(0.020)
                continue
            for i in range(0, len(raw_pcm), chunk_bytes):
                if stop_event and stop_event.is_set():
                    logger.info("[hold_music] Stop event set mid-chunk — hold music ending")
                    return
                chunk = raw_pcm[i:i + chunk_bytes]
                if chunk:
                    frame = OutputAudioRawFrame(audio=chunk, sample_rate=sample_rate, num_channels=1)
                    await pipeline_task.queue_frame(frame)
                await asyncio.sleep(0.020)
    except asyncio.CancelledError:
        logger.info("[hold_music] Hold music cancelled")
        raise
    except Exception:
        logger.exception("[hold_music] Error streaming hold music")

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

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
            observers=[stt_observer],
            allow_interruptions=True,
        ),
    )
################ Added this for web Call Transcription ################
    @task.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        await rtvi.set_bot_ready()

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
        for msg in frame.messages:
            if msg.role == "user":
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
        rtvi_greeting = "Welcome to IndiGo. इंडिगो में आपका स्वागत है।"
        first_turn_instruction = (
            f"[call started — your ONLY allowed opening is EXACTLY: {rtvi_greeting} — "
            f"output those words verbatim, zero additions, zero omissions, zero paraphrasing — "
            f"wait for the customer to speak]"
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


async def run_bot(websocket_client, phone_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = ""):
    """For Genesys AudioHook

    Args:
        websocket_client: The WebSocket connection from Genesys
        phone_number: Optional phone number from URL path parameter or query string for tracking
        track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
    """
    logger.info("")
    # Step 1 — pre-fetch caller data before any pipeline setup
    _prefetch_start = time.monotonic()
    logger.info(f"[run_bot] pre_fetch_caller_data START — phone={phone_number}")
    prefetch_task = await pre_fetch_caller_data(phone_number)
    logger.info(f"[run_bot] pre_fetch_caller_data END — elapsed={time.monotonic() - _prefetch_start:.3f}s")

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
            bilingual = f'English: "{val["en"]}" / Hindi: "{val["hi"]}"'
            prompt = prompt.replace(placeholder, bilingual)
        return prompt

    _vip_prompt               = _read_prompt("vip_prompt.md")
    # _erm_prompt               = _read_prompt("erm_prompt.md")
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
            sample_rate=8000
        )
    )

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=genesys_serializer,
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

    initial_message = "Begin the call. Speak ONLY the exact greeting provided in the call-start instruction — do NOT generate or improvise any other greeting."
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
    )

    # Deferred task reference — allows play_audio handler to queue frames after task is created
    task_ref = [None]

    # Register async tool handlers
    if hasattr(llm, "register_function"):
        if isinstance(redis_tools, dict):
            for tool_name, tool_config in redis_tools.items():
                s_name = sanitize_tool_name(tool_name)
                handler = build_redis_tool_handler(tool_name, tool_config)
                llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
        else:
            logger.warning("[run_bot] Tools loaded from default file — no HTTP handlers registered")

        # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))
        # Shared dict written by tool handlers, read in on_client_disconnected
        call_data: dict = {}
        # Register human transfer handler (file-based — sends Genesys disconnect event)
        transfer_handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer, call_data)
        llm.register_function("transfer_to_agent", wrap_tool(transfer_handler, "transfer_to_agent", turn_tracker))
        # Register disconnect handler (file-based — ends call cleanly via Genesys)
        disconnect_handler = make_disconnect_call_handler(websocket_client, genesys_serializer, call_data)
        llm.register_function("disconnect_call", wrap_tool(disconnect_handler, "disconnect_call", turn_tracker))
        # Register play_audio handler (streams hold music WAV to caller)
        _hold_music_path = os.path.join(_base, "Indigo FINAL Master - 201224.wav")
        play_audio_handler = make_play_audio_handler(task_ref, _hold_music_path)
        llm.register_function("play_audio", wrap_tool(play_audio_handler, "play_audio", turn_tracker))

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
    # ──────────────────────────────────────────────────────────────
    stt_observer = TranscriptionBroadcastObserver(broadcast_id)
########### Added for the nudge detection for Silence monitoring ###########
    _nudge_count = 0
    _last_user_speech = time.monotonic()
    _greeting_spoken = False 
    _bot_busy = False ###### Adding this for the Queue responses on tool call #######
    NUDGE_INTERVAL = 10
    MAX_NUDGES = 6
    HARD_TIMEOUT = 180
##############################################################################

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
            observers=[stt_observer],
            allow_interruptions=True,
        ),
        # idle_timeout_secs=IDLE_TIMEOUT_SECS,
        idle_timeout_secs=NUDGE_INTERVAL,### For Nudge Detection Change
        cancel_on_idle_timeout=False, ####True ### For Nudge Detection Change
        idle_timeout_frames=(),### For Nudge Detection Change
    )
    task_ref[0] = task  # Resolve deferred reference for play_audio handler
    _hold_music_task_ref = [None]  # cancellable hold music task started in on_client_connected
    ##### For Explicit Human Call transfer
    await session_registry.register(session_id, "genesys", websocket=websocket_client, serializer=genesys_serializer, task=task, extra={"llm": llm})

    @genesys_serializer.event_handler("on_open")
    async def on_open(serializer, message):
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

        prefetch_start = datetime.utcnow()
        loyalty_data, bookings_data = prefetch_task
        prefetch_done = True
        logger.info("[on_open] Pre-fetch already complete")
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
                ext = "extension_cf87a316d5104327949bb7b8286980a0_"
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
                greeting_message = f"इंडिगो में आपका स्वागत है, {given_name}। कृपया बताएँ कि मैं आपकी कैसे सहायता कर सकती हूँ।  To book a reservation or for any modification we highly recommend you experience our digital platforms, assistance through our call center specialist may attract a facilitation fee, visit www .goIndiGo.in for details by proceeding with this call you give your consent to this call being recorded for training and quality purposes and for compliance with applicable regulatory requirements more details regarding IndiGo's privacy policy are available on our website www.goIndiGo.in"
            else:
                greeting_message = "इंडिगो में आपका स्वागत है। कृपया बताएँ कि मैं आपकी कैसे सहायता कर सकती हूँ।  To book a reservation or for any modification we highly recommend you experience our digital platforms, assistance through our call center specialist may attract a facilitation fee, visit www .goIndiGo.in for details by proceeding with this call you give your consent to this call being recorded for training and quality purposes and for compliance with applicable regulatory requirements more details regarding IndiGo's privacy policy are available on our website www.goIndiGo.in"
        else:
            if given_name:
                greeting_message = f"Welcome to IndiGo, {given_name}. इंडिगो में आपका स्वागत है।  To book a reservation or for any modification we highly recommend you experience our digital platforms, assistance through our call center specialist may attract a facilitation fee, visit www .goIndiGo.in for details by proceeding with this call you give your consent to this call being recorded for training and quality purposes and for compliance with applicable regulatory requirements more details regarding IndiGo's privacy policy are available on our website www.goIndiGo.in"
            else:
                greeting_message = "Welcome to IndiGo. इंडिगो में आपका स्वागत है।  To book a reservation or for any modification we highly recommend you experience our digital platforms, assistance through our call center specialist may attract a facilitation fee, visit www .goIndiGo.in for details by proceeding with this call you give your consent to this call being recorded for training and quality purposes and for compliance with applicable regulatory requirements more details regarding IndiGo's privacy policy are available on our website www.goIndiGo.in"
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

        # ── Select prompt based on input_vars flags ──────────────────────────
        if str(vars.get("VIP_CIP", "")).lower() == "true" and _vip_prompt:
            active_prompt = _vip_prompt
            logger.info("[on_open] Using vip_prompt")

        # elif str(vars.get("ERM", "")).lower() == "true" and _erm_prompt:
        #     active_prompt = _erm_prompt + "\n\n## STANDARD FLOW\n\n" + (system_prompt or "")
        #     logger.info("[on_open] Using erm_prompt + system_prompt fallback")

        elif str(vars.get("Flight_Disruption", "")).lower() == "true" and _flight_disruption_prompt:
            active_prompt = _flight_disruption_prompt + "\n\n## STANDARD FLOW\n\n" + (system_prompt or "")
            logger.info("[on_open] Using flight_disruption_prompt + system_prompt fallback")

        elif str(vars.get("Overage", "")).lower() == "true" and _overage_prompt:
            active_prompt = _overage_prompt
            logger.info("[on_open] Using overage_prompt")

        else:
            # ── Standard call: compose modular prompt ────────────────────────
            prompt_parts = []

            # 1. Blue Chip section (only when givenName found)
            if given_name and _blue_chip_prompt:
                blue_chip_section = _blue_chip_prompt.replace("{GREETING_MESSAGE}", greeting_message)
                prompt_parts.append(blue_chip_section)
                logger.info(f"[on_open] Blue Chip section prepended for givenName={given_name!r}")

            # 2. Sub-case section based on bookings count
            if bookings_count == 1 and _sub_case_a_prompt:
                sub_case = _sub_case_a_prompt.replace("{GREETING_MESSAGE}", greeting_message).replace("{GIVEN_NAME}", given_name)
                prompt_parts.append(sub_case)
                logger.info("[on_open] Sub-case A: single booking")
            elif bookings_count > 1 and _sub_case_b_prompt:
                sub_case = _sub_case_b_prompt.replace("{GREETING_MESSAGE}", greeting_message)
                prompt_parts.append(sub_case)
                logger.info(f"[on_open] Sub-case B: {bookings_count} bookings")
            elif _sub_case_c_prompt:
                prompt_parts.append(_sub_case_c_prompt.replace("{GREETING_MESSAGE}", greeting_message))
                logger.info("[on_open] Sub-case C: no bookings found")

            # 3. Modular flow prompts — order matters: PNR capture → routing check → authentication
            if _pnr_capture_prompt:
                prompt_parts.append(_pnr_capture_prompt)
            if _no_pnr_path_prompt:
                prompt_parts.append(_no_pnr_path_prompt)
            if _authentication_prompt:
                prompt_parts.append(_authentication_prompt)

            # 4. Main system prompt — always from local file, never from Redis
            prompt_parts.append(_local_system_prompt or system_prompt or "")

            active_prompt = "\n\n".join(prompt_parts)
            logger.info("[on_open] Composed modular prompt")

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

        # Explicit language directive — overrides any default language assumptions
        active_language = "Hindi" if sf_language == "hindi" else "English"
        extra += f"\n\nACTIVE LANGUAGE: {active_language}. Respond ONLY in {active_language} for the entire call unless the customer explicitly switches language. Do not mix languages or translate responses."

        greeting_rules = (
            "\n\n## GREETING RULES — MANDATORY, NO EXCEPTIONS\n"
            "- NEVER generate, improvise, or invent a greeting of your own.\n"
            "- The ONLY greeting you are allowed to speak is the one explicitly provided to you in the call-start instruction.\n"
            "- Do NOT add any words before or after the provided greeting text.\n"
            "- Do NOT paraphrase, translate, shorten, or extend the provided greeting in any way.\n"
            "- This rule overrides every other instruction in this prompt.\n\n"
            "BEHAVIOR:\n"
            "- Always continue the conversation as if the greeting has already been completed.\n"
            "- Respond only to the user's query or intent.\n"
            "- Be concise and professional.\n\n"
            "If you generate any greeting, it is considered an error."
        )
        final_prompt = enriched_prompt + extra + pre_fetched_context + greeting_rules
        await llm.update_instructions(final_prompt)
        logger.info("[on_open] System prompt updated with participant/input_vars/pre-fetched data")

        # Inject exact greeting text so the LLM cannot improvise the opening line.
        # The sub-case instructions handle everything after the greeting.
        first_turn_instruction = (
            f"[call started — your ONLY allowed opening is EXACTLY: {greeting_message} — "
            f"output those words verbatim, zero additions, zero omissions, zero paraphrasing — "
            f"then continue as per the sub-case instructions in your prompt]"
        )
        logger.info(f"[on_open] LLM trigger START — elapsed since run_bot entry={time.monotonic() - _prefetch_start:.3f}s")
        await task.queue_frames([
            LLMMessagesAppendFrame(messages=[{"role": "user", "content": first_turn_instruction}]),
            LLMRunFrame()
        ])

        # Start hold music AFTER queuing LLMRunFrame — audio only flows to caller after on_open returns
        # (Genesys sends "opened" only after this handler completes)
        # The TTSStartObserver will set stop_event when TTS begins, stopping hold music cleanly
        _hold_music_stop = asyncio.Event()

        class _TTSStartObserver(BaseObserver):
            async def on_push_frame(self, data: FramePushed):
                if isinstance(data.frame, TTSStartedFrame) and not _hold_music_stop.is_set():
                    logger.info("[hold_music] TTSStartedFrame detected — stopping hold music")
                    _hold_music_stop.set()

        task.add_observer(_TTSStartObserver())
        _hold_music_path = os.path.join(_base, "Indigo FINAL Master - 201224.wav")
        _hold_music_task_ref[0] = asyncio.create_task(
            _stream_hold_music_looping(task_ref, _hold_music_path, sample_rate=8000, stop_event=_hold_music_stop)
        )
        logger.info("[on_open] Hold music started — will stop when TTS begins")

        # If pre-fetch didn't finish in time, inject context when it does
        if not prefetch_done:
            async def _inject_prefetch_when_ready():
                try:
                    ld, bd = await prefetch_task
                    gn, bl, rl, bc = _extract_prefetch(ld, bd)
                    call_data["_input_vars"] = input_vars or {}
                    s_info = session_registry.get(session_id)
                    if s_info:
                        s_info.extra["record_locators"] = rl
                        s_info.extra["given_name"] = gn
                        s_info.extra["bookings_count"] = bc
                    context = (
                        "\n\n## PRE-FETCHED CALLER DATA (now available)\n"
                        "IMPORTANT: Record locators are for INTERNAL ROUTING USE ONLY. Never speak, read out, or mention any record locator or PNR to the customer under any circumstance.\n"
                        f"- givenName: {gn or '(not found)'}\n"
                        f"- Bookings found: {bc}\n"
                        f"- Record locators (INTERNAL — DO NOT SPEAK): {json.dumps(rl)}\n"
                        f"- Full bookings data: {json.dumps(bl)}\n"
                    )
                    await task.queue_frames([
                        LLMMessagesAppendFrame(messages=[{"role": "user", "content": context}])
                    ])
                    logger.info(f"[on_open] Injected delayed pre-fetch: given_name={gn!r}, bookings={bc}")
                    turn_tracker.record_tool_call(
                        "pre_fetch_caller_data",
                        {"phone_number": phone_number},
                        {"loyalty_data": ld, "bookings_data": bd},
                        start_time=prefetch_start,
                    )
                except Exception:
                    logger.exception("[on_open] Background pre-fetch injection failed")
            asyncio.create_task(_inject_prefetch_when_ready())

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
        nonlocal _nudge_count, _bot_busy  ####### Added  _bot_busy for bot response queue issue ######

        if not _greeting_spoken:
            return
###### Adding this for the Queue responses on tool call #######
        if _bot_busy:              # ← ADD THIS
            return                 # ← ADD THIS
###############################################################

        elapsed = time.monotonic() - _last_user_speech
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

        # Hard timeout — 3 min total silence
        if elapsed >= HARD_TIMEOUT:
            logger.info(f"[Genesys] Hard timeout ({HARD_TIMEOUT}s) — transferring to human agent")
            output_vars = _build_transfer_vars()
            genesys_serializer.set_output_variables(output_vars)
            disconnect_msg = genesys_serializer.create_disconnect_message(
                reason="completed",
                action="transfer",
                output_variables=output_vars,
                info="No user response for 3 minutes",
            )
            try:
                await websocket_client.send_text(json.dumps(disconnect_msg))
                logger.info("[Genesys] Hard timeout transfer sent")
            except Exception as e:
                logger.error(f"[Genesys] Hard timeout transfer failed: {e}")
            call_data["human_transfer"] = True
            call_data["intents"] = call_data.get("intents") or ["Other_Query"]
            turn_tracker.record_tool_call(
                "hard_timeout_transfer",
                output_vars,
                {"status": "transfer_initiated", "reason": "No user response for 3 minutes"},
                start_time=datetime.utcnow(),
            )
            await task.cancel()
            return

        # Max nudges reached
        if _nudge_count >= MAX_NUDGES:
            logger.info(f"[Genesys] {MAX_NUDGES} nudges unanswered — transferring to human agent")
            output_vars = _build_transfer_vars()
            genesys_serializer.set_output_variables(output_vars)
            disconnect_msg = genesys_serializer.create_disconnect_message(
                reason="completed",
                action="transfer",
                output_variables=output_vars,
                info=f"No response after {MAX_NUDGES} attempts",
            )
            try:
                await websocket_client.send_text(json.dumps(disconnect_msg))
                logger.info("[Genesys] Max nudge transfer sent")
            except Exception as e:
                logger.error(f"[Genesys] Max nudge transfer failed: {e}")
            call_data["human_transfer"] = True
            call_data["intents"] = call_data.get("intents") or ["Other_Query"]
            turn_tracker.record_tool_call(
                "max_nudge_transfer",
                output_vars,
                {"status": "transfer_initiated", "reason": f"No response after {MAX_NUDGES} attempts"},
                start_time=datetime.utcnow(),
            )
            await task.cancel()
            return

        # Nudge — ask if user is still there
        _nudge_count += 1
        _bot_busy = True ####### Added this For the Queue response issue ########
        logger.info(f"[Genesys] Nudge #{_nudge_count} — elapsed={elapsed:.1f}s")
        if hasattr(llm, 'trigger_response'):
            try:
                await llm.trigger_response()
                logger.info(f"[Genesys] Nudge #{_nudge_count} sent via trigger_response")
            except Exception as e:
                logger.warning(f"[Genesys] Nudge #{_nudge_count} trigger_response failed: {e} — skipping")
                _nudge_count -= 1
        else:
            nudge = [{"role": "user", "content": "[silence — user has not responded, ask briefly if they are still on the line]"}]
            await task.queue_frames([
                LLMMessagesAppendFrame(messages=nudge),
                LLMRunFrame()
            ])
            logger.info(f"[Genesys] Nudge #{_nudge_count} sent via LLMMessagesAppendFrame")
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
    # @transcript.event_handler("on_transcript_update")
    # async def on_transcript_update(processor, frame):
    #     nonlocal _nudge_count, _last_user_speech, _greeting_spoken, _bot_busy
    #     for msg in frame.messages:
    #         if msg.role == "user":
    #             _nudge_count = 0
    #             _last_user_speech = time.monotonic()
    #             _bot_busy = True ##### Added this for the Queue response issue on tool call ######
    #             turn_tracker.record_user_transcription(msg.content)
    #         elif msg.role == "assistant":
    #             _bot_busy = False ##### Added this for the Queue response issue on tool call ######
    #             _last_user_speech = time.monotonic() ##### Added this for the Queue response issue on tool call ######
    #             if not _greeting_spoken:
    #                 _greeting_spoken = True
    #                 _nudge_count = 0
    #                 _last_user_speech = time.monotonic()
    #                 logger.info("[transcript] Greeting spoken — nudge monitoring starts now")
    #             turn_tracker.record_assistant_response(msg.content)
    #             await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
    #             await kafka_producer.publish(broadcast_id, "assistant", msg.content)

    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        nonlocal _nudge_count, _last_user_speech, _greeting_spoken, _bot_busy

        for msg in frame.messages:
            if msg.role == "user":
                _nudge_count = 0
                _last_user_speech = time.monotonic()
                _bot_busy = True
                turn_tracker.record_user_transcription(msg.content)

            elif msg.role == "assistant":
                _bot_busy = False
                _last_user_speech = time.monotonic()

                if not _greeting_spoken:
                    _greeting_spoken = True
                    logger.info("[transcript] Greeting spoken — nudge monitoring starts now")

                turn_tracker.record_assistant_response(msg.content)
                await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
                await kafka_producer.publish(broadcast_id, "assistant", msg.content)
###############################################################################

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Genesys client connected")
        await audio_buffer.start_recording()
        await kafka_producer.publish_audio_stream_event(
            broadcast_id, "stream_started", input_sample_rate=8000
        )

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

        # Flush any buffered assistant text that hasn't been flushed yet
        # (happens when call drops while bot is still speaking — BotStoppedSpeakingFrame never fires)
        assistant_proc = transcript._assistant_processor
        if assistant_proc and assistant_proc._current_assistant_text_parts:
            logger.info("Flushing pending assistant transcript before logging")
            await assistant_proc._emit_aggregated_assistant_text()

        raw_intents = call_data.get("intents", [])
        intents = {name: [] for name in raw_intents}
        human_transfer = call_data.get("human_transfer", False)
        logger.info(f"call_data={call_data}, intents={intents}")
       
        try:
            result = dump_session_logs(
                turn_tracker=turn_tracker,
                session_id=session_id,
                phone_no=phone_number,
                start_time=start_time,
                end_time=datetime.utcnow(),
                org_id=organization_id,
                intents=intents,
                human_transfer=human_transfer
            )
            logger.info(f"📊 Session log result: {result}")
        except Exception:
            logger.exception("Failed to dump session logs")
        await kafka_producer.publish_session_event(broadcast_id, "session_ended")
        await broadcaster.cleanup_session(broadcast_id)

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Genesys client disconnected")
        await session_registry.unregister(session_id)
        await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")
        # Wait briefly so any in-flight STT frame (e.g. "thank you" just before hangup)
        # has time to travel through the pipeline and be recorded by on_transcript_update
        # before task.cancel() stops the pipeline.
        await asyncio.sleep(1.5)
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)