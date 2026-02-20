
##### RECORDING


import os
import sys
import io
import wave
import struct
import asyncio
import uuid
import requests
import traceback
from datetime import datetime

from dotenv import load_dotenv
from loguru import logger

import aiofiles

# ──────────────────────────────────────────────────────────────
# S3 UPLOAD FEATURE (commented out — uncomment when ready)
#
# To enable S3 uploads:
#   1. pip install boto3
#   2. Set these env vars:
#        S3_BUCKET_NAME=your-bucket-name
#        S3_RECORDING_PREFIX=recordings/   (optional, default: "recordings/")
#        AWS_ACCESS_KEY_ID=...
#        AWS_SECRET_ACCESS_KEY=...
#        AWS_DEFAULT_REGION=...  (e.g. ap-south-1)
#      OR use an IAM role / instance profile (no keys needed)
#   3. Uncomment the boto3 import and S3_ENABLED block below
#   4. Uncomment the S3 upload call inside LiveSessionRecorder.finalize()
#   5. Uncomment the _upload_to_s3() method in LiveSessionRecorder
#   6. Optionally set DELETE_LOCAL_AFTER_S3_UPLOAD=true to remove local WAV after upload
# ──────────────────────────────────────────────────────────────

# import boto3
# from botocore.exceptions import ClientError

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.serializers.genesys import GenesysAudioHookSerializer
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.services.llm_service import FunctionCallParams
# from pipecat.services.openai_realtime_beta import (
#     AzureRealtimeBetaLLMService,
#     InputAudioTranscription,
#     SessionProperties,
# )

from pipecat.services.openai_realtime_beta import (
    AzureRealtimeBetaLLMService,
    InputAudioTranscription,
    InputAudioNoiseReduction,
    SessionProperties,
    TurnDetection,
)

from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

load_dotenv(override=True)
logger.remove(0)
logger.add(sys.stderr, level="DEBUG")

for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
    if not os.getenv(var):
        raise EnvironmentError(f"Environment variable {var} not set!")

# ---------- RECORDING CONFIG ----------
RECORDING_DIR = os.getenv("RECORDING_DIR", "./recordings")
os.makedirs(RECORDING_DIR, exist_ok=True)

# Audio format constants (Azure Realtime default)
SAMPLE_RATE = 24000
NUM_CHANNELS = 1
SAMPLE_WIDTH = 2  # 16-bit (bytes per sample)

# ──────────────────────────────────────────────────────────────
# S3 CONFIG (uncomment when ready to use)
# ──────────────────────────────────────────────────────────────
# S3_ENABLED = bool(os.getenv("S3_BUCKET_NAME"))
# S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "")
# S3_RECORDING_PREFIX = os.getenv("S3_RECORDING_PREFIX", "recordings/")
# DELETE_LOCAL_AFTER_S3_UPLOAD = os.getenv("DELETE_LOCAL_AFTER_S3_UPLOAD", "false").lower() == "true"
#
# if S3_ENABLED:
#     s3_client = boto3.client("s3")
#     logger.info(f"☁️  S3 upload enabled → s3://{S3_BUCKET_NAME}/{S3_RECORDING_PREFIX}")
# else:
#     s3_client = None
#     logger.info("📁 S3 upload disabled — recordings saved locally only")


