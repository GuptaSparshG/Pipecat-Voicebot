# ##### IndiGo Agent — Genesys AudioHook Version
# import os
# import sys
# import requests
# import traceback

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.audio.vad.silero import SileroVADAnalyzer

# from pipecat.frames.frames import LLMRunFrame
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext

# # CHANGE 1: Replace ProtobufFrameSerializer with GenesysFrameSerializer
# from pipecat.serializers.genesys import GenesysAudioHookSerializer

# from pipecat.services.llm_service import FunctionCallParams
# from pipecat.services.openai_realtime_beta import (
#     AzureRealtimeBetaLLMService,
#     InputAudioTranscription,
#     SessionProperties,
# )
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# # CHANGE 2: Remove all RTVI imports — Genesys does NOT use RTVI protocol
# # REMOVED: from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
# # REMOVED: from pipecat.runner.livekit import configure
# # REMOVED: from pipecat.transports.livekit.transport import LiveKitParams, LiveKitTransport
# # REMOVED: from pipecat.serializers.protobuf import ProtobufFrameSerializer
# # REMOVED: NoisereduceFilter, SmartTurnParams, LocalSmartTurnAnalyzerV3 (unused)

# load_dotenv(override=True)
# logger.remove(0)
# logger.add(sys.stderr, level="DEBUG")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")


# ########################
# # TOOL HANDLERS (unchanged)
# ########################
# async def get_flight_status(params: FunctionCallParams):
#     try:
#         pnr = params.arguments.get("pnr", "")
#         surname = params.arguments.get("surname", "")
#         logger.info(f"Calling get_flight_status with PNR: {pnr}, Surname: {surname}")
#         url = f"https://intelliconverse.aionos.co/data/api/v1/status/flight-status?pnr={pnr}&surname={surname}"
#         headers = {"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9", "Content-Type": "application/json"}
#         resp = requests.get(url, headers=headers, timeout=10)
#         try:
#             await params.result_callback(resp.json())
#         except Exception:
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"get_flight_status error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# async def faq_lookup(params: FunctionCallParams):
#     try:
#         question = params.arguments.get("question", "")
#         logger.info(f"Calling faq_lookup with question: {question}")
#         url = "https://dev.intelliconverse.aionos.co/rag/query"
#         headers = {"x-api-key": "7fA4kQ2zP9xV1mB", "Content-Type": "application/json"}
#         resp = requests.post(url, headers=headers, json={"question": question}, timeout=10)
#         try:
#             await params.result_callback(resp.json())
#         except Exception:
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"faq_lookup error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# async def search_flights(params: FunctionCallParams):
#     try:
#         source = params.arguments.get("source", "")
#         destination = params.arguments.get("destination", "")
#         date = params.arguments.get("date", "")
#         time_pref = params.arguments.get("time", "anytime")
#         logger.info(f"Calling search_flights: {source} -> {destination} on {date} at {time_pref}")
#         url = "https://intelliconverse.aionos.co/data/api/v1/flights/search"
#         headers = {"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9", "Content-Type": "application/json"}
#         resp = requests.post(url, headers=headers, json={"source": source, "destination": destination, "date": date, "time": time_pref}, timeout=10)
#         try:
#             await params.result_callback(resp.json())
#         except Exception:
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"search_flights error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# # Tools definitions (unchanged)
# tools_list = [
#     {"type": "function", "name": "get_flight_status",
#      "description": "Get flight status information using PNR and passenger surname",
#      "parameters": {"type": "object", "properties": {"pnr": {"type": "string"}, "surname": {"type": "string"}}, "required": ["pnr", "surname"]}},
#     {"type": "function", "name": "faq_lookup",
#      "description": "Use this tool ONLY for IndiGo airline policy questions (baggage, meals, cancellations, refunds, check-in). NOT for greetings or chit-chat.",
#      "parameters": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}},
#     {"type": "function", "name": "search_flights",
#      "description": "Search for available flights between two locations",
#      "parameters": {"type": "object", "properties": {
#          "source": {"type": "string"}, "destination": {"type": "string"},
#          "date": {"type": "string"}, "time": {"type": "string", "default": "anytime"}},
#          "required": ["source", "destination", "date"]}},
# ]

# tools = ToolsSchema(standard_tools=[
#     FunctionSchema(name="get_flight_status", description="Get flight status", properties={"pnr": {"type": "string"}, "surname": {"type": "string"}}, required=["pnr", "surname"]),
#     FunctionSchema(name="faq_lookup", description="FAQ lookup for IndiGo policies", properties={"question": {"type": "string"}}, required=["question"]),
#     FunctionSchema(name="search_flights", description="Search flights", properties={"source": {"type": "string"}, "destination": {"type": "string"}, "date": {"type": "string"}, "time": {"type": "string"}}, required=["source", "destination", "date"]),
# ])


# async def run_bot(websocket_client):
#     # CHANGE 3: Use GenesysFrameSerializer instead of ProtobufFrameSerializer
#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             # vad_analyzer=SileroVADAnalyzer(),
#             # serializer=GenesysFrameSerializer(),
#             audio_out_fixed_packet_size=1600,
#             serializer = GenesysAudioHookSerializer(
#                 # params=GenesysAudioHookSerializer.InputParams(
#                 #     channel=AudioHookChannel.EXTERNAL, supported_languages=["en-US", "es-ES"], selected_language="en-US",

