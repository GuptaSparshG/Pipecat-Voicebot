# ###### This is the Agent working with the Indigo tools Using azure realtime
# import os
# import sys
# from datetime import datetime
# import requests
# import traceback

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.audio.vad.silero import SileroVADAnalyzer
# from pipecat.audio.vad.vad_analyzer import VADParams
# from pipecat.audio.filters.noisereduce_filter import NoisereduceFilter
# from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
# from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
# from pipecat.frames.frames import LLMRunFrame, TTSSpeakFrame
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
# from pipecat.serializers.protobuf import ProtobufFrameSerializer
# from pipecat.runner.livekit import configure
# from pipecat.transports.livekit.transport import LiveKitParams, LiveKitTransport
# from pipecat.services.llm_service import FunctionCallParams
# from pipecat.services.openai_realtime_beta import (
#     AzureRealtimeBetaLLMService,
#     InputAudioTranscription,
#     SessionProperties,
# )

# from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# load_dotenv(override=True)

# logger.remove(0)
# logger.add(sys.stderr, level="DEBUG")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")

# ########################



# ########################
# # TOOL HANDLERS (real HTTP calls)
# ########################
# async def get_flight_status(params: FunctionCallParams):
#     """Call the Flight Status tool (GET with query params)."""
#     try:
#         pnr = params.arguments.get("pnr", "")
#         surname = params.arguments.get("surname", "")
        
#         logger.info(f"Calling get_flight_status with PNR: {pnr}, Surname: {surname}")
#         url = f"https://intelliconverse.aionos.co/data/api/v1/status/flight-status?pnr={pnr}&surname={surname}"
#         headers = {
#             "x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9",
#             "Content-Type": "application/json",
#         }
        
#         resp = requests.get(url, headers=headers, timeout=10)
#         logger.info(f"Flight status response: {resp.status_code}")
        
#         try:
#             result = resp.json()
#             logger.info(f"Flight status result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON response: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"get_flight_status error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# async def faq_lookup(params: FunctionCallParams):
#     """Call the FAQ tool (POST JSON)."""
#     try:
#         question = params.arguments.get("question", "")
#         logger.info(f"Calling faq_lookup with question: {question}")
        
#         url = "https://dev.intelliconverse.aionos.co/rag/query"
#         headers = {
#             "x-api-key": "7fA4kQ2zP9xV1mB",
#             "Content-Type": "application/json",
#         }
        
#         resp = requests.post(url, headers=headers, json={"question": question}, timeout=10)
#         logger.info(f"FAQ response: {resp.status_code}")
        
#         try:
#             result = resp.json()
#             logger.info(f"FAQ result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON response: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"faq_lookup error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# async def search_flights(params: FunctionCallParams):
#     """Call the Flight Search tool (POST JSON)."""
#     try:
#         source = params.arguments.get("source", "")
#         destination = params.arguments.get("destination", "")
#         date = params.arguments.get("date", "")
#         time_pref = params.arguments.get("time", "anytime")
        
#         logger.info(f"Calling search_flights: {source} -> {destination} on {date} at {time_pref}")
        
#         url = "https://intelliconverse.aionos.co/data/api/v1/flights/search"
#         headers = {
#             "x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9",
#             "Content-Type": "application/json",
#         }
        
#         resp = requests.post(
#             url,
#             headers=headers,
#             json={"source": source, "destination": destination, "date": date, "time": time_pref},
#             timeout=10,
#         )
#         logger.info(f"Flight search response: {resp.status_code}")
        
#         try:
#             result = resp.json()
#             logger.info(f"Flight search result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON response: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"search_flights error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# # Define function schemas using standardized schema
# flight_status_function = FunctionSchema(
#     name="get_flight_status",
#     description="Get flight status information using PNR and passenger surname",
#     properties={
#         "pnr": {
#             "type": "string",
#             "description": "The PNR (Passenger Name Record) number",
#         },
#         "surname": {
#             "type": "string",
#             "description": "The passenger's surname",
#         },
#     },
#     required=["pnr", "surname"],
# )