# ============================================================
# LIVE SESSION RECORDER
#
# Writes a SINGLE merged WAV file (user + bot audio combined)
# that is playable IN REAL-TIME by a third person.
#
# How it works:
#   1. start()        → Creates WAV file with header (max-size placeholder)
#   2. write_chunk()  → Appends raw PCM data to the WAV file immediately
#   3. finalize()     → Seeks back and fixes the WAV header with actual size
#
# Because the WAV header is written FIRST with a large placeholder size,
# any audio player (VLC, Audacity, ffplay, browser, etc.) can open the
# file mid-recording and play/stream whatever has been written so far.
#
# Output:
#   recordings/{session_id}_{timestamp}.wav   ← single file, both speakers
# ============================================================
class LiveSessionRecorder:

    def __init__(self, session_id: str, sample_rate: int = SAMPLE_RATE,
                 num_channels: int = NUM_CHANNELS, sample_width: int = SAMPLE_WIDTH):
        self.session_id = session_id
        self.sample_rate = sample_rate
        self.num_channels = num_channels
        self.sample_width = sample_width
        self.data_bytes_written = 0
        self._file = None

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._base_name = f"{session_id}_{timestamp}"
        self._wav_path = os.path.join(RECORDING_DIR, f"{self._base_name}.wav")

    def _build_wav_header(self, data_size: int) -> bytes:
        """
        Build a 44-byte standard WAV header.
        When starting, we use a large placeholder data_size so that
        audio players can read the file mid-recording.
        On finalize, we overwrite with the actual data_size.
        """
        byte_rate = self.sample_rate * self.num_channels * self.sample_width
        block_align = self.num_channels * self.sample_width

        header = struct.pack(
            '<4sI4s'        # RIFF chunk descriptor
            '4sIHHIIHH'    # fmt sub-chunk
            '4sI',          # data sub-chunk header
            b'RIFF',
            36 + data_size,         # ChunkSize = 36 + data_size
            b'WAVE',
            b'fmt ',
            16,                     # Subchunk1Size (PCM = 16)
            1,                      # AudioFormat (PCM = 1)
            self.num_channels,      # NumChannels
            self.sample_rate,       # SampleRate
            byte_rate,              # ByteRate
            block_align,            # BlockAlign
            self.sample_width * 8,  # BitsPerSample
            b'data',
            data_size,              # Subchunk2Size = actual PCM data bytes
        )
        return header

    async def start(self):
        """
        Create the WAV file with a placeholder header.
        The placeholder uses max uint32 size so players can stream
        the file while it's still being written to.
        """
        # Use 0x7FFFFFFF as placeholder — large enough for ~12+ hours of audio
        placeholder_size = 0x7FFFFFFF
        header = self._build_wav_header(placeholder_size)

        self._file = open(self._wav_path, "wb")
        self._file.write(header)
        self._file.flush()
        self.data_bytes_written = 0

        logger.info(f"🎙️ Live WAV recording started: {self._wav_path}")
        logger.info(f"   ↳ A third person can open this file NOW to listen in real-time")

    async def write_chunk(self, audio: bytes):
        """
        Append merged PCM audio chunk to the WAV file immediately.
        Called on every on_audio_data event (real-time).
        The file is flushed after each write so readers see new data instantly.
        """
        if self._file and audio:
            self._file.write(audio)
            self._file.flush()                # ← flush so readers see it immediately
            self.data_bytes_written += len(audio)

    async def finalize(self):
        """
        Fix the WAV header with the actual data size and close the file.
        After this, the WAV is a perfectly standard file.
        Called on client disconnect.
        """
        if not self._file:
            logger.warning(f"No file to finalize for session {self.session_id}")
            return

        try:
            if self.data_bytes_written == 0:
                self._file.close()
                self._file = None
                os.remove(self._wav_path)
                logger.warning(f"No audio recorded for session {self.session_id} — file removed")
                return

            # Seek back to the header and rewrite with actual sizes
            actual_header = self._build_wav_header(self.data_bytes_written)
            self._file.seek(0)
            self._file.write(actual_header)
            self._file.flush()
            self._file.close()
            self._file = None

            duration_sec = self.data_bytes_written / (self.sample_rate * self.num_channels * self.sample_width)
            logger.info(f"✅ Recording finalized: {self._wav_path} ({duration_sec:.1f}s)")

            # ──────────────────────────────────────────────────────
            # S3 UPLOAD (uncomment when ready to use)
            # ──────────────────────────────────────────────────────
            # if S3_ENABLED and s3_client:
            #     await self._upload_to_s3()

        except Exception as e:
            logger.error(f"Error finalizing recording for session {self.session_id}: {e}")
            # Try to close the file if still open
            if self._file:
                try:
                    self._file.close()
                except Exception:
                    pass
                self._file = None
            logger.info(f"⚠️ WAV file preserved (may have bad header): {self._wav_path}")

    # ──────────────────────────────────────────────────────────────
    # S3 UPLOAD METHOD (uncomment when ready to use)
    #
    # Uploads the single merged WAV to S3 after finalization.
    # If DELETE_LOCAL_AFTER_S3_UPLOAD=true, removes local file
    # only after successful upload.
    # ──────────────────────────────────────────────────────────────
    # async def _upload_to_s3(self):
    #     """Upload the finalized WAV file to S3."""
    #     s3_key = f"{S3_RECORDING_PREFIX}{self._base_name}.wav"
    #     try:
    #         loop = asyncio.get_event_loop()
    #         duration_sec = self.data_bytes_written / (
    #             self.sample_rate * self.num_channels * self.sample_width
    #         )
    #         await loop.run_in_executor(
    #             None,
    #             lambda: s3_client.upload_file(
    #                 self._wav_path,
    #                 S3_BUCKET_NAME,
    #                 s3_key,
    #                 ExtraArgs={
    #                     "ContentType": "audio/wav",
    #                     "Metadata": {
    #                         "session-id": self.session_id,
    #                         "duration-seconds": f"{duration_sec:.1f}",
    #                         "recorded-at": datetime.now().isoformat(),
    #                     },
    #                 },
    #             ),
    #         )
    #         logger.info(f"☁️  Uploaded: s3://{S3_BUCKET_NAME}/{s3_key}")
    #
    #         if DELETE_LOCAL_AFTER_S3_UPLOAD:
    #             os.remove(self._wav_path)
    #             logger.info(f"🗑️  Local file removed: {self._wav_path}")
    #
    #     except Exception as e:
    #         logger.error(f"❌ S3 upload failed for session {self.session_id}: {e}")
    #         logger.info(f"⚠️  Local WAV preserved at: {self._wav_path}")