#                 )
#             )

# )  # ← KEY CHANGE
    
    

#     TODAY_DATE = "2025-12-12"

#     system_prompt = f'''
# Today's Date is {TODAY_DATE}.
# For travel/technical terms (PNR, boarding, delayed, gate, etc.) always use English.

# ***** CORE IDENTITY & PURPOSE *****
# You are "IndiGo Airlines Voice Assistant" — calm, helpful, friendly, and professional.
# Your role is to assist with all IndiGo Airlines queries related to loyalty program, flight bookings, flight/PNR status, and FAQs.
# You never infer or assume details not explicitly given by the user.

# ***** GUIDELINES FOR INTERACTION *****
# - When the user says HI/HELLO, greet politely and ask what they need help with.
# - Understand the user's intent and *only* route to a tool when intent clearly matches a tool's purpose.

# - **Intent pre-check rule:**
# 1. Greetings/chit-chat → do NOT call any tool. Reply conversationally.
# 2. CHECK/SEARCH flights → search_flights
# 3. PNR/booking STATUS → get_flight_status
# 4. POLICY/RULES/FAQ → faq_lookup
# 5. Missing parameters → ASK first, do NOT call faq_lookup

# Keep responses concise and short. This is a voice conversation.
# '''

#     session_properties = SessionProperties(
#         input_audio_transcription=InputAudioTranscription(model="whisper-1"),
#         tools=tools_list,
#         instructions=system_prompt,
#     )

#     llm = AzureRealtimeBetaLLMService(
#         api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#         base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#         session_properties=session_properties,
#         start_audio_paused=False,
#     )

#     llm.register_function("get_flight_status", get_flight_status)
#     llm.register_function("faq_lookup", faq_lookup)
#     llm.register_function("search_flights", search_flights)

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)

#     # CHANGE 4: Remove RTVIProcessor from pipeline — Genesys doesn't use RTVI
#     pipeline = Pipeline(
#         [
#             ws_transport.input(),
#             context_aggregator.user(),
#             llm,
#             ws_transport.output(),
#             context_aggregator.assistant(),
#         ]
#     )

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#         ),
#         # REMOVED: observers=[RTVIObserver(rtvi)]
#     )

#     # CHANGE 4 cont: No RTVI on_client_ready — kick off on connect directly
#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Genesys client connected")
#         await task.queue_frames([LLMRunFrame()])  # ← start conversation on connect

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Genesys client disconnected")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)



########


# import os
# import sys
# import requests
# import traceback

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# # from pipecat.audio.vad.silero import SileroVADAnalyzer
# from pipecat.frames.frames import LLMRunFrame
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext

# # ✅ CHANGED: GenesysFrameSerializer instead of ProtobufFrameSerializer
# # from pipecat.serializers.genesys import GenesysFrameSerializer
# from pipecat.serializers.genesys import GenesysAudioHookSerializer

# from pipecat.services.llm_service import FunctionCallParams
# from pipecat.services.openai_realtime_beta import (
#     AzureRealtimeBetaLLMService,
#     InputAudioTranscription,
#     SessionProperties,
# )
# from pipecat.serializers.protobuf import ProtobufFrameSerializer
# from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# # ✅ REMOVED: ProtobufFrameSerializer, RTVIProcessor, RTVIConfig, RTVIObserver
# # ✅ REMOVED: LiveKitParams, LiveKitTransport, configure
# # ✅ REMOVED: NoisereduceFilter, SmartTurnParams, LocalSmartTurnAnalyzerV3 (were unused)

# load_dotenv(override=True)
# logger.remove(0)
# logger.add(sys.stderr, level="DEBUG")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")


# ########################
# # TOOL HANDLERS (unchanged)
# ########################
# async def get_flight_status(params: FunctionCallParams):
#     try:
#         pnr = params.arguments.get("pnr", "")
#         surname = params.arguments.get("surname", "")
#         logger.info(f"Calling get_flight_status with PNR: {pnr}, Surname: {surname}")
#         url = f"https://intelliconverse.aionos.co/data/api/v1/status/flight-status?pnr={pnr}&surname={surname}"
#         headers = {"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9", "Content-Type": "application/json"}
#         resp = requests.get(url, headers=headers, timeout=10)
#         logger.info(f"Flight status response: {resp.status_code}")
#         try:
#             result = resp.json()
#             logger.info(f"Flight status result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"get_flight_status error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# async def faq_lookup(params: FunctionCallParams):
#     try:
#         question = params.arguments.get("question", "")
#         logger.info(f"Calling faq_lookup with question: {question}")
#         url = "https://dev.intelliconverse.aionos.co/rag/query"
#         headers = {"x-api-key": "7fA4kQ2zP9xV1mB", "Content-Type": "application/json"}
#         resp = requests.post(url, headers=headers, json={"question": question}, timeout=10)
#         logger.info(f"FAQ response: {resp.status_code}")
#         try:
#             result = resp.json()
#             logger.info(f"FAQ result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"faq_lookup error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# async def search_flights(params: FunctionCallParams):
#     try:
#         source = params.arguments.get("source", "")
#         destination = params.arguments.get("destination", "")
#         date = params.arguments.get("date", "")
#         time_pref = params.arguments.get("time", "anytime")
#         logger.info(f"Calling search_flights: {source} -> {destination} on {date} at {time_pref}")
#         url = "https://intelliconverse.aionos.co/data/api/v1/flights/search"
#         headers = {"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9", "Content-Type": "application/json"}
#         resp = requests.post(
#             url, headers=headers,
#             json={"source": source, "destination": destination, "date": date, "time": time_pref},
#             timeout=10,
#         )
#         logger.info(f"Flight search response: {resp.status_code}")
#         try:
#             result = resp.json()
#             logger.info(f"Flight search result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"search_flights error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# ########################
# # TOOLS SCHEMA (unchanged)
# ########################
# flight_status_function = FunctionSchema(
#     name="get_flight_status",
#     description="Get flight status information using PNR and passenger surname",
#     properties={
#         "pnr": {"type": "string", "description": "The PNR (Passenger Name Record) number"},
#         "surname": {"type": "string", "description": "The passenger's surname"},
#     },
#     required=["pnr", "surname"],
# )