# faq_function = FunctionSchema(
#     name="faq_lookup",
#     description="Use this tool ONLY when the user is asking for factual information about IndiGo airline policies such as baggage rules, meals, bookings, cancellations, refunds, rescheduling, or check-in guidelines. DO NOT call this tool for greetings, chit-chat, opinions, general conversation, emotional talk, or questions not related to IndiGo policies.",
#     properties={
#         "question": {
#             "type": "string",
#             "description": "A clearly airline-related user question that specifically asks for factual policy information.",
#         }
#     },
#     required=["question"],
# )

# search_flights_function = FunctionSchema(
#     name="search_flights",
#     description="Search for available flights between two locations",
#     properties={
#         "source": {
#             "type": "string",
#             "description": "The departure city or airport code",
#         },
#         "destination": {
#             "type": "string",
#             "description": "The arrival city or airport code",
#         },
#         "date": {
#             "type": "string",
#             "description": "The travel date in YYYY-MM-DD format",
#         },
#         "time": {
#             "type": "string",
#             "description": "Preferred time of day (morning, afternoon, evening, or anytime)",
#             "default": "anytime",
#         },
#     },
#     required=["source", "destination", "date"],
# )

# # Create tools list for Azure Realtime (Azure Realtime API format)
# tools_list = [
#     {
#         "type": "function",
#         "name": "get_flight_status",
#         "description": "Get flight status information using PNR and passenger surname",
#         "parameters": {
#             "type": "object",
#             "properties": {
#                 "pnr": {
#                     "type": "string",
#                     "description": "The PNR (Passenger Name Record) number",
#                 },
#                 "surname": {
#                     "type": "string",
#                     "description": "The passenger's surname",
#                 },
#             },
#             "required": ["pnr", "surname"],
#         },
#     },
#     {
#         "type": "function",
#         "name": "faq_lookup",
#         "description": "Use this tool ONLY when the user is asking for factual information about IndiGo airline policies such as baggage rules, meals, bookings, cancellations, refunds, rescheduling, or check-in guidelines. DO NOT call this tool for greetings, chit-chat, opinions, general conversation, emotional talk, or questions not related to IndiGo policies.",
#         "parameters": {
#             "type": "object",
#             "properties": {
#                 "question": {
#                     "type": "string",
#                     "description": "A clearly airline-related user question that specifically asks for factual policy information.",
#                 }
#             },
#             "required": ["question"],
#         },
#     },
#     {
#         "type": "function",
#         "name": "search_flights",
#         "description": "Search for available flights between two locations",
#         "parameters": {
#             "type": "object",
#             "properties": {
#                 "source": {
#                     "type": "string",
#                     "description": "The departure city or airport code",
#                 },
#                 "destination": {
#                     "type": "string",
#                     "description": "The arrival city or airport code",
#                 },
#                 "date": {
#                     "type": "string",
#                     "description": "The travel date in YYYY-MM-DD format",
#                 },
#                 "time": {
#                     "type": "string",
#                     "description": "Preferred time of day (morning, afternoon, evening, or anytime)",
#                     "default": "anytime",
#                 },
#             },
#             "required": ["source", "destination", "date"],
#         },
#     },
# ]

# # Create tools schema for context (OpenAI format) - using FunctionSchema objects
# tools = ToolsSchema(standard_tools=[flight_status_function, faq_function, search_flights_function])


# async def run_bot(websocket_client):
#     """
#     Creates a new isolated pipeline for each WebSocket connection.
#     Each connection gets its own service instances to prevent state conflicts.
#     """
#     connection_id = id(websocket_client)
#     logger.info(f"🔗 Starting new bot instance for connection {connection_id}")

#     try:
#         TODAY_DATE = "2025-12-12"

