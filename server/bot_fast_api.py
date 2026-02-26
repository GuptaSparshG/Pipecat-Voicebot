######## This works With Logging and Pay Load Dump ######

# import asyncio
# import json
# import os
# import sys
# import uuid
# import requests
# import traceback
# from datetime import datetime

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.frames.frames import Frame, LLMRunFrame, MetricsFrame
# from pipecat.metrics.metrics import (
#     LLMUsageMetricsData,
#     ProcessingMetricsData,
#     TTFBMetricsData,
#     TTSUsageMetricsData,
# )
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
# from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
# from pipecat.processors.transcript_processor import TranscriptProcessor
# from pipecat.serializers.genesys import GenesysAudioHookSerializer
# from pipecat.services.llm_service import FunctionCallParams
# # from pipecat.services.openai_realtime_beta import (
# #     AzureRealtimeBetaLLMService,
# #     InputAudioTranscription,
# #     SessionProperties,
# # )

# from pipecat.services.openai_realtime_beta import (
#     AzureRealtimeBetaLLMService,
#     InputAudioTranscription,
#     InputAudioNoiseReduction,
#     SessionProperties,
#     TurnDetection,
# )

# from pipecat.serializers.protobuf import ProtobufFrameSerializer
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# from metrics_tracker import TurnTracker
# from logs_payload import dump_session_logs

# load_dotenv(override=True)
# logger.remove(0)
# logger.add(sys.stderr, level="DEBUG")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")

# TODAY_DATE = datetime.now().strftime("%Y-%m-%d")
# BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# ########################
# # FILE LOADERS
# ########################
# def load_system_prompt() -> str:
#     path = os.path.join(BASE_DIR, "system_prompt.txt")
#     with open(path, "r", encoding="utf-8") as f:
#         prompt = f.read()
#     return prompt.replace("{{TODAY_DATE}}", TODAY_DATE)


# def load_tool_schema() -> list:
#     path = os.path.join(BASE_DIR, "tool_schema.txt")
#     with open(path, "r", encoding="utf-8") as f:
#         return json.load(f)


# def load_tool_definitions() -> dict:
#     path = os.path.join(BASE_DIR, "tool_definitions.txt")
#     with open(path, "r", encoding="utf-8") as f:
#         return json.load(f)


# ########################
# # DYNAMIC TOOL HANDLER BUILDER
# ########################
# def build_tool_handler(tool_name: str, tool_def: dict):
#     tool_type = tool_def.get("type", "")
#     method = tool_def.get("method", "GET").upper()
#     url = tool_def.get("url", "")
#     headers = tool_def.get("headers", {})
#     params_map = tool_def.get("params_map", {})
#     body_map = tool_def.get("body_map", {})

#     if tool_type == "transfer":
#         return None

#     async def handler(params: FunctionCallParams):
#         try:
#             logger.info(f"Calling {tool_name} with args: {params.arguments}")
#             if method == "GET":
#                 query_params = {api_key: params.arguments.get(arg_key, "") for arg_key, api_key in params_map.items()}
#                 resp = requests.get(url, headers=headers, params=query_params, timeout=10)
#             else:
#                 body = {api_key: params.arguments.get(arg_key, "") for arg_key, api_key in body_map.items()}
#                 resp = requests.post(url, headers=headers, json=body, timeout=10)
#             logger.info(f"{tool_name} response: {resp.status_code}")
#             try:
#                 await params.result_callback(resp.json())
#             except Exception:
#                 await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#         except Exception as e:
#             logger.error(f"{tool_name} error: {e}\n{traceback.format_exc()}")
#             await params.result_callback({"error": str(e)})

#     return handler


# def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
#     async def transfer_to_agent(params: FunctionCallParams):
#         reason = params.arguments.get("reason", "Customer requested a human agent")
#         logger.info(f"[transfer_to_agent] reason='{reason}'")
#         await params.result_callback({"status": "transfer_initiated", "reason": reason})
#         await asyncio.sleep(6)
#         disconnect_msg = serializer.create_disconnect_message(reason="completed", action="transfer", info=reason)
#         try:
#             await websocket_client.send_text(json.dumps(disconnect_msg))
#         except Exception as e:
#             logger.error(f"[transfer_to_agent] Failed: {e}")

#     return transfer_to_agent


# def build_uui_hex(data: dict, protocol_discriminator: str = "00") -> str:
#     json_payload = json.dumps(data, separators=(",", ":"))
#     return f"{protocol_discriminator}{json_payload.encode('utf-8').hex()}"


# ########################
# # TOOL CALL WRAPPER (for metrics capture)
# ########################
# def wrap_tool(handler, name: str, tracker: TurnTracker):
#     async def wrapped(params: FunctionCallParams):
#         original_cb = params.result_callback