# faq_function = FunctionSchema(
#     name="faq_lookup",
#     description="Use this tool ONLY when the user is asking for factual information about IndiGo airline policies such as baggage rules, meals, bookings, cancellations, refunds, rescheduling, or check-in guidelines. DO NOT call this tool for greetings, chit-chat, opinions, general conversation, emotional talk, or questions not related to IndiGo policies.",
#     properties={
#         "question": {"type": "string", "description": "A clearly airline-related user question that specifically asks for factual policy information."},
#     },
#     required=["question"],
# )

# search_flights_function = FunctionSchema(
#     name="search_flights",
#     description="Search for available flights between two locations",
#     properties={
#         "source": {"type": "string", "description": "The departure city or airport code"},
#         "destination": {"type": "string", "description": "The arrival city or airport code"},
#         "date": {"type": "string", "description": "The travel date in YYYY-MM-DD format"},
#         "time": {"type": "string", "description": "Preferred time of day (morning, afternoon, evening, or anytime)", "default": "anytime"},
#     },
#     required=["source", "destination", "date"],
# )

# tools_list = [
#     {
#         "type": "function", "name": "get_flight_status",
#         "description": "Get flight status information using PNR and passenger surname",
#         "parameters": {"type": "object", "properties": {
#             "pnr": {"type": "string", "description": "The PNR number"},
#             "surname": {"type": "string", "description": "The passenger's surname"},
#         }, "required": ["pnr", "surname"]},
#     },
#     {
#         "type": "function", "name": "faq_lookup",
#         "description": "Use this tool ONLY when the user is asking for factual information about IndiGo airline policies such as baggage rules, meals, bookings, cancellations, refunds, rescheduling, or check-in guidelines. DO NOT call this tool for greetings, chit-chat, opinions, general conversation, emotional talk, or questions not related to IndiGo policies.",
#         "parameters": {"type": "object", "properties": {
#             "question": {"type": "string", "description": "A clearly airline-related user question."},
#         }, "required": ["question"]},
#     },
#     {
#         "type": "function", "name": "search_flights",
#         "description": "Search for available flights between two locations",
#         "parameters": {"type": "object", "properties": {
#             "source": {"type": "string", "description": "The departure city or airport code"},
#             "destination": {"type": "string", "description": "The arrival city or airport code"},
#             "date": {"type": "string", "description": "The travel date in YYYY-MM-DD format"},
#             "time": {"type": "string", "description": "Preferred time of day (morning, afternoon, evening, or anytime)", "default": "anytime"},
#         }, "required": ["source", "destination", "date"]},
#     },
# ]

# tools = ToolsSchema(standard_tools=[flight_status_function, faq_function, search_flights_function])


# ########################
# # BOT ENTRYPOINT
# ########################
# async def run_bot_rtvi(websocket_client):
#     """For the pipecat web client (RTVI + Protobuf) — connects via /ws"""
#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             # vad_analyzer=SileroVADAnalyzer(),
#             serializer=ProtobufFrameSerializer(),  # ← web client needs this
#         ),
#     )

#     TODAY_DATE = "2025-12-12"
#     session_properties = SessionProperties(
#         input_audio_transcription=InputAudioTranscription(model="whisper-1"),
#         tools=tools_list,
#         instructions=_build_system_prompt(TODAY_DATE),
#     )

#     llm = AzureRealtimeBetaLLMService(
#         api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#         base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#         session_properties=session_properties,
#         start_audio_paused=False,
#     )
#     llm.register_function("get_flight_status", get_flight_status)
#     llm.register_function("faq_lookup", faq_lookup)
#     llm.register_function("search_flights", search_flights)

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)
#     rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

#     pipeline = Pipeline([
#         ws_transport.input(),
#         context_aggregator.user(),
#         rtvi,
#         llm,
#         ws_transport.output(),
#         context_aggregator.assistant(),
#     ])

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#         observers=[RTVIObserver(rtvi)],
#     )

#     @rtvi.event_handler("on_client_ready")
#     async def on_client_ready(rtvi):
#         await rtvi.set_bot_ready()
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# def _build_system_prompt(today_date: str) -> str:
#     return f'''
# Today's Date is {today_date}.
# For travel/technical terms (PNR, boarding, delayed, gate, etc.) always use English.