#         system_prompt = f"""
# Today's Date is {TODAY_DATE}.
# For travel/technical terms (PNR, boarding, delayed, gate, etc.) always use English.

# ***** CORE IDENTITY & PURPOSE *****
# You are "IndiGo Airlines Voice Assistant" — calm, helpful, friendly, and professional.
# Your role is to assist with all IndiGo Airlines queries related to loyalty program,
# flight bookings, flight/PNR status, and FAQs.
# You never infer or assume details not explicitly given by the user.

# ***** GUIDELINES FOR INTERACTION *****
# - Greet politely on hello/hi
# - Route to tools ONLY when intent is clear
# - Ask for missing parameters before tool calls
# """

#         session_properties = SessionProperties(
#             input_audio_transcription=InputAudioTranscription(model="whisper-1"),
#             tools=tools_list,
#             instructions=system_prompt,
#         )

#         llm = AzureRealtimeBetaLLMService(
#             api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#             base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#             session_properties=session_properties,
#             start_audio_paused=False,
#             keepalive_interval=5,      # 🔥 critical
#             send_ping_on_idle=True, 
#             # sample_rate=8000, 

#         )

#         llm.register_function("get_flight_status", get_flight_status)
#         llm.register_function("faq_lookup", faq_lookup)
#         llm.register_function("search_flights", search_flights)

#         context = OpenAILLMContext(
#             [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#             tools,
#         )
#         context_aggregator = llm.create_context_aggregator(context)
#         # llm.set_context(context)


#         ws_transport = FastAPIWebsocketTransport(
#             websocket=websocket_client,
#             params=FastAPIWebsocketParams(
#                 audio_in_enabled=True,
#                 audio_out_enabled=True,
#                 add_wav_header=False,
#                 vad_analyzer=SileroVADAnalyzer(),
#                 serializer=ProtobufFrameSerializer(),
#             ),
#         )

#         rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

#         pipeline = Pipeline(
#             [
#                 ws_transport.input(),
#                 context_aggregator.user(),
#                 rtvi,
#                 llm,
#                 ws_transport.output(),
#                 context_aggregator.assistant(),
#             ]
#         )

#         task = PipelineTask(
#             pipeline,
#             params=PipelineParams(
#                 allow_interruptions=True,
#                 enable_metrics=True,
#                 enable_tool_calling=True,
#                 enable_usage_metrics=True,
#                 # audio_in_sample_rate=8000,
#                 # audio_out_sample_rate=8000,
#             ),
#             observers=[RTVIObserver(rtvi)],
#         )

#         @rtvi.event_handler("on_client_ready")
#         async def on_client_ready(rtvi):
#             logger.info("Pipecat client ready")
#             await rtvi.set_bot_ready()
#             await task.queue_frames([LLMRunFrame()])

#         @ws_transport.event_handler("on_client_connected")
#         async def on_client_connected(transport, client):
#             logger.info("Pipecat client connected")

#         @ws_transport.event_handler("on_client_disconnected")
#         async def on_client_disconnected(transport, client):
#             logger.info("Pipecat client disconnected")
#             await task.cancel()

#         runner = PipelineRunner(handle_sigint=False)
#         await runner.run(task)

#     except Exception as e:
#         logger.error(
#             f"[{connection_id}] Bot failure: {e}\n{traceback.format_exc()}"
#         )
#     finally:
#         logger.info(f"[{connection_id}] Bot instance cleaned up")


#######



import os
import sys
import traceback
import httpx
from dotenv import load_dotenv
from loguru import logger

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai_realtime_beta import (
    AzureRealtimeBetaLLMService,
    InputAudioTranscription,
    SessionProperties,
)
from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

# ------------------- ENV -------------------
load_dotenv(override=True)

logger.remove(0)
logger.add(sys.stderr, level="DEBUG")

for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
    if not os.getenv(var):
        raise EnvironmentError(f"Missing env var {var}")