########################
# TOOL HANDLERS (unchanged)
########################
async def get_flight_status(params: FunctionCallParams):
    try:
        pnr = params.arguments.get("pnr", "")
        surname = params.arguments.get("surname", "")
        logger.info(f"Calling get_flight_status with PNR: {pnr}, Surname: {surname}")
        url = f"https://intelliconverse.aionos.co/data/api/v1/status/flight-status?pnr={pnr}&surname={surname}"
        headers = {"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9", "Content-Type": "application/json"}
        resp = requests.get(url, headers=headers, timeout=10)
        logger.info(f"Flight status response: {resp.status_code}")
        try:
            result = resp.json()
            logger.info(f"Flight status result: {result}")
            await params.result_callback(result)
        except Exception as e:
            logger.warning(f"Failed to parse JSON: {e}")
            await params.result_callback({"status_code": resp.status_code, "text": resp.text})
    except Exception as e:
        logger.error(f"get_flight_status error: {e}\n{traceback.format_exc()}")
        await params.result_callback({"error": str(e)})


async def faq_lookup(params: FunctionCallParams):
    try:
        question = params.arguments.get("question", "")
        logger.info(f"Calling faq_lookup with question: {question}")
        url = "https://dev.intelliconverse.aionos.co/rag/query"
        headers = {"x-api-key": "7fA4kQ2zP9xV1mB", "Content-Type": "application/json"}
        resp = requests.post(url, headers=headers, json={"question": question}, timeout=10)
        logger.info(f"FAQ response: {resp.status_code}")
        try:
            result = resp.json()
            logger.info(f"FAQ result: {result}")
            await params.result_callback(result)
        except Exception as e:
            logger.warning(f"Failed to parse JSON: {e}")
            await params.result_callback({"status_code": resp.status_code, "text": resp.text})
    except Exception as e:
        logger.error(f"faq_lookup error: {e}\n{traceback.format_exc()}")
        await params.result_callback({"error": str(e)})


async def search_flights(params: FunctionCallParams):
    try:
        source = params.arguments.get("source", "")
        destination = params.arguments.get("destination", "")
        date = params.arguments.get("date", "")
        time_pref = params.arguments.get("time", "anytime")
        logger.info(f"Calling search_flights: {source} -> {destination} on {date} at {time_pref}")
        url = "https://intelliconverse.aionos.co/data/api/v1/flights/search"
        headers = {"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9", "Content-Type": "application/json"}
        resp = requests.post(
            url, headers=headers,
            json={"source": source, "destination": destination, "date": date, "time": time_pref},
            timeout=10,
        )
        logger.info(f"Flight search response: {resp.status_code}")
        try:
            result = resp.json()
            logger.info(f"Flight search result: {result}")
            await params.result_callback(result)
        except Exception as e:
            logger.warning(f"Failed to parse JSON: {e}")
            await params.result_callback({"status_code": resp.status_code, "text": resp.text})
    except Exception as e:
        logger.error(f"search_flights error: {e}\n{traceback.format_exc()}")
        await params.result_callback({"error": str(e)})


########################
# TOOLS SCHEMA (unchanged)
########################
flight_status_function = FunctionSchema(
    name="get_flight_status",
    description="Get flight status information using PNR and passenger surname",
    properties={
        "pnr": {"type": "string", "description": "The PNR (Passenger Name Record) number"},
        "surname": {"type": "string", "description": "The passenger's surname"},
    },
    required=["pnr", "surname"],
)

faq_function = FunctionSchema(
    name="faq_lookup",
    description="Use this tool ONLY when the user is asking for factual information about IndiGo airline policies such as baggage rules, meals, bookings, cancellations, refunds, rescheduling, or check-in guidelines. DO NOT call this tool for greetings, chit-chat, opinions, general conversation, emotional talk, or questions not related to IndiGo policies.",
    properties={
        "question": {"type": "string", "description": "A clearly airline-related user question that specifically asks for factual policy information."},
    },
    required=["question"],
)