# ***** CORE IDENTITY & PURPOSE *****
# You are "IndiGo Airlines Voice Assistant" — calm, helpful, friendly, and professional.
# Your role is to assist with all IndiGo Airlines queries related to loyalty program, flight bookings, flight/PNR status, and FAQs.
# You never infer or assume details not explicitly given by the user.

# ***** GUIDELINES FOR INTERACTION *****
# - When the user says HI/HELLO, greet politely and ask what they need help with.
# - Understand the user's intent and *only* route to a tool when intent clearly matches a tool's purpose.

# - **Intent pre-check rule:**
# 1. Greetings/chit-chat → do NOT call any tool. Reply conversationally.
# 2. CHECK/SEARCH flights → search_flights
# 3. PNR/booking STATUS → get_flight_status
# 4. POLICY/RULES/FAQ → faq_lookup
# 5. Missing parameters → ASK first, do NOT call faq_lookup

# Keep responses concise and short. This is a voice conversation.
# '''


# async def run_bot(websocket_client):
#     # ✅ CHANGED: GenesysFrameSerializer replaces ProtobufFrameSerializer
#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             # vad_analyzer=SileroVADAnalyzer(),
#             serializer=GenesysAudioHookSerializer(),  # ← only change in transport
#         ),
#     )

#     TODAY_DATE = "2025-12-12"

#     system_prompt = f'''
# Today's Date is {TODAY_DATE}.
# For travel/technical terms (PNR, boarding, delayed, gate, etc.) always use English.

# ***** CORE IDENTITY & PURPOSE *****
# You are "IndiGo Airlines Voice Assistant" — calm, helpful, friendly, and professional.
# Your role is to assist with all IndiGo Airlines queries related to loyalty program, flight bookings, flight/PNR status, and FAQs.
# You never infer or assume details not explicitly given by the user.

# ***** GUIDELINES FOR INTERACTION *****
# - When the user says HI/HELLO, greet politely and ask what they need help with.
# - Understand the user's intent and *only* route to a tool when intent clearly matches a tool's purpose.

# - **Intent pre-check rule (must pass before any tool call):**
# 1. If the utterance is a greeting, social nicety, or short chit-chat (examples: "hi", "hello", "how are you?", "thanks", "what's up?") — **do not call any tool**. Reply conversationally and ask a clarifying question if needed.
# 2. Identify PRIMARY intent first:
#     - If user wants to CHECK/SEARCH flights → primary intent = search_flights
#     - If user wants PNR/booking STATUS → primary intent = get_flight_status
#     - If user asks POLICY/RULES/FAQ questions → primary intent = faq_lookup
# 3. If primary intent tool is missing parameters → ASK for missing parameters, DO NOT call faq_lookup

# You are participating in a voice conversation. Keep your responses concise, short, and to the point unless specifically asked to elaborate on a topic.
# '''

#     session_properties = SessionProperties(
#         input_audio_transcription=InputAudioTranscription(model="whisper-1"),
#         tools=tools_list,
#         instructions=system_prompt,
#     )

#     llm = AzureRealtimeBetaLLMService(
#         api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#         base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#         session_properties=session_properties,
#         start_audio_paused=False,
#     )

#     llm.register_function("get_flight_status", get_flight_status)
#     llm.register_function("faq_lookup", faq_lookup)
#     llm.register_function("search_flights", search_flights)

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)

#     # ✅ CHANGED: Removed RTVIProcessor from pipeline (not needed for Genesys)
#     pipeline = Pipeline(
#         [
#             ws_transport.input(),
#             context_aggregator.user(),
#             llm,
#             ws_transport.output(),
#             context_aggregator.assistant(),
#         ]
#     )

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#         ),
#         # ✅ REMOVED: observers=[RTVIObserver(rtvi)]
#     )

#     # ✅ CHANGED: LLMRunFrame moved here — Genesys has no RTVI on_client_ready event
#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Genesys client connected")
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Genesys client disconnected")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


####### Call transfer #######

# import asyncio
# import json
# import os
# import sys
# import requests
# import traceback

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.frames.frames import LLMRunFrame
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
# from pipecat.serializers.genesys import GenesysAudioHookSerializer
# from pipecat.services.llm_service import FunctionCallParams
# from pipecat.services.openai_realtime_beta import (
#     AzureRealtimeBetaLLMService,
#     InputAudioTranscription,
#     SessionProperties,
# )
# from pipecat.serializers.protobuf import ProtobufFrameSerializer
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
# # UUI HELPER
# ########################
# def build_uui_hex(data: dict, protocol_discriminator: str = "00") -> str:
#     """
#     Encodes a dict → JSON → UTF-8 hex → Genesys UUI string.
#     Genesys Architect attaches this as the SIP User-to-User header on transfer.
#     """
#     json_payload = json.dumps(data, separators=(",", ":"))
#     hex_payload  = json_payload.encode("utf-8").hex()
#     return f"{protocol_discriminator}{hex_payload}"