# ------------------- TOOLS -------------------
async def get_flight_status(params: FunctionCallParams):
    try:
        pnr = params.arguments["pnr"]
        surname = params.arguments["surname"]

        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://intelliconverse.aionos.co/data/api/v1/status/flight-status",
                params={"pnr": pnr, "surname": surname},
                headers={"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9"},
            )
            await params.result_callback(resp.json())
    except Exception as e:
        await params.result_callback({"error": str(e)})


async def faq_lookup(params: FunctionCallParams):
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                "https://dev.intelliconverse.aionos.co/rag/query",
                json={"question": params.arguments["question"]},
                headers={"x-api-key": "7fA4kQ2zP9xV1mB"},
            )
            await params.result_callback(resp.json())
    except Exception as e:
        await params.result_callback({"error": str(e)})


async def search_flights(params: FunctionCallParams):
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                "https://intelliconverse.aionos.co/data/api/v1/flights/search",
                json=params.arguments,
                headers={"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9"},
            )
            await params.result_callback(resp.json())
    except Exception as e:
        await params.result_callback({"error": str(e)})

# ------------------- SCHEMAS -------------------
tools_list = [
    {
        "type": "function",
        "name": "get_flight_status",
        "description": "Get flight status using PNR and surname",
        "parameters": {
            "type": "object",
            "properties": {
                "pnr": {"type": "string"},
                "surname": {"type": "string"},
            },
            "required": ["pnr", "surname"],
        },
    },
    {
        "type": "function",
        "name": "faq_lookup",
        "description": "IndiGo airline policy FAQ",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
            },
            "required": ["question"],
        },
    },
    {
        "type": "function",
        "name": "search_flights",
        "description": "Search flights",
        "parameters": {
            "type": "object",
            "properties": {
                "source": {"type": "string"},
                "destination": {"type": "string"},
                "date": {"type": "string"},
                "time": {"type": "string"},
            },
            "required": ["source", "destination", "date"],
        },
    },
]

# ------------------- BOT -------------------
async def run_bot(websocket):
    logger.info("🔗 Client connected")

    system_prompt = """
You are IndiGo Airlines Voice Assistant.
Be calm, professional and helpful.
Ask for missing details before calling tools.
"""

    session_properties = SessionProperties(
        instructions=system_prompt,
        tools=tools_list,
        input_audio_transcription=InputAudioTranscription(model="whisper-1"),
    )

    llm = AzureRealtimeBetaLLMService(
        api_key=os.getenv("AZURE_REALTIME_API_KEY"),
        base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
        session_properties=session_properties,
        start_audio_paused=False,
        keepalive_interval=5,
        send_ping_on_idle=True,
    )

    llm.register_function("get_flight_status", get_flight_status)
    llm.register_function("faq_lookup", faq_lookup)
    llm.register_function("search_flights", search_flights)

    # ✅ EMPTY CONTEXT — WAIT FOR USER AUDIO
    context = OpenAILLMContext([], ToolsSchema([]))
    llm._context = context
    context_agg = llm.create_context_aggregator(context)

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_analyzer=SileroVADAnalyzer(),
            serializer=ProtobufFrameSerializer(),
        ),
    )

    rtvi = RTVIProcessor(RTVIConfig([]))

    pipeline = Pipeline(
        [
            ws_transport.input(),
            context_agg.user(),
            rtvi,
            llm,
            ws_transport.output(),
            context_agg.assistant(),
        ]
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            allow_interruptions=True,
            enable_tool_calling=True,
        ),
        observers=[RTVIObserver(rtvi)],
    )

    @rtvi.event_handler("on_client_ready")
    async def ready(_):
        logger.info("✅ Bot ready")
        await task.queue_frames(
            [TTSSpeakFrame("नमस्ते! मैं IndiGo Airlines की वॉयस असिस्टेंट हूँ।")]
        )

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)