#         async def capturing_cb(result):
#             tracker.record_tool_call(name, params.arguments, result)
#             await original_cb(result)

#         params.result_callback = capturing_cb
#         await handler(params)

#     return wrapped


# ########################
# # BUILD TOOLS SCHEMA FROM FILE
# ########################
# def build_tools_schema(tool_schema_list: list) -> ToolsSchema:
#     standard_tools = []
#     for t in tool_schema_list:
#         props = t.get("parameters", {}).get("properties", {})
#         required = t.get("parameters", {}).get("required", [])
#         standard_tools.append(FunctionSchema(name=t["name"], description=t.get("description", ""), properties=props, required=required))
#     return ToolsSchema(standard_tools=standard_tools)


# ########################
# # METRICS FRAME PROCESSOR — sits in the pipeline, captures MetricsFrame data
# ########################
# class MetricsCollector(FrameProcessor):
#     """
#     Custom FrameProcessor that intercepts MetricsFrame flowing through the pipeline.
#     Uses Pipecat's documented approach:
#       - TTFBMetricsData: time to first byte per processor
#       - ProcessingMetricsData: processing duration per processor
#       - LLMUsageMetricsData: prompt/completion tokens
#       - TTSUsageMetricsData: characters processed
#     """

#     def __init__(self, turn_tracker: TurnTracker, **kwargs):
#         super().__init__(**kwargs)
#         self._tracker = turn_tracker

#     async def process_frame(self, frame: Frame, direction: FrameDirection):
#         await super().process_frame(frame, direction)

#         if isinstance(frame, MetricsFrame):
#             for d in frame.data:
#                 if isinstance(d, TTFBMetricsData):
#                     logger.debug(f"📊 TTFB: {d.processor} = {d.value:.3f}s")
#                     self._tracker.record_ttfb(d.processor, d.value)

#                 elif isinstance(d, ProcessingMetricsData):
#                     logger.debug(f"📊 Processing: {d.processor} = {d.value:.3f}s")
#                     self._tracker.record_processing(d.processor, d.value)

#                 elif isinstance(d, LLMUsageMetricsData):
#                     tokens = d.value
#                     logger.debug(f"📊 LLM usage: prompt={tokens.prompt_tokens}, completion={tokens.completion_tokens}")
#                     self._tracker.record_llm_usage(
#                         prompt_tokens=tokens.prompt_tokens,
#                         completion_tokens=tokens.completion_tokens,
#                     )

#                 elif isinstance(d, TTSUsageMetricsData):
#                     logger.debug(f"📊 TTS usage: {d.value} characters")

#         # IMPORTANT: always forward the frame so the rest of the pipeline works
#         await self.push_frame(frame, direction)


# ########################
# # BOT ENTRYPOINTS
# ########################

# async def run_bot_rtvi(websocket_client):
#     """For the pipecat web client (RTVI + Protobuf)"""

#     session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     system_prompt = load_system_prompt()
#     tools_list = load_tool_schema()
#     tool_defs = load_tool_definitions()
#     tools = build_tools_schema(tools_list)

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=ProtobufFrameSerializer(),
#         ),
#     )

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

#     # Register wrapped tool handlers
#     for tool_name, tool_def in tool_defs.items():
#         if tool_def.get("type") == "transfer":
#             continue
#         handler = build_tool_handler(tool_name, tool_def)
#         if handler:
#             llm.register_function(tool_name, wrap_tool(handler, tool_name, turn_tracker))

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)

#     # TranscriptProcessor — captures user & assistant text via Pipecat's built-in mechanism
#     transcript = TranscriptProcessor()