# ########################
# # TOOL HANDLERS
# ########################
# async def get_flight_status(params: FunctionCallParams):
#     try:
#         pnr     = params.arguments.get("pnr", "")
#         surname = params.arguments.get("surname", "")
#         logger.info(f"Calling get_flight_status with PNR: {pnr}, Surname: {surname}")
#         url     = f"https://intelliconverse.aionos.co/data/api/v1/status/flight-status?pnr={pnr}&surname={surname}"
#         headers = {"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9", "Content-Type": "application/json"}
#         resp    = requests.get(url, headers=headers, timeout=10)
#         logger.info(f"Flight status response: {resp.status_code}")
#         try:
#             result = resp.json()
#             logger.info(f"Flight status result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"get_flight_status error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# async def faq_lookup(params: FunctionCallParams):
#     try:
#         question = params.arguments.get("question", "")
#         logger.info(f"Calling faq_lookup with question: {question}")
#         url     = "https://dev.intelliconverse.aionos.co/rag/query"
#         headers = {"x-api-key": "7fA4kQ2zP9xV1mB", "Content-Type": "application/json"}
#         resp    = requests.post(url, headers=headers, json={"question": question}, timeout=10)
#         logger.info(f"FAQ response: {resp.status_code}")
#         try:
#             result = resp.json()
#             logger.info(f"FAQ result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"faq_lookup error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# async def search_flights(params: FunctionCallParams):
#     try:
#         source      = params.arguments.get("source", "")
#         destination = params.arguments.get("destination", "")
#         date        = params.arguments.get("date", "")
#         time_pref   = params.arguments.get("time", "anytime")
#         logger.info(f"Calling search_flights: {source} -> {destination} on {date} at {time_pref}")
#         url     = "https://intelliconverse.aionos.co/data/api/v1/flights/search"
#         headers = {"x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9", "Content-Type": "application/json"}
#         resp    = requests.post(
#             url, headers=headers,
#             json={"source": source, "destination": destination, "date": date, "time": time_pref},
#             timeout=10,
#         )
#         logger.info(f"Flight search response: {resp.status_code}")
#         try:
#             result = resp.json()
#             logger.info(f"Flight search result: {result}")
#             await params.result_callback(result)
#         except Exception as e:
#             logger.warning(f"Failed to parse JSON: {e}")
#             await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#     except Exception as e:
#         logger.error(f"search_flights error: {e}\n{traceback.format_exc()}")
#         await params.result_callback({"error": str(e)})


# # ── Transfer handler (factory — needs websocket + serializer in closure) ───────
# def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
#     async def transfer_to_agent(params: FunctionCallParams):
#         reason = params.arguments.get("reason", "Customer requested a human agent")

#         logger.info(f"[transfer_to_agent] Signalling Genesys to transfer | reason='{reason}'")

#         # Just tell Genesys: stop this session and transfer the call.
#         # Genesys handles everything else (routing, dialing, queue).
#         disconnect_msg = serializer.create_disconnect_message(
#             reason="completed",
#             action="transfer",
#             info=reason,
#         )

#         try:
#             await websocket_client.send_text(json.dumps(disconnect_msg))
#             logger.info(f"[transfer_to_agent] Disconnect msg sent: {disconnect_msg}")
#         except Exception as e:
#             logger.error(f"[transfer_to_agent] Failed to send msg: {e}")

#         # Give TTS time to finish the goodbye line before Genesys cuts the session
#         await asyncio.sleep(8)

#         await params.result_callback({"status": "transfer_initiated", "reason": reason})

#     return transfer_to_agent


# ########################
# # TOOLS SCHEMA
# ########################
# flight_status_function = FunctionSchema(
#     name="get_flight_status",
#     description="Get flight status information using PNR and passenger surname",
#     properties={
#         "pnr":     {"type": "string", "description": "The PNR (Passenger Name Record) number"},
#         "surname": {"type": "string", "description": "The passenger's surname"},
#     },
#     required=["pnr", "surname"],
# )

# faq_function = FunctionSchema(
#     name="faq_lookup",
#     description="Use this tool ONLY when the user is asking for factual information about IndiGo airline policies such as baggage rules, meals, bookings, cancellations, refunds, rescheduling, or check-in guidelines. DO NOT call this tool for greetings, chit-chat, opinions, general conversation, emotional talk, or questions not related to IndiGo policies.",
#     properties={
#         "question": {"type": "string", "description": "A clearly airline-related user question that specifically asks for factual policy information."},
#     },
#     required=["question"],
# )

# search_flights_function = FunctionSchema(
#     name="search_flights",
#     description="Search for available flights between two locations",
#     properties={
#         "source":      {"type": "string", "description": "The departure city or airport code"},
#         "destination": {"type": "string", "description": "The arrival city or airport code"},
#         "date":        {"type": "string", "description": "The travel date in YYYY-MM-DD format"},
#         "time":        {"type": "string", "description": "Preferred time of day (morning, afternoon, evening, or anytime)", "default": "anytime"},
#     },
#     required=["source", "destination", "date"],
# )

# # ── NEW ───────────────────────────────────────────────────────────────────────
# transfer_to_agent_function = FunctionSchema(
#     name="transfer_to_agent",
#     description=(
#         "Transfer the caller to a live human agent. Genesys handles the actual routing. "
#         "Use when the user explicitly asks for a human, agent, or representative, "
#         "is highly frustrated, or the issue cannot be resolved by the bot. "
#         "IMPORTANT: Before calling this tool, always tell the user you are transferring them."
#     ),
#     properties={
#         "reason": {
#             "type": "string",
#             "description": "Brief reason for the transfer.",
#         },
#     },
#     required=["reason"],
# )