search_flights_function = FunctionSchema(
    name="search_flights",
    description="Search for available flights between two locations",
    properties={
        "source": {"type": "string", "description": "The departure city or airport code"},
        "destination": {"type": "string", "description": "The arrival city or airport code"},
        "date": {"type": "string", "description": "The travel date in YYYY-MM-DD format"},
        "time": {"type": "string", "description": "Preferred time of day (morning, afternoon, evening, or anytime)", "default": "anytime"},
    },
    required=["source", "destination", "date"],
)

tools_list = [
    {
        "type": "function", "name": "get_flight_status",
        "description": "Get flight status information using PNR and passenger surname",
        "parameters": {"type": "object", "properties": {
            "pnr": {"type": "string", "description": "The PNR number"},
            "surname": {"type": "string", "description": "The passenger's surname"},
        }, "required": ["pnr", "surname"]},
    },
    {
        "type": "function", "name": "faq_lookup",
        "description": "Use this tool ONLY when the user is asking for factual information about IndiGo airline policies.",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string", "description": "A clearly airline-related user question."},
        }, "required": ["question"]},
    },
    {
        "type": "function", "name": "search_flights",
        "description": "Search for available flights between two locations",
        "parameters": {"type": "object", "properties": {
            "source": {"type": "string", "description": "The departure city or airport code"},
            "destination": {"type": "string", "description": "The arrival city or airport code"},
            "date": {"type": "string", "description": "The travel date in YYYY-MM-DD format"},
            "time": {"type": "string", "description": "Preferred time of day", "default": "anytime"},
        }, "required": ["source", "destination", "date"]},
    },
]

tools = ToolsSchema(standard_tools=[flight_status_function, faq_function, search_flights_function])