#     # MetricsCollector — captures TTFB, processing time, token usage from MetricsFrame
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     pipeline = Pipeline([
#         ws_transport.input(),
#         context_aggregator.user(),
#         llm,
#         metrics_collector,          # ← captures MetricsFrame after LLM
#         transcript.user(),          # ← captures user transcription (LLM pushes TranscriptionFrames downstream)
#         ws_transport.output(),
#         transcript.assistant(),     # ← captures assistant text after output
#         context_aggregator.assistant(),
#     ])

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#     )

#     # TranscriptProcessor event — fires for each user or assistant message
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Client connected")
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Client disconnected — dumping session logs")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot(websocket_client):
#     """For Genesys AudioHook"""

#     session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     system_prompt = load_system_prompt()
#     tools_list = load_tool_schema()
#     tool_defs = load_tool_definitions()
#     tools = build_tools_schema(tools_list)

#     genesys_serializer = GenesysAudioHookSerializer()

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=genesys_serializer,
#         ),
#     )

#     session_properties = SessionProperties(
#         input_audio_transcription=InputAudioTranscription(model="whisper-1"),
#         tools=tools_list,
#         instructions=system_prompt,
#     )

#     # llm = AzureRealtimeBetaLLMService(
#     #     api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#     #     base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#     #     session_properties=session_properties,
#     #     start_audio_paused=False,
#     # )

#     turn_detection = TurnDetection(
#         type="server_vad",
#         threshold=0.9,
#         prefix_padding_ms=300,
#         silence_duration_ms=500,
#         create_response=True,
#         interrupt_response=True,
#     )

#     llm = AzureRealtimeBetaLLMService(
#         turn_detection=turn_detection,
#         input_audio_noise_reduction=InputAudioNoiseReduction(type="near_field"),
#         api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#         base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#         voice=os.getenv("model_voice", "coral"),
#         session_properties=session_properties,
#         start_audio_paused=False,
#         temperature=0.8,
#     )



#     # Register wrapped tool handlers
#     for tool_name, tool_def in tool_defs.items():
#         if tool_def.get("type") == "transfer":
#             handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer)
#         else:
#             handler = build_tool_handler(tool_name, tool_def)
#         if handler:
#             llm.register_function(tool_name, wrap_tool(handler, tool_name, turn_tracker))

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)

#     # TranscriptProcessor — captures user & assistant text
#     transcript = TranscriptProcessor()

#     # MetricsCollector — captures TTFB, processing time, token usage
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     pipeline = Pipeline([
#         ws_transport.input(),
#         context_aggregator.user(),
#         llm,
#         metrics_collector,          # ← captures MetricsFrame after LLM
#         transcript.user(),          # ← captures user transcription
#         ws_transport.output(),
#         transcript.assistant(),     # ← captures assistant text after output
#         context_aggregator.assistant(),
#     ])

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#     )

#     # TranscriptProcessor event — fires for each user or assistant message
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Genesys client connected")
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Genesys client disconnected — dumping session logs")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no="",
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 org_id="",
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)



########### S3 Audio  Upload + Logs  Payload ###########

# import asyncio
# import json
# import os
# import sys
# import uuid
# import requests
# import traceback
# from datetime import datetime

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.frames.frames import Frame, LLMRunFrame, MetricsFrame
# from pipecat.metrics.metrics import (
#     LLMUsageMetricsData,
#     ProcessingMetricsData,
#     TTFBMetricsData,
#     TTSUsageMetricsData,
# )
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
# from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
# from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
# from pipecat.processors.transcript_processor import TranscriptProcessor
# from pipecat.serializers.genesys import GenesysAudioHookSerializer
# from pipecat.services.llm_service import FunctionCallParams

# from pipecat.services.openai_realtime_beta import (
#     AzureRealtimeBetaLLMService,
#     InputAudioTranscription,
#     InputAudioNoiseReduction,
#     SessionProperties,
#     TurnDetection,
# )

# from pipecat.serializers.protobuf import ProtobufFrameSerializer
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# from metrics_tracker import TurnTracker
# from logs_payload import dump_session_logs
# from audio_upload_util import AudioUploader

# load_dotenv(override=True)
# logger.remove(0)
# logger.add(sys.stderr, level="DEBUG")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")

# TODAY_DATE = datetime.now().strftime("%Y-%m-%d")
# BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # S3 audio buffer size — 5MB matches S3 minimum multipart chunk size
# AUDIO_BUFFER_SIZE = 5 * 1024 * 1024
# # S3 key prefix for audio recordings
# S3_KEY_PREFIX = os.getenv("S3_KEY_PREFIX", "conversations")


# ########################
# # FILE LOADERS
# ########################
# def load_system_prompt() -> str:
#     path = os.path.join(BASE_DIR, "system_prompt.txt")
#     with open(path, "r", encoding="utf-8") as f:
#         prompt = f.read()
#     return prompt.replace("{{TODAY_DATE}}", TODAY_DATE)


# def load_tool_schema() -> list:
#     path = os.path.join(BASE_DIR, "tool_schema.txt")
#     with open(path, "r", encoding="utf-8") as f:
#         return json.load(f)


# def load_tool_definitions() -> dict:
#     path = os.path.join(BASE_DIR, "tool_definitions.txt")
#     with open(path, "r", encoding="utf-8") as f:
#         return json.load(f)


# ########################
# # DYNAMIC TOOL HANDLER BUILDER
# ########################
# def build_tool_handler(tool_name: str, tool_def: dict):
#     tool_type = tool_def.get("type", "")
#     method = tool_def.get("method", "GET").upper()
#     url = tool_def.get("url", "")
#     headers = tool_def.get("headers", {})
#     params_map = tool_def.get("params_map", {})
#     body_map = tool_def.get("body_map", {})

#     if tool_type == "transfer":
#         return None

#     async def handler(params: FunctionCallParams):
#         try:
#             logger.info(f"Calling {tool_name} with args: {params.arguments}")
#             if method == "GET":
#                 query_params = {api_key: params.arguments.get(arg_key, "") for arg_key, api_key in params_map.items()}
#                 resp = requests.get(url, headers=headers, params=query_params, timeout=10)
#             else:
#                 body = {api_key: params.arguments.get(arg_key, "") for arg_key, api_key in body_map.items()}
#                 resp = requests.post(url, headers=headers, json=body, timeout=10)
#             logger.info(f"{tool_name} response: {resp.status_code}")
#             try:
#                 await params.result_callback(resp.json())
#             except Exception:
#                 await params.result_callback({"status_code": resp.status_code, "text": resp.text})
#         except Exception as e:
#             logger.error(f"{tool_name} error: {e}\n{traceback.format_exc()}")
#             await params.result_callback({"error": str(e)})

#     return handler


# def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
#     async def transfer_to_agent(params: FunctionCallParams):
#         reason = params.arguments.get("reason", "Customer requested a human agent")
#         logger.info(f"[transfer_to_agent] reason='{reason}'")
#         await params.result_callback({"status": "transfer_initiated", "reason": reason})
#         await asyncio.sleep(6)
#         disconnect_msg = serializer.create_disconnect_message(reason="completed", action="transfer", info=reason)
#         try:
#             await websocket_client.send_text(json.dumps(disconnect_msg))
#         except Exception as e:
#             logger.error(f"[transfer_to_agent] Failed: {e}")

#     return transfer_to_agent


# def build_uui_hex(data: dict, protocol_discriminator: str = "00") -> str:
#     json_payload = json.dumps(data, separators=(",", ":"))
#     return f"{protocol_discriminator}{json_payload.encode('utf-8').hex()}"


# ########################
# # TOOL CALL WRAPPER (for metrics capture)
# ########################
# def wrap_tool(handler, name: str, tracker: TurnTracker):
#     async def wrapped(params: FunctionCallParams):
#         original_cb = params.result_callback

#         async def capturing_cb(result):
#             tracker.record_tool_call(name, params.arguments, result)
#             await original_cb(result)

#         params.result_callback = capturing_cb
#         await handler(params)

#     return wrapped


# ########################
# # BUILD TOOLS SCHEMA FROM FILE
# ########################
# def build_tools_schema(tool_schema_list: list) -> ToolsSchema:
#     standard_tools = []
#     for t in tool_schema_list:
#         props = t.get("parameters", {}).get("properties", {})
#         required = t.get("parameters", {}).get("required", [])
#         standard_tools.append(FunctionSchema(name=t["name"], description=t.get("description", ""), properties=props, required=required))
#     return ToolsSchema(standard_tools=standard_tools)


# ########################
# # METRICS FRAME PROCESSOR
# ########################
# class MetricsCollector(FrameProcessor):
#     def __init__(self, turn_tracker: TurnTracker, **kwargs):
#         super().__init__(**kwargs)
#         self._tracker = turn_tracker

#     async def process_frame(self, frame: Frame, direction: FrameDirection):
#         await super().process_frame(frame, direction)

#         if isinstance(frame, MetricsFrame):
#             for d in frame.data:
#                 if isinstance(d, TTFBMetricsData):
#                     logger.debug(f"📊 TTFB: {d.processor} = {d.value:.3f}s")
#                     self._tracker.record_ttfb(d.processor, d.value)
#                 elif isinstance(d, ProcessingMetricsData):
#                     logger.debug(f"📊 Processing: {d.processor} = {d.value:.3f}s")
#                     self._tracker.record_processing(d.processor, d.value)
#                 elif isinstance(d, LLMUsageMetricsData):
#                     tokens = d.value
#                     logger.debug(f"📊 LLM usage: prompt={tokens.prompt_tokens}, completion={tokens.completion_tokens}")
#                     self._tracker.record_llm_usage(
#                         prompt_tokens=tokens.prompt_tokens,
#                         completion_tokens=tokens.completion_tokens,
#                     )
#                 elif isinstance(d, TTSUsageMetricsData):
#                     logger.debug(f"📊 TTS usage: {d.value} characters")

#         await self.push_frame(frame, direction)


# ########################
# # BOT ENTRYPOINTS
# ########################

# async def run_bot_rtvi(websocket_client):
#     """For the pipecat web client (RTVI + Protobuf)"""

#     session_id = str(uuid.uuid4())[:12]
#     conversation_id = str(uuid.uuid4())
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     system_prompt = load_system_prompt()
#     tools_list = load_tool_schema()
#     tool_defs = load_tool_definitions()
#     tools = build_tools_schema(tools_list)

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=ProtobufFrameSerializer(),
#         ),
#     )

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

#     # Register wrapped tool handlers
#     for tool_name, tool_def in tool_defs.items():
#         if tool_def.get("type") == "transfer":
#             continue
#         handler = build_tool_handler(tool_name, tool_def)
#         if handler:
#             llm.register_function(tool_name, wrap_tool(handler, tool_name, turn_tracker))

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(conversation_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     pipeline = Pipeline([
#         ws_transport.input(),
#         context_aggregator.user(),
#         llm,
#         metrics_collector,
#         transcript.user(),
#         ws_transport.output(),
#         audio_buffer,               # ← captures merged audio after transport output
#         transcript.assistant(),
#         context_aggregator.assistant(),
#     ])

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#     )

#     # ── Audio buffer event handler (merged audio only) ──
#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         logger.info(f"on_audio_data fired — {len(audio)} bytes")
#         await audio_uploader.upload_audio_wav_to_s3(audio, sample_rate, num_channels)

#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Client connected")
#         await audio_buffer.start_recording()
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Client disconnected — finalizing audio upload & dumping session logs")
#         try:
#             await audio_uploader.finalize_upload()
#             logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{conversation_id}/")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot(websocket_client):
#     """For Genesys AudioHook"""

#     session_id = str(uuid.uuid4())[:12]
#     conversation_id = str(uuid.uuid4())
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     system_prompt = load_system_prompt()
#     tools_list = load_tool_schema()
#     tool_defs = load_tool_definitions()
#     tools = build_tools_schema(tools_list)

#     genesys_serializer = GenesysAudioHookSerializer()

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=genesys_serializer,
#         ),
#     )

#     session_properties = SessionProperties(
#         input_audio_transcription=InputAudioTranscription(model="whisper-1"),
#         tools=tools_list,
#         instructions=system_prompt,
#     )

#     # llm = AzureRealtimeBetaLLMService(
#     #     api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#     #     base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#     #     session_properties=session_properties,
#     #     start_audio_paused=False,
#     # )

#     turn_detection = TurnDetection(
#         type="server_vad",
#         threshold=0.9,
#         prefix_padding_ms=300,
#         silence_duration_ms=500,
#         create_response=True,
#         interrupt_response=True,
#     )

#     llm = AzureRealtimeBetaLLMService(
#         turn_detection=turn_detection,
#         input_audio_noise_reduction=InputAudioNoiseReduction(type="near_field"),
#         api_key=os.getenv("AZURE_REALTIME_API_KEY"),
#         base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
#         voice=os.getenv("model_voice", "coral"),
#         session_properties=session_properties,
#         start_audio_paused=False,
#         temperature=0.8,
#     )

#     # Register wrapped tool handlers
#     for tool_name, tool_def in tool_defs.items():
#         if tool_def.get("type") == "transfer":
#             handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer)
#         else:
#             handler = build_tool_handler(tool_name, tool_def)
#         if handler:
#             llm.register_function(tool_name, wrap_tool(handler, tool_name, turn_tracker))

#     context = OpenAILLMContext(
#         [{"role": "user", "content": "Say नमस्ते and introduce yourself as IndiGo Airlines Voice Assistant"}],
#         tools,
#     )
#     context_aggregator = llm.create_context_aggregator(context)

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(conversation_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     pipeline = Pipeline([
#         ws_transport.input(),
#         context_aggregator.user(),
#         llm,
#         metrics_collector,
#         transcript.user(),
#         ws_transport.output(),
#         audio_buffer,               # ← captures merged audio after transport output
#         transcript.assistant(),
#         context_aggregator.assistant(),
#     ])

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#     )

#     # ── Audio buffer event handler (merged audio only) ──
#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         logger.info(f"on_audio_data fired — {len(audio)} bytes")
#         await audio_uploader.upload_audio_wav_to_s3(audio, sample_rate, num_channels)

#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Genesys client connected")
#         await audio_buffer.start_recording()
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Genesys client disconnected — finalizing audio upload & dumping session logs")
#         try:
#             await audio_uploader.finalize_upload()
#             logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{conversation_id}/")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no="",
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 org_id="",
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


#########

import asyncio
import json
import os
import sys
import uuid
import requests
import traceback
from datetime import datetime

from dotenv import load_dotenv
from loguru import logger

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import Frame, LLMRunFrame, MetricsFrame
from pipecat.metrics.metrics import (
    LLMUsageMetricsData,
    ProcessingMetricsData,
    TTFBMetricsData,
    TTSUsageMetricsData,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.transcript_processor import TranscriptProcessor
from pipecat.serializers.genesys import GenesysAudioHookSerializer
from pipecat.services.llm_service import FunctionCallParams

from pipecat.services.openai_realtime_beta import (
    AzureRealtimeBetaLLMService,
    InputAudioTranscription,
    InputAudioNoiseReduction,
    SessionProperties,
    TurnDetection,
)

from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

from metrics_tracker import TurnTracker
from logs_payload import dump_session_logs
from audio_upload_util import AudioUploader

from pipecat_config import (
    ConvIntent,
    HUMAN_TRANSFER_TOOL_SCHEMA,
    load_config_from_redis,
    build_pipecat_tools_from_redis,
    build_redis_tool_handler,
    sanitize_tool_name,
)

load_dotenv(override=True)
logger.remove(0)
logger.add(sys.stderr, level="DEBUG")

for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
    if not os.getenv(var):
        raise EnvironmentError(f"Environment variable {var} not set!")

TODAY_DATE = datetime.now().strftime("%Y-%m-%d")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# S3 audio buffer size — 5MB matches S3 minimum multipart chunk size
AUDIO_BUFFER_SIZE = 5 * 1024 * 1024
# S3 key prefix for audio recordings (picked from .env)
S3_KEY_PREFIX = os.getenv("S3_KEY_PREFIX", "conversations")


########################
# FILE LOADERS
########################
def load_system_prompt() -> str:
    path = os.path.join(BASE_DIR, "system_prompt.txt")
    with open(path, "r", encoding="utf-8") as f:
        prompt = f.read()
    return prompt.replace("{{TODAY_DATE}}", TODAY_DATE)


def load_tool_schema() -> list:
    path = os.path.join(BASE_DIR, "tool_schema.txt")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_tool_definitions() -> dict:
    path = os.path.join(BASE_DIR, "tool_definitions.txt")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


########################
# DYNAMIC TOOL HANDLER BUILDER  (file-based fallback, kept for reference)
########################
def build_tool_handler(tool_name: str, tool_def: dict):
    tool_type = tool_def.get("type", "")
    method = tool_def.get("method", "GET").upper()
    url = tool_def.get("url", "")
    headers = tool_def.get("headers", {})
    params_map = tool_def.get("params_map", {})
    body_map = tool_def.get("body_map", {})

    if tool_type == "transfer":
        return None

    async def handler(params: FunctionCallParams):
        try:
            logger.info(f"Calling {tool_name} with args: {params.arguments}")
            if method == "GET":
                query_params = {api_key: params.arguments.get(arg_key, "") for arg_key, api_key in params_map.items()}
                resp = requests.get(url, headers=headers, params=query_params, timeout=10)
            else:
                body = {api_key: params.arguments.get(arg_key, "") for arg_key, api_key in body_map.items()}
                resp = requests.post(url, headers=headers, json=body, timeout=10)
            logger.info(f"{tool_name} response: {resp.status_code}")
            try:
                await params.result_callback(resp.json())
            except Exception:
                await params.result_callback({"status_code": resp.status_code, "text": resp.text})
        except Exception as e:
            logger.error(f"{tool_name} error: {e}\n{traceback.format_exc()}")
            await params.result_callback({"error": str(e)})

    return handler


########### This function make transfer without sending Intent #############

# def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
#     async def transfer_to_agent(params: FunctionCallParams):
#         reason = params.arguments.get("reason", "Customer requested a human agent")
#         logger.info(f"[transfer_to_agent] reason='{reason}'")
#         await params.result_callback({"status": "transfer_initiated", "reason": reason})
#         await asyncio.sleep(6)
#         disconnect_msg = serializer.create_disconnect_message(reason="completed", action="transfer", info=reason)
#         try:
#             await websocket_client.send_text(json.dumps(disconnect_msg))
#         except Exception as e:
#             logger.error(f"[transfer_to_agent] Failed: {e}")

#     return transfer_to_agent



############# MAKE Transfer while sending Intent ################

def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
    async def transfer_to_agent(params: FunctionCallParams):
        reason = params.arguments.get("reason", "Customer requested a human agent")
        intent = params.arguments.get("intent", ConvIntent.FlightStatus.value)

        # Validate intent against the enum; fall back to FlightStatus if unknown
        valid_intents = {e.value for e in ConvIntent}
        if intent not in valid_intents:
            logger.warning(f"[transfer_to_agent] Unknown intent '{intent}', defaulting to FlightStatus")
            intent = ConvIntent.FlightStatus.value

        logger.info(f"[transfer_to_agent] reason='{reason}', intent='{intent}'")

        # Let the bot speak the farewell message first
        await params.result_callback({"status": "transfer_initiated", "reason": reason})
        await asyncio.sleep(6)

        # Set output variables — Genesys Architect flow reads these
        output_vars = {
            "convIntent": intent,
            "transferReason": reason,
        }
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

    return transfer_to_agent

#######################################################################


def build_uui_hex(data: dict, protocol_discriminator: str = "00") -> str:
    json_payload = json.dumps(data, separators=(",", ":"))
    return f"{protocol_discriminator}{json_payload.encode('utf-8').hex()}"


########################
# TOOL CALL WRAPPER (for metrics capture)
########################
def wrap_tool(handler, name: str, tracker: TurnTracker):
    async def wrapped(params: FunctionCallParams):
        original_cb = params.result_callback

        async def capturing_cb(result):
            tracker.record_tool_call(name, params.arguments, result)
            await original_cb(result)

        params.result_callback = capturing_cb
        await handler(params)

    return wrapped


########################
# BUILD TOOLS SCHEMA FROM FILE
########################
def build_tools_schema(tool_schema_list: list) -> ToolsSchema:
    standard_tools = []
    for t in tool_schema_list:
        props = t.get("parameters", {}).get("properties", {})
        required = t.get("parameters", {}).get("required", [])
        standard_tools.append(FunctionSchema(name=t["name"], description=t.get("description", ""), properties=props, required=required))
    return ToolsSchema(standard_tools=standard_tools)


########################
# METRICS FRAME PROCESSOR
########################
class MetricsCollector(FrameProcessor):
    def __init__(self, turn_tracker: TurnTracker, **kwargs):
        super().__init__(**kwargs)
        self._tracker = turn_tracker

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, MetricsFrame):
            for d in frame.data:
                if isinstance(d, TTFBMetricsData):
                    logger.debug(f"📊 TTFB: {d.processor} = {d.value:.3f}s")
                    self._tracker.record_ttfb(d.processor, d.value)
                elif isinstance(d, ProcessingMetricsData):
                    logger.debug(f"📊 Processing: {d.processor} = {d.value:.3f}s")
                    self._tracker.record_processing(d.processor, d.value)
                elif isinstance(d, LLMUsageMetricsData):
                    tokens = d.value
                    logger.debug(f"📊 LLM usage: prompt={tokens.prompt_tokens}, completion={tokens.completion_tokens}")
                    self._tracker.record_llm_usage(
                        prompt_tokens=tokens.prompt_tokens,
                        completion_tokens=tokens.completion_tokens,
                    )
                elif isinstance(d, TTSUsageMetricsData):
                    logger.debug(f"📊 TTS usage: {d.value} characters")

        await self.push_frame(frame, direction)


########################
# BOT ENTRYPOINTS
########################

async def run_bot_rtvi(websocket_client, mobile_number: str = ""):
    """For the pipecat web client (RTVI + Protobuf)

    Args:
        websocket_client: The WebSocket connection from the client
        mobile_number: Optional mobile number from the client for tracking
    """

    session_id = str(uuid.uuid4())[:12]
    start_time = datetime.now()
    turn_tracker = TurnTracker()

    if mobile_number:
        logger.info(f"Session {session_id} started for mobile: {mobile_number}")

    # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
    system_prompt, greeting_message, redis_tools = load_config_from_redis()

    print(f"Loaded system prompt: {system_prompt[:100]}...")

    tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
    tools = ToolsSchema(standard_tools=function_schemas)

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=ProtobufFrameSerializer(),
        ),
    )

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

    # Register Redis tool handlers
    for tool_name, tool_config in redis_tools.items():
        s_name = sanitize_tool_name(tool_name)
        handler = build_redis_tool_handler(tool_name, tool_config)
        llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))

    initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
    context = OpenAILLMContext(
        [{"role": "user", "content": initial_message}],
        tools,
    )
    context_aggregator = llm.create_context_aggregator(context)

    transcript = TranscriptProcessor()
    metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

    # ── Audio recording setup ──
    audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
    audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

    pipeline = Pipeline([
        ws_transport.input(),
        context_aggregator.user(),
        llm,
        metrics_collector,
        transcript.user(),
        ws_transport.output(),
        audio_buffer,
        transcript.assistant(),
        context_aggregator.assistant(),
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
    )

    @audio_buffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        logger.info(f"on_audio_data fired — {len(audio)} bytes")
        await audio_uploader.upload_audio_wav_to_s3(audio, sample_rate, num_channels)

    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        for msg in frame.messages:
            if msg.role == "user":
                turn_tracker.record_user_transcription(msg.content)
            elif msg.role == "assistant":
                turn_tracker.record_assistant_response(msg.content)

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        await audio_buffer.start_recording()
        await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected — finalizing audio upload & dumping session logs")
        try:
            await audio_uploader.finalize_upload()
            logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
        except Exception:
            logger.exception("Failed to finalize audio upload")
        try:
            result = dump_session_logs(
                turn_tracker=turn_tracker,
                session_id=session_id,
                start_time=start_time,
                end_time=datetime.now(),
                phone_no=mobile_number,
            )
            logger.info(f"📊 Session log result: {result}")
        except Exception:
            logger.exception("Failed to dump session logs")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)


async def run_bot(websocket_client, phone_number: str = ""):
    """For Genesys AudioHook

    Args:
        websocket_client: The WebSocket connection from Genesys
        phone_number: Optional phone number from URL path parameter or query string for tracking
    """

    session_id = str(uuid.uuid4())[:12]
    start_time = datetime.now()
    turn_tracker = TurnTracker()

    if phone_number:
        logger.info(f"Session {session_id} started for phone: {phone_number}")

    # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
    system_prompt, greeting_message, redis_tools = load_config_from_redis()

    # Build tool schemas from Redis tools
    tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)

    # Add human transfer tool schema (file-based, not Redis)
    tools_list.append(HUMAN_TRANSFER_TOOL_SCHEMA)
    function_schemas.append(FunctionSchema(
        name=HUMAN_TRANSFER_TOOL_SCHEMA["name"],
        description=HUMAN_TRANSFER_TOOL_SCHEMA["description"],
        properties=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["properties"],
        required=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["required"],
    ))
    tools = ToolsSchema(standard_tools=function_schemas)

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

    session_properties = SessionProperties(
        input_audio_transcription=InputAudioTranscription(model="whisper-1"),
        tools=tools_list,
        instructions=system_prompt,
    )

    turn_detection = TurnDetection(
        type="server_vad",
        threshold=0.9,
        prefix_padding_ms=300,
        silence_duration_ms=500,
        create_response=True,
        interrupt_response=True,
    )

    llm = AzureRealtimeBetaLLMService(
        turn_detection=turn_detection,
        input_audio_noise_reduction=InputAudioNoiseReduction(type="near_field"),
        api_key=os.getenv("AZURE_REALTIME_API_KEY"),
        base_url=os.getenv("AZURE_REALTIME_BASE_URL"),
        voice=os.getenv("model_voice", "coral"),
        session_properties=session_properties,
        start_audio_paused=False,
        temperature=0.8,
    )

    # Register Redis tool handlers
    for tool_name, tool_config in redis_tools.items():
        s_name = sanitize_tool_name(tool_name)
        handler = build_redis_tool_handler(tool_name, tool_config)
        llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))

    # Register human transfer handler (file-based, not Redis)
    transfer_handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer)
    llm.register_function("transfer_to_agent", wrap_tool(transfer_handler, "transfer_to_agent", turn_tracker))

    initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
    context = OpenAILLMContext(
        [{"role": "user", "content": initial_message}],
        tools,
    )
    context_aggregator = llm.create_context_aggregator(context)

    transcript = TranscriptProcessor()
    metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

    # ── Audio recording setup ──
    audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
    audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

    pipeline = Pipeline([
        ws_transport.input(),
        context_aggregator.user(),
        llm,
        metrics_collector,
        transcript.user(),
        ws_transport.output(),
        audio_buffer,
        transcript.assistant(),
        context_aggregator.assistant(),
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
    )

    @audio_buffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        duration_secs = len(audio) / (sample_rate * num_channels * 2)
        logger.info(
            f"on_audio_data — {len(audio)} bytes, "
            f"sample_rate={sample_rate}, channels={num_channels}, "
            f"duration={duration_secs:.2f}s"
        )
        await audio_uploader.upload_audio_wav_to_s3(audio, sample_rate, num_channels)

    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        for msg in frame.messages:
            if msg.role == "user":
                turn_tracker.record_user_transcription(msg.content)
            elif msg.role == "assistant":
                turn_tracker.record_assistant_response(msg.content)

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Genesys client connected")
        await audio_buffer.start_recording()
        await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Genesys client disconnected — finalizing audio upload & dumping session logs")
        try:
            await audio_uploader.finalize_upload()
            logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
        except Exception:
            logger.exception("Failed to finalize audio upload")
        try:
            result = dump_session_logs(
                turn_tracker=turn_tracker,
                session_id=session_id,
                phone_no=phone_number,
                start_time=start_time,
                end_time=datetime.now(),
                org_id="",
            )
            logger.info(f"📊 Session log result: {result}")
        except Exception:
            logger.exception("Failed to dump session logs")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)