# tools_list = [
#     {
#         "type": "function", "name": "get_flight_status",
#         "description": "Get flight status information using PNR and passenger surname",
#         "parameters": {"type": "object", "properties": {
#             "pnr":     {"type": "string", "description": "The PNR number"},
#             "surname": {"type": "string", "description": "The passenger's surname"},
#         }, "required": ["pnr", "surname"]},
#     },
#     {
#         "type": "function", "name": "faq_lookup",
#         "description": "Use this tool ONLY when the user is asking for factual information about IndiGo airline policies such as baggage rules, meals, bookings, cancellations, refunds, rescheduling, or check-in guidelines. DO NOT call this tool for greetings, chit-chat, opinions, general conversation, emotional talk, or questions not related to IndiGo policies.",
#         "parameters": {"type": "object", "properties": {
#             "question": {"type": "string", "description": "A clearly airline-related user question."},
#         }, "required": ["question"]},
#     },
#     {
#         "type": "function", "name": "search_flights",
#         "description": "Search for available flights between two locations",
#         "parameters": {"type": "object", "properties": {
#             "source":      {"type": "string", "description": "The departure city or airport code"},
#             "destination": {"type": "string", "description": "The arrival city or airport code"},
#             "date":        {"type": "string", "description": "The travel date in YYYY-MM-DD format"},
#             "time":        {"type": "string", "description": "Preferred time of day (morning, afternoon, evening, or anytime)", "default": "anytime"},
#         }, "required": ["source", "destination", "date"]},
#     },
#     # ── NEW ──────────────────────────────────────────────────────────────────
#     {
#         "type": "function", "name": "transfer_to_agent",
#         "description": (
#             "Transfer the caller to a live human agent. Genesys handles the routing. "
#             "Use when user asks for human/agent/representative or is escalating. "
#             "Always announce the transfer before calling this tool."
#         ),
#         "parameters": {"type": "object", "properties": {
#             "reason": {"type": "string", "description": "Reason for transfer."},
#         }, "required": ["reason"]},
#     },
# ]

# tools = ToolsSchema(standard_tools=[
#     flight_status_function,
#     faq_function,
#     search_flights_function,
#     transfer_to_agent_function,   # ── NEW
# ])


# ########################
# # SYSTEM PROMPT BUILDER
# ########################
# def _build_system_prompt(today_date: str) -> str:
#     return f'''
# Today's Date is {today_date}.
# For travel/technical terms (PNR, boarding, delayed, gate, etc.) always use English.

# ***** CORE IDENTITY & PURPOSE *****
# You are "IndiGo Airlines Voice Assistant" — calm, helpful, friendly, and professional.
# Your role is to assist with all IndiGo Airlines queries related to loyalty program, flight bookings, flight/PNR status, and FAQs.
# You never infer or assume details not explicitly given by the user.

# ***** GUIDELINES FOR INTERACTION *****
# - When the user says HI/HELLO, greet politely and ask what they need help with.
# - Understand the user's intent and *only* route to a tool when intent clearly matches a tool's purpose.

# - **Intent pre-check rule (must pass before any tool call):**
# 1. Greetings/chit-chat → do NOT call any tool. Reply conversationally.
# 2. CHECK/SEARCH flights → search_flights
# 3. PNR/booking STATUS → get_flight_status
# 4. POLICY/RULES/FAQ questions → faq_lookup
# 5. Missing parameters → ASK first, do NOT call faq_lookup
# 6. User asks for a human / agent / representative, or is highly frustrated → transfer_to_agent

# ***** TRANSFER RULE *****
# Before calling transfer_to_agent, you MUST first say something like:
# "I'm connecting you to one of our agents now. Please hold on."
# Then call the tool. Do not call the tool silently.

# You are participating in a voice conversation. Keep responses concise and to the point.
# '''


# ########################
# # BOT ENTRYPOINTS
# ########################
# async def run_bot_rtvi(websocket_client):
#     """For the pipecat web client (RTVI + Protobuf) — connects via /ws"""
#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=ProtobufFrameSerializer(),
#         ),
#     )

#     TODAY_DATE = "2025-12-12"
#     session_properties = SessionProperties(
#         input_audio_transcription=InputAudioTranscription(model="whisper-1"),
#         tools=tools_list,
#         instructions=_build_system_prompt(TODAY_DATE),
#     )

#     llm = AzureRealtimeBetaLLMService(
#         api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#         base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#         session_properties=session_properties,
#         start_audio_paused=False,
#     )
#     llm.register_function("get_flight_status", get_flight_status)
#     llm.register_function("faq_lookup", faq_lookup)
#     llm.register_function("search_flights", search_flights)
#     # NOTE: transfer_to_agent not registered here — RTVI path has no Genesys serializer

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)
#     rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

#     pipeline = Pipeline([
#         ws_transport.input(),
#         context_aggregator.user(),
#         rtvi,
#         llm,
#         ws_transport.output(),
#         context_aggregator.assistant(),
#     ])

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#         observers=[RTVIObserver(rtvi)],
#     )