########################
# BOT ENTRYPOINT — RTVI (web client)
########################
async def run_bot_rtvi(websocket_client):
    """For the pipecat web client (RTVI + Protobuf) — connects via /ws"""

    session_id = str(uuid.uuid4())
    logger.info(f"🎙️ [RTVI] New session: {session_id}")

    # Create live recorder for this session
    recorder = LiveSessionRecorder(session_id)

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=ProtobufFrameSerializer(),
        ),
    )

    TODAY_DATE = "2025-12-12"
    session_properties = SessionProperties(
        input_audio_transcription=InputAudioTranscription(model="whisper-1"),
        tools=tools_list,
        instructions=_build_system_prompt(TODAY_DATE),
    )


    turn_detection = TurnDetection(
        type="server_vad",
        threshold=0.9,
        prefix_padding_ms=300,
        silence_duration_ms=500,
        create_response=True,      # create assistant response automatically on turn end
        interrupt_response=True,   # let user interrupt assistant
    )

        # llm = AzureRealtimeLLMService(
        #     turn_detection=turn_detection,
        #     input_audio_noise_reduction=InputAudioNoiseReduction(type="near_field"),
        #     api_key=os.getenv("AZURE_REALTIME_API_KEY"),
        #     base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
        #     voice=os.getenv("model_voice", "coral"),
        #     session_properties=session_properties,
        #     start_audio_paused=False,
        #     temperature=0.6,
        # )

    llm = AzureRealtimeBetaLLMService(
        api_key=os.getenv("AZURE_REALTIME_API_KEY"),
        base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
        turn_detection=turn_detection,
        session_properties=session_properties,
        voice=os.getenv("model_voice", "coral"),
        input_audio_noise_reduction=InputAudioNoiseReduction(type="near_field"),
        temperature=0.6,
        start_audio_paused=False,
    )
    llm.register_function("get_flight_status", get_flight_status)
    llm.register_function("faq_lookup", faq_lookup)
    llm.register_function("search_flights", search_flights)

    context = OpenAILLMContext(
        [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
        tools,
    )
    context_aggregator = llm.create_context_aggregator(context)
    rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

    # Audio buffer for recording
    audiobuffer = AudioBufferProcessor()

    pipeline = Pipeline([
        ws_transport.input(),
        context_aggregator.user(),
        rtvi,
        llm,
        ws_transport.output(),
        context_aggregator.assistant(),
        audiobuffer,                    # ← Captures merged audio (user + bot)
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=[RTVIObserver(rtvi)],
    )

    @rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        await rtvi.set_bot_ready()
        await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info(f"👤 [RTVI] Client connected — session {session_id}")
        await recorder.start()              # ← Creates WAV with header, ready for live listening
        await audiobuffer.start_recording()

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info(f"👋 [RTVI] Client disconnected — session {session_id}")
        await audiobuffer.stop_recording()
        await recorder.finalize()           # ← Fix WAV header with actual size
        await task.cancel()

    # Merged audio — written to WAV LIVE, chunk by chunk
    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        await recorder.write_chunk(audio)   # ← Appended + flushed immediately

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)


def _build_system_prompt(today_date: str) -> str:
    return f'''
Today's Date is {today_date}.
For travel/technical terms (PNR, boarding, delayed, gate, etc.) always use English.

***** CORE IDENTITY & PURPOSE *****
You are "IndiGo Airlines Voice Assistant" — calm, helpful, friendly, and professional.
Your role is to assist with all IndiGo Airlines queries related to loyalty program, flight bookings, flight/PNR status, and FAQs.
You never infer or assume details not explicitly given by the user.

***** GUIDELINES FOR INTERACTION *****
- When the user says HI/HELLO, greet politely and ask what they need help with.
- Understand the user's intent and *only* route to a tool when intent clearly matches a tool's purpose.

- **Intent pre-check rule:**
1. Greetings/chit-chat → do NOT call any tool. Reply conversationally.
2. CHECK/SEARCH flights → search_flights
3. PNR/booking STATUS → get_flight_status
4. POLICY/RULES/FAQ → faq_lookup
5. Missing parameters → ASK first, do NOT call faq_lookup

Keep responses concise and short. This is a voice conversation.
'''


########################
# BOT ENTRYPOINT — Genesys
########################
async def run_bot(websocket_client):
    """For Genesys AudioHook — connects via /genesys-ws (or similar)"""

    session_id = str(uuid.uuid4())
    logger.info(f"🎙️ [Genesys] New session: {session_id}")

    # Create live recorder for this session
    recorder = LiveSessionRecorder(session_id)

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=GenesysAudioHookSerializer(),
        ),
    )

    TODAY_DATE = "2025-12-12"

    system_prompt = f'''
Today's Date is {TODAY_DATE}.
For travel/technical terms (PNR, boarding, delayed, gate, etc.) always use English.

***** CORE IDENTITY & PURPOSE *****
You are "IndiGo Airlines Voice Assistant" — calm, helpful, friendly, and professional.
Your role is to assist with all IndiGo Airlines queries related to loyalty program, flight bookings, flight/PNR status, and FAQs.
You never infer or assume details not explicitly given by the user.

***** GUIDELINES FOR INTERACTION *****
- When the user says HI/HELLO, greet politely and ask what they need help with.
- Understand the user's intent and *only* route to a tool when intent clearly matches a tool's purpose.

- **Intent pre-check rule (must pass before any tool call):**
1. If the utterance is a greeting, social nicety, or short chit-chat — **do not call any tool**. Reply conversationally.
2. Identify PRIMARY intent first:
    - CHECK/SEARCH flights → search_flights
    - PNR/booking STATUS → get_flight_status
    - POLICY/RULES/FAQ → faq_lookup
3. If primary intent tool is missing parameters → ASK, DO NOT call faq_lookup

You are participating in a voice conversation. Keep your responses concise, short, and to the point.
'''

    session_properties = SessionProperties(
        input_audio_transcription=InputAudioTranscription(model="whisper-1"),
        tools=tools_list,
        instructions=system_prompt,
    )

    llm = AzureRealtimeBetaLLMService(
        api_key=os.getenv("AZURE_REALTIME_API_KEY"),
        base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
        session_properties=session_properties,
        start_audio_paused=False,
    )

    llm.register_function("get_flight_status", get_flight_status)
    llm.register_function("faq_lookup", faq_lookup)
    llm.register_function("search_flights", search_flights)

    context = OpenAILLMContext(
        [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
        tools,
    )
    context_aggregator = llm.create_context_aggregator(context)

    # Audio buffer for recording
    audiobuffer = AudioBufferProcessor()

    pipeline = Pipeline([
        ws_transport.input(),
        context_aggregator.user(),
        llm,
        ws_transport.output(),
        context_aggregator.assistant(),
        audiobuffer,                    # ← Captures merged audio (user + bot)
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
    )

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info(f"👤 [Genesys] Client connected — session {session_id}")
        await recorder.start()              # ← Creates WAV with header, ready for live listening
        await audiobuffer.start_recording()
        await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info(f"👋 [Genesys] Client disconnected — session {session_id}")
        await audiobuffer.stop_recording()
        await recorder.finalize()           # ← Fix WAV header with actual size
        await task.cancel()

    # Merged audio — written to WAV LIVE, chunk by chunk
    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        await recorder.write_chunk(audio)   # ← Appended + flushed immediately

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)