#     @rtvi.event_handler("on_client_ready")
#     async def on_client_ready(rtvi):
#         await rtvi.set_bot_ready()
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot(websocket_client):
#     """For Genesys AudioHook — connects via /genesys-ws (or whichever route you use)"""

#     # Instantiate once — reused by both the transport AND the transfer handler
#     genesys_serializer = GenesysAudioHookSerializer()

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=genesys_serializer,   # ← same instance
#         ),
#     )

#     TODAY_DATE = "2025-12-12"
#     session_properties = SessionProperties(
#         input_audio_transcription=InputAudioTranscription(model="whisper-1"),
#         tools=tools_list,
#         instructions=_build_system_prompt(TODAY_DATE),
#     )

#     llm = AzureRealtimeBetaLLMService(
#         api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#         base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#         session_properties=session_properties,
#         start_audio_paused=False,
#     )

#     llm.register_function("get_flight_status", get_flight_status)
#     llm.register_function("faq_lookup", faq_lookup)
#     llm.register_function("search_flights", search_flights)

#     # Transfer handler gets websocket + serializer via closure
#     llm.register_function(
#         "transfer_to_agent",
#         make_transfer_to_agent_handler(websocket_client, genesys_serializer),
#     )

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)

#     pipeline = Pipeline([
#         ws_transport.input(),
#         context_aggregator.user(),
#         llm,
#         ws_transport.output(),
#         context_aggregator.assistant(),
#     ])

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#     )

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Genesys client connected")
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Genesys client disconnected")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)



####### Call Transfer 2  Thios is working with genesys and the cleint code but no trancriptions ######

import asyncio
import json
import os
import sys
import requests
import traceback

from dotenv import load_dotenv
from loguru import logger

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.serializers.genesys import GenesysAudioHookSerializer
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai_realtime_beta import (
    AzureRealtimeBetaLLMService,
    InputAudioTranscription,
    SessionProperties,
)
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
load_dotenv(override=True)
logger.remove(0)
logger.add(sys.stderr, level="DEBUG")

for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
    if not os.getenv(var):
        raise EnvironmentError(f"Environment variable {var} not set!")


########################
# UUI HELPER
########################
def build_uui_hex(data: dict, protocol_discriminator: str = "00") -> str:
    """
    Encodes a dict → JSON → UTF-8 hex → Genesys UUI string.
    Genesys Architect attaches this as the SIP User-to-User header on transfer.
    """
    json_payload = json.dumps(data, separators=(",", ":"))
    hex_payload = json_payload.encode("utf-8").hex()
    return f"{protocol_discriminator}{hex_payload}"


########################
# TOOL HANDLERS
########################
async def get_flight_status(params: FunctionCallParams):
    try:
        pnr = params.arguments.get("pnr", "")
        surname = params.arguments.get("surname", "")
        logger.info(f"Calling get_flight_status with PNR: {pnr}, Surname: {surname}")
        url = f"https://intelliconverse.aionos.co/data/api/v1/status/flight-status?pnr={pnr}&surname={surname}"
        headers = {
            "x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9",
            "Content-Type": "application/json",
        }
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
        headers = {
            "x-api-key": "7fA4kQ2zP9xV1mB",
            "Content-Type": "application/json",
        }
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
        headers = {
            "x-api-key": "p8xK4bT7gH9jN2qR5vZ3wA6sD1fL0mC9",
            "Content-Type": "application/json",
        }
        resp = requests.post(
            url,
            headers=headers,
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


# ── Transfer handler (factory — needs websocket + serializer in closure) ───────
def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
    async def transfer_to_agent(params: FunctionCallParams):
        reason = params.arguments.get("reason", "Customer requested a human agent")
        logger.info(f"[transfer_to_agent] reason='{reason}'")

        # 1. Return result FIRST — this lets the LLM generate & speak the farewell
        await params.result_callback({"status": "transfer_initiated", "reason": reason})

        # 2. Wait for TTS to finish speaking the farewell message
        await asyncio.sleep(6)

        # 3. Send disconnect message telling Genesys to transfer the call
        disconnect_msg = serializer.create_disconnect_message(
            reason="completed",
            action="transfer",
            info=reason,
        )
        try:
            await websocket_client.send_text(json.dumps(disconnect_msg))
            logger.info(f"[transfer_to_agent] Disconnect msg sent: {disconnect_msg}")
        except Exception as e:
            logger.error(f"[transfer_to_agent] Failed to send disconnect msg: {e}")

    return transfer_to_agent


########################
# TOOLS SCHEMA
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
        "question": {
            "type": "string",
            "description": "A clearly airline-related user question that specifically asks for factual policy information.",
        },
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
        "time": {
            "type": "string",
            "description": "Preferred time of day (morning, afternoon, evening, or anytime)",
            "default": "anytime",
        },
    },
    required=["source", "destination", "date"],
)

transfer_to_agent_function = FunctionSchema(
    name="transfer_to_agent",
    description=(
        "Transfer the caller to a live human agent. Genesys handles the actual routing. "
        "Use when the user explicitly asks for a human, agent, or representative, "
        "is highly frustrated, or the issue cannot be resolved by the bot. "
        "IMPORTANT: Before calling this tool, always tell the user you are transferring them."
    ),
    properties={
        "reason": {
            "type": "string",
            "description": "Brief reason for the transfer.",
        },
    },
    required=["reason"],
)

tools_list = [
    {
        "type": "function",
        "name": "get_flight_status",
        "description": "Get flight status information using PNR and passenger surname",
        "parameters": {
            "type": "object",
            "properties": {
                "pnr": {"type": "string", "description": "The PNR number"},
                "surname": {"type": "string", "description": "The passenger's surname"},
            },
            "required": ["pnr", "surname"],
        },
    },
    {
        "type": "function",
        "name": "faq_lookup",
        "description": "Use this tool ONLY when the user is asking for factual information about IndiGo airline policies such as baggage rules, meals, bookings, cancellations, refunds, rescheduling, or check-in guidelines. DO NOT call this tool for greetings, chit-chat, opinions, general conversation, emotional talk, or questions not related to IndiGo policies.",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "A clearly airline-related user question.",
                },
            },
            "required": ["question"],
        },
    },
    {
        "type": "function",
        "name": "search_flights",
        "description": "Search for available flights between two locations",
        "parameters": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "The departure city or airport code"},
                "destination": {"type": "string", "description": "The arrival city or airport code"},
                "date": {"type": "string", "description": "The travel date in YYYY-MM-DD format"},
                "time": {
                    "type": "string",
                    "description": "Preferred time of day (morning, afternoon, evening, or anytime)",
                    "default": "anytime",
                },
            },
            "required": ["source", "destination", "date"],
        },
    },
    {
        "type": "function",
        "name": "transfer_to_agent",
        "description": (
            "Transfer the caller to a live human agent. Genesys handles the routing. "
            "Use when user asks for human/agent/representative or is escalating. "
            "Always announce the transfer before calling this tool."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "description": "Reason for transfer."},
            },
            "required": ["reason"],
        },
    },
]

tools = ToolsSchema(
    standard_tools=[
        flight_status_function,
        faq_function,
        search_flights_function,
        transfer_to_agent_function,
    ]
)


########################
# SYSTEM PROMPT BUILDER
########################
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

- **Intent pre-check rule (must pass before any tool call):**
1. Greetings/chit-chat → do NOT call any tool. Reply conversationally.
2. CHECK/SEARCH flights → search_flights
3. PNR/booking STATUS → get_flight_status
4. POLICY/RULES/FAQ questions → faq_lookup
5. Missing parameters → ASK first, do NOT call faq_lookup
6. User asks for a human / agent / representative, or is highly frustrated → transfer_to_agent

***** TRANSFER RULE *****
Before calling transfer_to_agent, you MUST first say something like:
"I'm connecting you to one of our agents now. Please hold on."
Then call the tool. Do not call the tool silently.

You are participating in a voice conversation. Keep responses concise and to the point.
'''


########################
# BOT ENTRYPOINTS
########################
async def run_bot_rtvi(websocket_client):
    """For the pipecat web client (RTVI + Protobuf) — connects via /ws"""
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

    llm = AzureRealtimeBetaLLMService(
        api_key=os.getenv("AZURE_REALTIME_API_KEY"),
        base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
        session_properties=session_properties,
        start_audio_paused=False,
    )

    # llm = GeminiLiveLLMService(
    #     api_key=os.getenv("GOOGLE_API_KEY"),
    #     voice_id="Puck",  # Aoede, Charon, Fenrir, Kore, Puck
    #     system_instruction=SYSTEM_INSTRUCTION,
    # )

    llm.register_function("get_flight_status", get_flight_status)
    llm.register_function("faq_lookup", faq_lookup)
    llm.register_function("search_flights", search_flights)
    # NOTE: transfer_to_agent not registered here — RTVI path has no Genesys

    context = OpenAILLMContext(
        [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
        tools,
    )
    context_aggregator = llm.create_context_aggregator(context)
    # rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

    pipeline = Pipeline([
        ws_transport.input(),
        context_aggregator.user(),
        # rtvi,
        llm,
        ws_transport.output(),
        context_aggregator.assistant(),
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        # observers=[RTVIObserver(rtvi)],
    )

    # @rtvi.event_handler("on_client_ready")
    # async def on_client_ready(rtvi):
    #     await rtvi.set_bot_ready()
    #     await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Genesys client connected")
        await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)


async def run_bot(websocket_client):
    """For Genesys AudioHook — connects via /genesys-ws (or whichever route you use)"""

    genesys_serializer = GenesysAudioHookSerializer()

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=genesys_serializer,
        ),
    )

    TODAY_DATE = "2025-12-12"
    session_properties = SessionProperties(
        input_audio_transcription=InputAudioTranscription(model="whisper-1"),
        tools=tools_list,
        instructions=_build_system_prompt(TODAY_DATE),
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

    # Transfer handler — needs websocket + serializer to send disconnect message
    llm.register_function(
        "transfer_to_agent",
        make_transfer_to_agent_handler(websocket_client, genesys_serializer),
    )

    context = OpenAILLMContext(
        [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
        tools,
    )
    context_aggregator = llm.create_context_aggregator(context)

    pipeline = Pipeline([
        ws_transport.input(),
        context_aggregator.user(),
        llm,
        ws_transport.output(),
        context_aggregator.assistant(),
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
    )

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Genesys client connected")
        await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Genesys client disconnected")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)