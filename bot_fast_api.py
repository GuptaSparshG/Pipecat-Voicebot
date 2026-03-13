####### This is the code working with the Genesys nad webCall redis-config-updated branch

# import asyncio
# import json
# import os
# import sys
# import uuid
# from datetime import datetime

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.frames.frames import LLMRunFrame
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
# from pipecat.processors.transcript_processor import TranscriptProcessor
# from pipecat.serializers.genesys import GenesysAudioHookSerializer
# from pipecat.services.llm_service import FunctionCallParams

# from pipecat.serializers.protobuf import ProtobufFrameSerializer
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# from metrics_tracker import TurnTracker
# from metrics_collector import MetricsCollector, wrap_tool
# from logs_payload import dump_session_logs
# from audio_upload_util import AudioUploader

# from pipecat_config import (
#     ConvIntent,
#     HUMAN_TRANSFER_TOOL_SCHEMA,
#     load_config_from_redis,
#     build_pipecat_tools_from_redis,
#     build_redis_tool_handler,
#     sanitize_tool_name,
# )
# from pipeline_factory import build_pipeline_from_config

# load_dotenv(override=True)
# logger.remove(0)
# logger.add(sys.stderr, level="DEBUG")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")

# # S3 audio buffer size — 5MB matches S3 minimum multipart chunk size
# AUDIO_BUFFER_SIZE = 5 * 1024 * 1024
# # S3 key prefix for audio recordings (picked from .env)
# S3_KEY_PREFIX = os.getenv("S3_KEY_PREFIX", "conversations")


# ############# MAKE Transfer while sending Intent ################

# def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
#     async def transfer_to_agent(params: FunctionCallParams):
#         reason = params.arguments.get("reason", "Customer requested a human agent")
#         intent = params.arguments.get("intent", ConvIntent.FlightStatus.value)

#         # Validate intent against the enum; fall back to FlightStatus if unknown
#         valid_intents = {e.value for e in ConvIntent}
#         if intent not in valid_intents:
#             logger.warning(f"[transfer_to_agent] Unknown intent '{intent}', defaulting to FlightStatus")
#             intent = ConvIntent.FlightStatus.value

#         logger.info(f"[transfer_to_agent] reason='{reason}', intent='{intent}'")

#         # Let the bot speak the farewell message first
#         await params.result_callback({"status": "transfer_initiated", "reason": reason})
#         await asyncio.sleep(6)

#         # Set output variables — Genesys Architect flow reads these
#         output_vars = {
#             "convIntent": intent,
#             "transferReason": reason,
#         }
#         serializer.set_output_variables(output_vars)

#         # Send disconnect with output_variables so Architect can route
#         disconnect_msg = serializer.create_disconnect_message(
#             reason="completed",
#             action="transfer",
#             output_variables=output_vars,
#             info=reason,
#         )
#         try:
#             await websocket_client.send_text(json.dumps(disconnect_msg))
#             logger.info(f"[transfer_to_agent] Disconnect sent with intent='{intent}'")
#         except Exception as e:
#             logger.error(f"[transfer_to_agent] Failed: {e}")

#     return transfer_to_agent

# #######################################################################


# ########################
# # BOT ENTRYPOINTS
# ########################

# async def run_bot_rtvi(websocket_client, mobile_number: str = ""):
#     """For the pipecat web client (RTVI + Protobuf)

#     Args:
#         websocket_client: The WebSocket connection from the client
#         mobile_number: Optional mobile number from the client for tracking
#     """

#     session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     if mobile_number:
#         logger.info(f"Session {session_id} started for mobile: {mobile_number}")

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config = load_config_from_redis()

#     logger.info(f"Loaded system prompt: {system_prompt[:100]}...")

#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools = ToolsSchema(standard_tools=function_schemas)

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=ProtobufFrameSerializer(),
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
#     pipeline, llm = build_pipeline_from_config(
#         config=full_config,
#         ws_transport=ws_transport,
#         system_prompt=system_prompt,
#         tools_list=tools_list,
#         tools_schema=tools,
#         initial_message=initial_message,
#         after_llm_processors=[metrics_collector, transcript.user()],
#         after_output_processors=[audio_buffer, transcript.assistant()],
#     )

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot_rtvi] Tools loaded from default file — no HTTP handlers registered")

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#         idle_timeout_secs=180,  # 3 minutes
#         cancel_on_idle_timeout=False  # Don't auto-cancel
#     )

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
#             logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 phone_no=mobile_number,
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot(websocket_client, phone_number: str = ""):
#     """For Genesys AudioHook

#     Args:
#         websocket_client: The WebSocket connection from Genesys
#         phone_number: Optional phone number from URL path parameter or query string for tracking
#     """

#     session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     if phone_number:
#         logger.info(f"Session {session_id} started for phone: {phone_number}")

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config = load_config_from_redis()

#     # Build tool schemas — Redis tools + human transfer (file-based)
#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools_list.append(HUMAN_TRANSFER_TOOL_SCHEMA)
#     function_schemas.append(FunctionSchema(
#         name=HUMAN_TRANSFER_TOOL_SCHEMA["name"],
#         description=HUMAN_TRANSFER_TOOL_SCHEMA["description"],
#         properties=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["properties"],
#         required=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["required"],
#     ))
#     tools = ToolsSchema(standard_tools=function_schemas)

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

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
#     pipeline, llm = build_pipeline_from_config(
#         config=full_config,
#         ws_transport=ws_transport,
#         system_prompt=system_prompt,
#         tools_list=tools_list,
#         tools_schema=tools,
#         initial_message=initial_message,
#         after_llm_processors=[metrics_collector, transcript.user()],
#         after_output_processors=[audio_buffer, transcript.assistant()],
#     )

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot] Tools loaded from default file — no HTTP handlers registered")

#         # Register human transfer handler (file-based — sends Genesys disconnect event)
#         transfer_handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer)
#         llm.register_function("transfer_to_agent", wrap_tool(transfer_handler, "transfer_to_agent", turn_tracker))

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#         idle_timeout_secs=180,  # 3 minutes
#         cancel_on_idle_timeout=False  # Don't auto-cancel
#     )

#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         duration_secs = len(audio) / (sample_rate * num_channels * 2)
#         logger.info(
#             f"on_audio_data — {len(audio)} bytes, "
#             f"sample_rate={sample_rate}, channels={num_channels}, "
#             f"duration={duration_secs:.2f}s"
#         )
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
#             logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no=phone_number,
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



###############

###### Adding Twilio Support in this #####

# import asyncio
# import json
# import os
# import sys
# import uuid
# from datetime import datetime

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.frames.frames import LLMRunFrame
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
# from pipecat.processors.transcript_processor import TranscriptProcessor
# from pipecat.serializers.genesys import GenesysAudioHookSerializer
# from pipecat.serializers.twilio import TwilioFrameSerializer
# from pipecat.services.llm_service import FunctionCallParams

# from pipecat.serializers.protobuf import ProtobufFrameSerializer
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# from metrics_tracker import TurnTracker
# from metrics_collector import MetricsCollector, wrap_tool
# from logs_payload import dump_session_logs
# from audio_upload_util import AudioUploader

# from pipecat_config import (
#     ConvIntent,
#     HUMAN_TRANSFER_TOOL_SCHEMA,
#     load_config_from_redis,
#     build_pipecat_tools_from_redis,
#     build_redis_tool_handler,
#     sanitize_tool_name,
# )
# from pipeline_factory import build_pipeline_from_config

# load_dotenv(override=True)
# logger.remove(0)
# logger.add(sys.stderr, level="DEBUG")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")

# # S3 audio buffer size — 5MB matches S3 minimum multipart chunk size
# AUDIO_BUFFER_SIZE = 5 * 1024 * 1024
# # S3 key prefix for audio recordings (picked from .env)
# S3_KEY_PREFIX = os.getenv("S3_KEY_PREFIX", "conversations")


# ############# MAKE Transfer while sending Intent ################

# def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
#     async def transfer_to_agent(params: FunctionCallParams):
#         reason = params.arguments.get("reason", "Customer requested a human agent")
#         intent = params.arguments.get("intent", ConvIntent.FlightStatus.value)

#         # Validate intent against the enum; fall back to FlightStatus if unknown
#         valid_intents = {e.value for e in ConvIntent}
#         if intent not in valid_intents:
#             logger.warning(f"[transfer_to_agent] Unknown intent '{intent}', defaulting to FlightStatus")
#             intent = ConvIntent.FlightStatus.value

#         logger.info(f"[transfer_to_agent] reason='{reason}', intent='{intent}'")

#         # Let the bot speak the farewell message first
#         await params.result_callback({"status": "transfer_initiated", "reason": reason})
#         await asyncio.sleep(6)

#         # Set output variables — Genesys Architect flow reads these
#         output_vars = {
#             "convIntent": intent,
#             "transferReason": reason,
#         }
#         serializer.set_output_variables(output_vars)

#         # Send disconnect with output_variables so Architect can route
#         disconnect_msg = serializer.create_disconnect_message(
#             reason="completed",
#             action="transfer",
#             output_variables=output_vars,
#             info=reason,
#         )
#         try:
#             await websocket_client.send_text(json.dumps(disconnect_msg))
#             logger.info(f"[transfer_to_agent] Disconnect sent with intent='{intent}'")
#         except Exception as e:
#             logger.error(f"[transfer_to_agent] Failed: {e}")

#     return transfer_to_agent

# #######################################################################


# ########################
# # BOT ENTRYPOINTS
# ########################

# async def run_bot_rtvi(websocket_client, mobile_number: str = "", session_id: str = "", organization_id: str = "", email: str = ""):
#     """For the pipecat web client (RTVI + Protobuf)

#     Args:
#         websocket_client: The WebSocket connection from the client
#         mobile_number: Optional mobile number from the client for tracking
#     """

#     # session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     if mobile_number:
#         logger.info(f"Session {session_id} started for mobile: {mobile_number} email: {email}")

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)


#     logger.info(f"Loaded system prompt: {system_prompt[:100]}...  voice={voice}")

#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools = ToolsSchema(standard_tools=function_schemas)

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=ProtobufFrameSerializer(),
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
#     pipeline, llm = build_pipeline_from_config(
#         config=full_config,
#         voice=voice,
#         ws_transport=ws_transport,
#         system_prompt=system_prompt,
#         tools_list=tools_list,
#         tools_schema=tools,
#         initial_message=initial_message,
#         after_llm_processors=[metrics_collector, transcript.user()],
#         after_output_processors=[audio_buffer, transcript.assistant()],
#     )

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot_rtvi] Tools loaded from default file — no HTTP handlers registered")

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#         idle_timeout_secs=180,  # 3 minutes
#         cancel_on_idle_timeout=False  # Don't auto-cancel
#     )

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
#             logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 phone_no=mobile_number,
#                 org_id=organization_id
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot_twilio(websocket_client, stream_sid: str = "", call_sid: str = "", phone_number: str = "", email: str = ""):
#     """For Twilio Media Streams

#     Args:
#         websocket_client: The WebSocket connection from Twilio
#         stream_sid: The Twilio Stream SID (from the 'start' event)
#         call_sid: The Twilio Call SID (needed for auto_hang_up)
#         phone_number: Optional caller phone number for tracking
#         email: The email address for Redis configuration
#     """

#     session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     logger.info(
#         f"[Twilio] Session {session_id} started | "
#         f"stream_sid={stream_sid} phone={phone_number}"
#     )

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)

#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools = ToolsSchema(standard_tools=function_schemas)

#     # ── Twilio serializer handles mulaw 8kHz ↔ PCM conversion ──
#     twilio_serializer = TwilioFrameSerializer(
#         stream_sid=stream_sid,
#         call_sid=call_sid,
#         account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
#         auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
#     )

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=twilio_serializer,
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
#     pipeline, llm = build_pipeline_from_config(
#         config=full_config,
#         voice=voice,
#         ws_transport=ws_transport,
#         system_prompt=system_prompt,
#         tools_list=tools_list,
#         tools_schema=tools,
#         initial_message=initial_message,
#         after_llm_processors=[metrics_collector, transcript.user()],
#         after_output_processors=[audio_buffer, transcript.assistant()],
#     )

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot_twilio] Tools loaded from default file — no HTTP handlers registered")

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#         idle_timeout_secs=180,
#         cancel_on_idle_timeout=False,
#     )

#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         duration_secs = len(audio) / (sample_rate * num_channels * 2)
#         logger.info(
#             f"[Twilio] on_audio_data — {len(audio)} bytes, "
#             f"sample_rate={sample_rate}, channels={num_channels}, "
#             f"duration={duration_secs:.2f}s"
#         )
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
#         logger.info("[Twilio] Client connected")
#         await audio_buffer.start_recording()
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("[Twilio] Client disconnected — finalizing audio upload & dumping session logs")
#         try:
#             await audio_uploader.finalize_upload()
#             logger.info(f"[Twilio] Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
#         except Exception:
#             logger.exception("[Twilio] Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no=phone_number,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 org_id=os.getenv("ORGANIZATION_ID", "")
#             )
#             logger.info(f"📊 [Twilio] Session log result: {result}")
#         except Exception:
#             logger.exception("[Twilio] Failed to dump session logs")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot(websocket_client, phone_number: str = "", session_id: str = "", organization_id: str = "", email: str = ""):
#     """For Genesys AudioHook

#     Args:
#         websocket_client: The WebSocket connection from Genesys
#         phone_number: Optional phone number from URL path parameter or query string for tracking
#     """

#     # session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     if phone_number:
#         logger.info(f"Session {session_id} started for phone: {phone_number}")

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config,voice = load_config_from_redis(email)

#     # Build tool schemas — Redis tools + human transfer (file-based)
#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools_list.append(HUMAN_TRANSFER_TOOL_SCHEMA)
#     function_schemas.append(FunctionSchema(
#         name=HUMAN_TRANSFER_TOOL_SCHEMA["name"],
#         description=HUMAN_TRANSFER_TOOL_SCHEMA["description"],
#         properties=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["properties"],
#         required=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["required"],
#     ))
#     tools = ToolsSchema(standard_tools=function_schemas)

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

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
#     pipeline, llm = build_pipeline_from_config(
#         config=full_config,
#         voice=voice,
#         ws_transport=ws_transport,
#         system_prompt=system_prompt,
#         tools_list=tools_list,
#         tools_schema=tools,
#         initial_message=initial_message,
#         after_llm_processors=[metrics_collector, transcript.user()],
#         after_output_processors=[audio_buffer, transcript.assistant()],
#     )

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot] Tools loaded from default file — no HTTP handlers registered")

#         # Register human transfer handler (file-based — sends Genesys disconnect event)
#         transfer_handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer)
#         llm.register_function("transfer_to_agent", wrap_tool(transfer_handler, "transfer_to_agent", turn_tracker))

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
#         idle_timeout_secs=180,  # 3 minutes
#         cancel_on_idle_timeout=False  # Don't auto-cancel
#     )

#     @genesys_serializer.event_handler("on_open")
#     async def on_open(serializer, message):
#         participant = genesys_serializer.participant
#         input_vars = genesys_serializer.input_variables

#         caller_number = "unknown"
#         called_number = "unknown"
#         if participant:
#             caller_number = participant.get("ani", "unknown")
#             called_number = participant.get("dnis", "unknown")
#             logger.info(f"Caller ANI: {caller_number}, DNIS: {called_number}")
#             logger.info("Full Participant Object: %s", json.dumps(participant, indent=2))

#         if input_vars:
#             logger.info(f"Input variables: {input_vars}")

#         # Build enriched system prompt with caller context
#         extra = f"\n\nCaller ANI: {caller_number}, DNIS: {called_number}"
#         if input_vars:
#             extra += f"\nSession variables: {json.dumps(input_vars)}"
#         await llm.update_instructions(system_prompt + extra)
#         logger.info("[on_open] System prompt updated with participant/input_vars")

#         # Start LLM session after instructions are set
#         await task.queue_frames([LLMRunFrame()])

#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         duration_secs = len(audio) / (sample_rate * num_channels * 2)
#         logger.info(
#             f"on_audio_data — {len(audio)} bytes, "
#             f"sample_rate={sample_rate}, channels={num_channels}, "
#             f"duration={duration_secs:.2f}s"
#         )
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
#         # LLMRunFrame is queued in on_open after participant data is available

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Genesys client disconnected — finalizing audio upload & dumping session logs")
#         try:
#             await audio_uploader.finalize_upload()
#             logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no=phone_number,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 org_id=organization_id,
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


##########################

#### Transcription dump on kafka and websocket both functionality #####

##########################



# import asyncio
# import json
# import os
# import sys
# import uuid
# from datetime import datetime

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.frames.frames import LLMRunFrame
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.audio.interruptions.min_words_interruption_strategy import MinWordsInterruptionStrategy
# from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
# from pipecat.processors.transcript_processor import TranscriptProcessor
# from pipecat.serializers.genesys import GenesysAudioHookSerializer
# from pipecat.serializers.twilio import TwilioFrameSerializer
# from pipecat.services.llm_service import FunctionCallParams

# from pipecat.serializers.protobuf import ProtobufFrameSerializer
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# from metrics_tracker import TurnTracker
# from metrics_collector import MetricsCollector, wrap_tool
# from logs_payload import dump_session_logs
# from audio_upload_util import AudioUploader

# from pipecat_config import (
#     ConvIntent,
#     HUMAN_TRANSFER_TOOL_SCHEMA,
#     load_config_from_redis,
#     build_pipecat_tools_from_redis,
#     build_redis_tool_handler,
#     sanitize_tool_name,
# )
# from pipeline_factory import build_pipeline_from_config
# from worker_helper import build_retrieve_booking_handler

# # ──────────────────────────────────────────────────────────────
# # [CHANGE] Import WebSocket broadcaster + pipeline observer
# # ──────────────────────────────────────────────────────────────
# from transcription_broadcaster import broadcaster, TranscriptionBroadcastObserver

# # ──────────────────────────────────────────────────────────────
# # [CHANGE] Import Kafka producer for real-time transcription
# # ──────────────────────────────────────────────────────────────
# from transcription_kafka_producer import kafka_producer
# from audio_stream_processor import AudioStreamProcessor

# load_dotenv(override=True)
# logger.remove(0)
# logger.add(sys.stderr, level="INFO", filter=lambda record: record["name"] != "pipecat.serializers.genesys")
# logger.add("debug.log", level="DEBUG", rotation="10 MB", retention="1 week")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")

# # S3 audio buffer size — 5MB matches S3 minimum multipart chunk size
# AUDIO_BUFFER_SIZE = 5 * 1024 * 1024
# # S3 key prefix for audio recordings (picked from .env)
# S3_KEY_PREFIX = os.getenv("S3_KEY_PREFIX", "conversations")


# ############# MAKE Transfer while sending Intent ################

# def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
#     async def transfer_to_agent(params: FunctionCallParams):
#         reason = params.arguments.get("reason", "Customer requested a human agent")
#         intent = params.arguments.get("intent", ConvIntent.FlightStatus.value)

#         # Validate intent against the enum; fall back to FlightStatus if unknown
#         valid_intents = {e.value for e in ConvIntent}
#         if intent not in valid_intents:
#             logger.warning(f"[transfer_to_agent] Unknown intent '{intent}', defaulting to FlightStatus")
#             intent = ConvIntent.FlightStatus.value

#         logger.info(f"[transfer_to_agent] reason='{reason}', intent='{intent}'")

#         # Let the bot speak the farewell message first
#         await params.result_callback({"status": "transfer_initiated", "reason": reason})
#         await asyncio.sleep(6)

#         # Set output variables — Genesys Architect flow reads these
#         output_vars = {
#             "convIntent": intent,
#             "transferReason": reason,
#         }
#         serializer.set_output_variables(output_vars)

#         # Send disconnect with output_variables so Architect can route
#         disconnect_msg = serializer.create_disconnect_message(
#             reason="completed",
#             action="transfer",
#             output_variables=output_vars,
#             info=reason,
#         )
#         try:
#             await websocket_client.send_text(json.dumps(disconnect_msg))
#             logger.info(f"[transfer_to_agent] Disconnect sent with intent='{intent}'")
#         except Exception as e:
#             logger.error(f"[transfer_to_agent] Failed: {e}")

#     return transfer_to_agent

# #######################################################################


# ########################
# # BOT ENTRYPOINTS
# ########################

# async def run_bot_rtvi(websocket_client, mobile_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = ""):
#     """For the pipecat web client (RTVI + Protobuf)

#     Args:
#         websocket_client: The WebSocket connection from the client
#         mobile_number: Optional mobile number from the client for tracking
#         track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
#     """

#     # session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
#     #          Falls back to session_id if track_id not provided.
#     #          session_id stays untouched for logs, audio, etc.
#     # ──────────────────────────────────────────────────────────────
#     broadcast_id = track_id or session_id

#     if mobile_number:
#         logger.info(f"Session {session_id} started for mobile: {mobile_number} email: {email}")

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)


#     logger.info(f"Loaded system prompt: {system_prompt[:100]}...  voice={voice}")

#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools = ToolsSchema(standard_tools=function_schemas)

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=ProtobufFrameSerializer(),
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     # ── Real-time audio streaming to Kafka (admin live-listen) ──
#     audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot_rtvi] Tools loaded from default file — no HTTP handlers registered")
#         # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
#     # ──────────────────────────────────────────────────────────────
#     stt_observer = TranscriptionBroadcastObserver(broadcast_id)

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#             # [CHANGE] Attach the STT observer to the pipeline
#             observers=[stt_observer],
#             allow_interruptions=True,
#             interruption_strategies=[MinWordsInterruptionStrategy(min_words=1)],
#         ),
#         idle_timeout_secs=180,  # 3 minutes
#         cancel_on_idle_timeout=False  # Don't auto-cancel
#     )

#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         logger.info(f"on_audio_data fired — {len(audio)} bytes")
#         await audio_uploader.upload_audio_wav_to_s3(audio, sample_rate, num_channels)

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
#     #          WebSocket and Kafka. User STT is handled by the
#     #          pipeline observer above. turn_tracker stays untouched.
#     # ──────────────────────────────────────────────────────────────
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)
#                 # [CHANGE] Broadcast assistant to WebSocket observers
#                 await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
#                 # [CHANGE] Publish assistant to Kafka
#                 await kafka_producer.publish(broadcast_id, "assistant", msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Client connected")
#         await audio_buffer.start_recording()
#         await kafka_producer.publish_audio_stream_event(
#             broadcast_id, "stream_started", input_sample_rate=16000
#         )
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Client disconnected — finalizing audio upload & dumping session logs")
#         await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")
#         try:
#             await audio_uploader.finalize_upload()
#             logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 phone_no=mobile_number,
#                 org_id=organization_id
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         # ──────────────────────────────────────────────────────────
#         # [CHANGE] Publish session_ended to Kafka
#         # ──────────────────────────────────────────────────────────
#         await kafka_producer.publish_session_event(broadcast_id, "session_ended")
#         # [CHANGE] Cleanup WebSocket broadcaster observers
#         await broadcaster.cleanup_session(broadcast_id)
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot_twilio(websocket_client, stream_sid: str = "", call_sid: str = "", phone_number: str = "", email: str = "", track_id: str = ""):
#     """For Twilio Media Streams

#     Args:
#         websocket_client: The WebSocket connection from Twilio
#         stream_sid: The Twilio Stream SID (from the 'start' event)
#         call_sid: The Twilio Call SID (needed for auto_hang_up)
#         phone_number: Optional caller phone number for tracking
#         email: The email address for Redis configuration
#         track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
#     """

#     session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
#     #          session_id stays untouched for logs, audio, etc.
#     # ──────────────────────────────────────────────────────────────
#     broadcast_id = track_id or session_id

#     logger.info(
#         f"[Twilio] Session {session_id} started | "
#         f"stream_sid={stream_sid} phone={phone_number}"
#     )

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)

#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools = ToolsSchema(standard_tools=function_schemas)

#     # ── Twilio serializer handles mulaw 8kHz ↔ PCM conversion ──
#     twilio_serializer = TwilioFrameSerializer(
#         stream_sid=stream_sid,
#         call_sid=call_sid,
#         account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
#         auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
#     )

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=twilio_serializer,
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     # ── Real-time audio streaming to Kafka (admin live-listen) ──
#     audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot_twilio] Tools loaded from default file — no HTTP handlers registered")
#         # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
#     # ──────────────────────────────────────────────────────────────
#     stt_observer = TranscriptionBroadcastObserver(broadcast_id)

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#             # [CHANGE] Attach the STT observer to the pipeline
#             observers=[stt_observer],
#             allow_interruptions=True,
#             # interruption_strategies=[MinWordsInterruptionStrategy(min_words=2)]
#         ),
#         idle_timeout_secs=180,
#         cancel_on_idle_timeout=False,
#     )

#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         duration_secs = len(audio) / (sample_rate * num_channels * 2)
#         logger.info(
#             f"[Twilio] on_audio_data — {len(audio)} bytes, "
#             f"sample_rate={sample_rate}, channels={num_channels}, "
#             f"duration={duration_secs:.2f}s"
#         )
#         await audio_uploader.upload_audio_wav_to_s3(audio, sample_rate, num_channels)

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
#     #          WebSocket and Kafka. User STT handled by observer.
#     # ──────────────────────────────────────────────────────────────
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)
#                 # [CHANGE] Broadcast assistant to WebSocket observers
#                 await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
#                 # [CHANGE] Publish assistant to Kafka
#                 await kafka_producer.publish(broadcast_id, "assistant", msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("[Twilio] Client connected")
#         await audio_buffer.start_recording()
#         await kafka_producer.publish_audio_stream_event(
#             broadcast_id, "stream_started", input_sample_rate=8000
#         )
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("[Twilio] Client disconnected — finalizing audio upload & dumping session logs")
#         await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")
#         try:
#             await audio_uploader.finalize_upload()
#             logger.info(f"[Twilio] Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
#         except Exception:
#             logger.exception("[Twilio] Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no=phone_number,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 org_id=os.getenv("ORGANIZATION_ID", "")
#             )
#             logger.info(f"📊 [Twilio] Session log result: {result}")
#         except Exception:
#             logger.exception("[Twilio] Failed to dump session logs")
#         # ──────────────────────────────────────────────────────────
#         # [CHANGE] Publish session_ended to Kafka
#         # ──────────────────────────────────────────────────────────
#         await kafka_producer.publish_session_event(broadcast_id, "session_ended")
#         # [CHANGE] Cleanup WebSocket broadcaster observers
#         await broadcaster.cleanup_session(broadcast_id)
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot(websocket_client, phone_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = ""):
#     """For Genesys AudioHook

#     Args:
#         websocket_client: The WebSocket connection from Genesys
#         phone_number: Optional phone number from URL path parameter or query string for tracking
#         track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
#     """

#     # session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
#     #          session_id stays untouched for logs, audio, etc.
#     # ──────────────────────────────────────────────────────────────
#     broadcast_id = track_id or session_id

#     if phone_number:
#         logger.info(f"Session {session_id} started for phone: {phone_number}")

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config,voice = load_config_from_redis(email)

#     # Build tool schemas — Redis tools + human transfer (file-based)
#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools_list.append(HUMAN_TRANSFER_TOOL_SCHEMA)
#     function_schemas.append(FunctionSchema(
#         name=HUMAN_TRANSFER_TOOL_SCHEMA["name"],
#         description=HUMAN_TRANSFER_TOOL_SCHEMA["description"],
#         properties=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["properties"],
#         required=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["required"],
#     ))
#     tools = ToolsSchema(standard_tools=function_schemas)

#     # genesys_serializer = GenesysAudioHookSerializer()
    
#     genesys_serializer = GenesysAudioHookSerializer(
#         params=GenesysAudioHookSerializer.InputParams(
#             sample_rate=8000
#         )
#     )

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=genesys_serializer,
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     # num_channels=2 → stereo WAV: left=user, right=bot
#     # This keeps both tracks separate so they can be inspected independently.
#     # audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE, num_channels=2)
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, AUDIO_BUFFER_SIZE, S3_KEY_PREFIX)

#     # ── Real-time audio streaming to Kafka (admin live-listen) ──
#     audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot] Tools loaded from default file — no HTTP handlers registered")

#         # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))
#         # Register human transfer handler (file-based — sends Genesys disconnect event)
#         transfer_handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer)
#         llm.register_function("transfer_to_agent", wrap_tool(transfer_handler, "transfer_to_agent", turn_tracker))

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
#     # ──────────────────────────────────────────────────────────────
#     stt_observer = TranscriptionBroadcastObserver(broadcast_id)

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#             # [CHANGE] Attach the STT observer to the pipeline
#             observers=[stt_observer],
#             allow_interruptions=True,
#             interruption_strategies=[MinWordsInterruptionStrategy(min_words=1)],
#         ),
#         idle_timeout_secs=180,  # 3 minutes
#         cancel_on_idle_timeout=False  # Don't auto-cancel
#     )

#     @genesys_serializer.event_handler("on_open")
#     async def on_open(serializer, message):
#         participant = genesys_serializer.participant
#         input_vars = genesys_serializer.input_variables

#         caller_number = "unknown"
#         called_number = "unknown"
#         if participant:
#             caller_number = participant.get("ani", "unknown")
#             called_number = participant.get("dnis", "unknown")
#             logger.info(f"Caller ANI: {caller_number}, DNIS: {called_number}")
#             logger.info("Full Participant Object: %s", json.dumps(participant, indent=2))

#         if input_vars:
#             logger.info(f"Input variables: {input_vars}")

#         # Build enriched system prompt with caller context
#         extra = f"\n\nCaller ANI: {caller_number}, DNIS: {called_number}"
#         if input_vars:
#             extra += f"\nSession variables: {json.dumps(input_vars)}"
#         await llm.update_instructions(system_prompt + extra)
#         logger.info("[on_open] System prompt updated with participant/input_vars")

#         # Start LLM session after instructions are set
#         await task.queue_frames([LLMRunFrame()])

#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         duration_secs = len(audio) / (sample_rate * num_channels * 2)
#         logger.info(
#             f"on_audio_data — {len(audio)} bytes, "
#             f"sample_rate={sample_rate}, channels={num_channels}, "
#             f"duration={duration_secs:.2f}s"
#         )
#         await audio_uploader.upload_audio_wav_to_s3(audio, sample_rate, num_channels)

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
#     #          WebSocket and Kafka. User STT handled by observer.
#     # ──────────────────────────────────────────────────────────────
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)
#                 # [CHANGE] Broadcast assistant to WebSocket observers
#                 await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
#                 # [CHANGE] Publish assistant to Kafka
#                 await kafka_producer.publish(broadcast_id, "assistant", msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Genesys client connected")
#         await audio_buffer.start_recording()
#         await kafka_producer.publish_audio_stream_event(
#             broadcast_id, "stream_started", input_sample_rate=8000
#         )
#         # LLMRunFrame is queued in on_open after participant data is available

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Genesys client disconnected — finalizing audio upload & dumping session logs")
#         await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")
#         try:
#             await audio_uploader.finalize_upload()
#             logger.info(f"Audio saved: s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no=phone_number,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 org_id=organization_id,
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         # ──────────────────────────────────────────────────────────
#         # [CHANGE] Publish session_ended to Kafka
#         # ──────────────────────────────────────────────────────────
#         await kafka_producer.publish_session_event(broadcast_id, "session_ended")
#         # [CHANGE] Cleanup WebSocket broadcaster observers
#         await broadcaster.cleanup_session(broadcast_id)
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)




#############################
#### This works but some little bit jitters
#############################

# import asyncio
# import json
# import os
# import sys
# import uuid
# from datetime import datetime

# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.adapters.schemas.tools_schema import ToolsSchema
# from pipecat.frames.frames import LLMRunFrame
# from pipecat.pipeline.pipeline import Pipeline
# from pipecat.pipeline.runner import PipelineRunner
# from pipecat.pipeline.task import PipelineParams, PipelineTask
# from pipecat.audio.interruptions.min_words_interruption_strategy import MinWordsInterruptionStrategy
# from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
# from pipecat.processors.transcript_processor import TranscriptProcessor
# from pipecat.serializers.genesys import GenesysAudioHookSerializer
# from pipecat.serializers.twilio import TwilioFrameSerializer
# from pipecat.services.llm_service import FunctionCallParams

# from pipecat.serializers.protobuf import ProtobufFrameSerializer
# from pipecat.transports.websocket.fastapi import (
#     FastAPIWebsocketParams,
#     FastAPIWebsocketTransport,
# )

# from metrics_tracker import TurnTracker
# from metrics_collector import MetricsCollector, wrap_tool
# from logs_payload import dump_session_logs
# from audio_upload_util import AudioUploader

# from pipecat_config import (
#     ConvIntent,
#     HUMAN_TRANSFER_TOOL_SCHEMA,
#     load_config_from_redis,
#     build_pipecat_tools_from_redis,
#     build_redis_tool_handler,
#     sanitize_tool_name,
# )
# from pipeline_factory import build_pipeline_from_config
# from worker_helper import build_retrieve_booking_handler

# # ──────────────────────────────────────────────────────────────
# # [CHANGE] Import WebSocket broadcaster + pipeline observer
# # ──────────────────────────────────────────────────────────────
# from transcription_broadcaster import broadcaster, TranscriptionBroadcastObserver

# # ──────────────────────────────────────────────────────────────
# # [CHANGE] Import Kafka producer for real-time transcription
# # ──────────────────────────────────────────────────────────────
# from transcription_kafka_producer import kafka_producer
# from audio_stream_processor import AudioStreamProcessor

# load_dotenv(override=True)
# logger.remove(0)
# logger.add(sys.stderr, level="INFO", filter=lambda record: record["name"] != "pipecat.serializers.genesys")
# logger.add("debug.log", level="DEBUG", rotation="10 MB", retention="1 week")

# for var in ["AZURE_REALTIME_API_KEY", "AZURE_REALTIME_BASE_URL"]:
#     if not os.getenv(var):
#         raise EnvironmentError(f"Environment variable {var} not set!")

# # S3 audio buffer size — 5MB matches S3 minimum multipart chunk size
# AUDIO_BUFFER_SIZE = 5 * 1024 * 1024
# # S3 key prefix for audio recordings (picked from .env)
# S3_KEY_PREFIX = os.getenv("S3_KEY_PREFIX", "conversations")


# ############# MAKE Transfer while sending Intent ################

# def make_transfer_to_agent_handler(websocket_client, serializer: GenesysAudioHookSerializer):
#     async def transfer_to_agent(params: FunctionCallParams):
#         reason = params.arguments.get("reason", "Customer requested a human agent")
#         intent = params.arguments.get("intent", ConvIntent.FlightStatus.value)

#         # Validate intent against the enum; fall back to FlightStatus if unknown
#         valid_intents = {e.value for e in ConvIntent}
#         if intent not in valid_intents:
#             logger.warning(f"[transfer_to_agent] Unknown intent '{intent}', defaulting to FlightStatus")
#             intent = ConvIntent.FlightStatus.value

#         logger.info(f"[transfer_to_agent] reason='{reason}', intent='{intent}'")

#         # Let the bot speak the farewell message first
#         await params.result_callback({"status": "transfer_initiated", "reason": reason})
#         await asyncio.sleep(6)

#         # Set output variables — Genesys Architect flow reads these
#         output_vars = {
#             "convIntent": intent,
#             "transferReason": reason,
#         }
#         serializer.set_output_variables(output_vars)

#         # Send disconnect with output_variables so Architect can route
#         disconnect_msg = serializer.create_disconnect_message(
#             reason="completed",
#             action="transfer",
#             output_variables=output_vars,
#             info=reason,
#         )
#         try:
#             await websocket_client.send_text(json.dumps(disconnect_msg))
#             logger.info(f"[transfer_to_agent] Disconnect sent with intent='{intent}'")
#         except Exception as e:
#             logger.error(f"[transfer_to_agent] Failed: {e}")

#     return transfer_to_agent

# #######################################################################


# ########################
# # BOT ENTRYPOINTS
# ########################

# async def run_bot_rtvi(websocket_client, mobile_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = ""):
#     """For the pipecat web client (RTVI + Protobuf)

#     Args:
#         websocket_client: The WebSocket connection from the client
#         mobile_number: Optional mobile number from the client for tracking
#         track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
#     """

#     # session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
#     #          Falls back to session_id if track_id not provided.
#     #          session_id stays untouched for logs, audio, etc.
#     # ──────────────────────────────────────────────────────────────
#     broadcast_id = track_id or session_id

#     if mobile_number:
#         logger.info(f"Session {session_id} started for mobile: {mobile_number} email: {email}")

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)


#     logger.info(f"Loaded system prompt: {system_prompt[:100]}...  voice={voice}")

#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools = ToolsSchema(standard_tools=function_schemas)

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=ProtobufFrameSerializer(),
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE)
#     audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
#     audio_flush_complete = asyncio.Event()

#     # ── Real-time audio streaming to Kafka (admin live-listen) ──
#     audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot_rtvi] Tools loaded from default file — no HTTP handlers registered")
#         # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
#     # ──────────────────────────────────────────────────────────────
#     stt_observer = TranscriptionBroadcastObserver(broadcast_id)

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#             # [CHANGE] Attach the STT observer to the pipeline
#             observers=[stt_observer],
#             allow_interruptions=True,
#             interruption_strategies=[MinWordsInterruptionStrategy(min_words=1)],
#         ),
#         idle_timeout_secs=180,  # 3 minutes
#         cancel_on_idle_timeout=False  # Don't auto-cancel
#     )

#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         logger.info(f"on_audio_data fired — {len(audio)} bytes")
#         audio_uploader.accumulate(audio, sample_rate, num_channels)
#         audio_flush_complete.set()

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
#     #          WebSocket and Kafka. User STT is handled by the
#     #          pipeline observer above. turn_tracker stays untouched.
#     # ──────────────────────────────────────────────────────────────
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)
#                 # [CHANGE] Broadcast assistant to WebSocket observers
#                 await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
#                 # [CHANGE] Publish assistant to Kafka
#                 await kafka_producer.publish(broadcast_id, "assistant", msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Client connected")
#         await audio_buffer.start_recording()
#         await kafka_producer.publish_audio_stream_event(
#             broadcast_id, "stream_started", input_sample_rate=16000
#         )
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Client disconnected — finalizing audio upload & dumping session logs")
#         await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")

#         # Flush audio buffer and wait for on_audio_data to fire
#         audio_flush_complete.clear()
#         await audio_buffer.stop_recording()
#         try:
#             await asyncio.wait_for(audio_flush_complete.wait(), timeout=10.0)
#             logger.info("Audio buffer flush complete")
#         except asyncio.TimeoutError:
#             logger.warning("Timed out waiting for audio buffer flush")

#         try:
#             await audio_uploader.finalize_upload()
#             s3_path = f"s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav"
#             logger.info(f"Audio saved: {s3_path}")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 phone_no=mobile_number,
#                 org_id=organization_id
#             )
#             logger.info(f"📊 Session log result: {result}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         # ──────────────────────────────────────────────────────────
#         # [CHANGE] Publish session_ended to Kafka
#         # ──────────────────────────────────────────────────────────
#         await kafka_producer.publish_session_event(broadcast_id, "session_ended")
#         # [CHANGE] Cleanup WebSocket broadcaster observers
#         await broadcaster.cleanup_session(broadcast_id)
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot_twilio(websocket_client, stream_sid: str = "", call_sid: str = "", phone_number: str = "", email: str = "", track_id: str = ""):
#     """For Twilio Media Streams

#     Args:
#         websocket_client: The WebSocket connection from Twilio
#         stream_sid: The Twilio Stream SID (from the 'start' event)
#         call_sid: The Twilio Call SID (needed for auto_hang_up)
#         phone_number: Optional caller phone number for tracking
#         email: The email address for Redis configuration
#         track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
#     """

#     session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
#     #          session_id stays untouched for logs, audio, etc.
#     # ──────────────────────────────────────────────────────────────
#     broadcast_id = track_id or session_id

#     logger.info(
#         f"[Twilio] Session {session_id} started | "
#         f"stream_sid={stream_sid} phone={phone_number}"
#     )

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)

#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools = ToolsSchema(standard_tools=function_schemas)

#     # ── Twilio serializer handles mulaw 8kHz ↔ PCM conversion ──
#     twilio_serializer = TwilioFrameSerializer(
#         stream_sid=stream_sid,
#         call_sid=call_sid,
#         account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
#         auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
#     )

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=twilio_serializer,
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE, sample_rate=16000)
#     audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
#     audio_flush_complete = asyncio.Event()

#     # ── Real-time audio streaming to Kafka (admin live-listen) ──
#     audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot_twilio] Tools loaded from default file — no HTTP handlers registered")
#         # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
#     # ──────────────────────────────────────────────────────────────
#     stt_observer = TranscriptionBroadcastObserver(broadcast_id)

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#             # [CHANGE] Attach the STT observer to the pipeline
#             observers=[stt_observer],
#             allow_interruptions=True,
#             # interruption_strategies=[MinWordsInterruptionStrategy(min_words=2)]
#         ),
#         idle_timeout_secs=180,
#         cancel_on_idle_timeout=False,
#     )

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

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
#     #          WebSocket and Kafka. User STT handled by observer.
#     # ──────────────────────────────────────────────────────────────
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)
#                 # [CHANGE] Broadcast assistant to WebSocket observers
#                 await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
#                 # [CHANGE] Publish assistant to Kafka
#                 await kafka_producer.publish(broadcast_id, "assistant", msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("[Twilio] Client connected")
#         await audio_buffer.start_recording()
#         await kafka_producer.publish_audio_stream_event(
#             broadcast_id, "stream_started", input_sample_rate=8000
#         )
#         await task.queue_frames([LLMRunFrame()])

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("[Twilio] Client disconnected — finalizing audio upload & dumping session logs")
#         await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")

#         # Flush audio buffer and wait for on_audio_data to fire
#         audio_flush_complete.clear()
#         await audio_buffer.stop_recording()
#         try:
#             await asyncio.wait_for(audio_flush_complete.wait(), timeout=10.0)
#             logger.info("[Twilio] Audio buffer flush complete")
#         except asyncio.TimeoutError:
#             logger.warning("[Twilio] Timed out waiting for audio buffer flush")

#         try:
#             await audio_uploader.finalize_upload()
#             s3_path = f"s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav"
#             logger.info(f"[Twilio] Audio saved: {s3_path}")
#         except Exception:
#             logger.exception("[Twilio] Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no=phone_number,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 org_id=os.getenv("ORGANIZATION_ID", "")
#             )
#             logger.info(f"📊 [Twilio] Session log result: {result}")
#         except Exception:
#             logger.exception("[Twilio] Failed to dump session logs")
#         # ──────────────────────────────────────────────────────────
#         # [CHANGE] Publish session_ended to Kafka
#         # ──────────────────────────────────────────────────────────
#         await kafka_producer.publish_session_event(broadcast_id, "session_ended")
#         # [CHANGE] Cleanup WebSocket broadcaster observers
#         await broadcaster.cleanup_session(broadcast_id)
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


# async def run_bot(websocket_client, phone_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = ""):
#     """For Genesys AudioHook

#     Args:
#         websocket_client: The WebSocket connection from Genesys
#         phone_number: Optional phone number from URL path parameter or query string for tracking
#         track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
#     """

#     # session_id = str(uuid.uuid4())[:12]
#     start_time = datetime.now()
#     turn_tracker = TurnTracker()

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
#     #          session_id stays untouched for logs, audio, etc.
#     # ──────────────────────────────────────────────────────────────
#     broadcast_id = track_id or session_id

#     if phone_number:
#         logger.info(f"Session {session_id} started for phone: {phone_number}")

#     # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
#     system_prompt, greeting_message, redis_tools, full_config,voice = load_config_from_redis(email)

#     # Build tool schemas — Redis tools + human transfer (file-based)
#     tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
#     tools_list.append(HUMAN_TRANSFER_TOOL_SCHEMA)
#     function_schemas.append(FunctionSchema(
#         name=HUMAN_TRANSFER_TOOL_SCHEMA["name"],
#         description=HUMAN_TRANSFER_TOOL_SCHEMA["description"],
#         properties=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["properties"],
#         required=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["required"],
#     ))
#     tools = ToolsSchema(standard_tools=function_schemas)

#     # genesys_serializer = GenesysAudioHookSerializer()
    
#     genesys_serializer = GenesysAudioHookSerializer(
#         params=GenesysAudioHookSerializer.InputParams(
#             sample_rate=8000
#         )
#     )

#     ws_transport = FastAPIWebsocketTransport(
#         websocket=websocket_client,
#         params=FastAPIWebsocketParams(
#             audio_in_enabled=True,
#             audio_out_enabled=True,
#             add_wav_header=False,
#             serializer=genesys_serializer,
#         ),
#     )

#     transcript = TranscriptProcessor()
#     metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

#     # ── Audio recording setup ──
#     # num_channels=2 → stereo WAV: left=user, right=bot
#     # This keeps both tracks separate so they can be inspected independently.
#     # audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE, num_channels=2)
#     audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE, sample_rate=16000)
#     audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
#     audio_flush_complete = asyncio.Event()

#     # ── Real-time audio streaming to Kafka (admin live-listen) ──
#     audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

#     initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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

#     # Register async tool handlers
#     if hasattr(llm, "register_function"):
#         if isinstance(redis_tools, dict):
#             for tool_name, tool_config in redis_tools.items():
#                 s_name = sanitize_tool_name(tool_name)
#                 handler = build_redis_tool_handler(tool_name, tool_config)
#                 llm.register_function(s_name, wrap_tool(handler, s_name, turn_tracker))
#         else:
#             logger.warning("[run_bot] Tools loaded from default file — no HTTP handlers registered")

#         # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))
#         # Register human transfer handler (file-based — sends Genesys disconnect event)
#         transfer_handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer)
#         llm.register_function("transfer_to_agent", wrap_tool(transfer_handler, "transfer_to_agent", turn_tracker))

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
#     # ──────────────────────────────────────────────────────────────
#     stt_observer = TranscriptionBroadcastObserver(broadcast_id)

#     task = PipelineTask(
#         pipeline,
#         params=PipelineParams(
#             enable_metrics=True,
#             enable_usage_metrics=True,
#             # [CHANGE] Attach the STT observer to the pipeline
#             observers=[stt_observer],
#             allow_interruptions=True,
#             interruption_strategies=[MinWordsInterruptionStrategy(min_words=1)],
#         ),
#         idle_timeout_secs=180,  # 3 minutes
#         cancel_on_idle_timeout=False  # Don't auto-cancel
#     )

#     @genesys_serializer.event_handler("on_open")
#     async def on_open(serializer, message):
#         participant = genesys_serializer.participant
#         input_vars = genesys_serializer.input_variables

#         caller_number = "unknown"
#         called_number = "unknown"
#         if participant:
#             caller_number = participant.get("ani", "unknown")
#             called_number = participant.get("dnis", "unknown")
#             logger.info(f"Caller ANI: {caller_number}, DNIS: {called_number}")
#             logger.info("Full Participant Object: %s", json.dumps(participant, indent=2))

#         if input_vars:
#             logger.info(f"Input variables: {input_vars}")

#         # Build enriched system prompt with caller context
#         extra = f"\n\nCaller ANI: {caller_number}, DNIS: {called_number}"
#         if input_vars:
#             extra += f"\nSession variables: {json.dumps(input_vars)}"
#         await llm.update_instructions(system_prompt + extra)
#         logger.info("[on_open] System prompt updated with participant/input_vars")

#         # Start LLM session after instructions are set
#         await task.queue_frames([LLMRunFrame()])

#     @audio_buffer.event_handler("on_audio_data")
#     async def on_audio_data(buffer, audio, sample_rate, num_channels):
#         duration_secs = len(audio) / (sample_rate * num_channels * 2)
#         logger.info(
#             f"on_audio_data — {len(audio)} bytes, "
#             f"sample_rate={sample_rate}, channels={num_channels}, "
#             f"duration={duration_secs:.2f}s"
#         )
#         audio_uploader.accumulate(audio, sample_rate, num_channels)
#         audio_flush_complete.set()

#     # ──────────────────────────────────────────────────────────────
#     # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
#     #          WebSocket and Kafka. User STT handled by observer.
#     # ──────────────────────────────────────────────────────────────
#     @transcript.event_handler("on_transcript_update")
#     async def on_transcript_update(processor, frame):
#         for msg in frame.messages:
#             if msg.role == "user":
#                 turn_tracker.record_user_transcription(msg.content)
#             elif msg.role == "assistant":
#                 turn_tracker.record_assistant_response(msg.content)
#                 # [CHANGE] Broadcast assistant to WebSocket observers
#                 await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
#                 # [CHANGE] Publish assistant to Kafka
#                 await kafka_producer.publish(broadcast_id, "assistant", msg.content)

#     @ws_transport.event_handler("on_client_connected")
#     async def on_client_connected(transport, client):
#         logger.info("Genesys client connected")
#         await audio_buffer.start_recording()
#         await kafka_producer.publish_audio_stream_event(
#             broadcast_id, "stream_started", input_sample_rate=8000
#         )
#         # LLMRunFrame is queued in on_open after participant data is available

#     @ws_transport.event_handler("on_client_disconnected")
#     async def on_client_disconnected(transport, client):
#         logger.info("Genesys client disconnected — finalizing audio upload & dumping session logs")
#         await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")

#         # Flush audio buffer and wait for on_audio_data to fire
#         audio_flush_complete.clear()
#         await audio_buffer.stop_recording()
#         try:
#             await asyncio.wait_for(audio_flush_complete.wait(), timeout=10.0)
#             logger.info("Audio buffer flush complete")
#         except asyncio.TimeoutError:
#             logger.warning("Timed out waiting for audio buffer flush")

#         try:
#             await audio_uploader.finalize_upload()
#             s3_path = f"s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav"
#             logger.info(f"Audio saved: {s3_path}")
#         except Exception:
#             logger.exception("Failed to finalize audio upload")
#         try:
#             result = dump_session_logs(
#                 turn_tracker=turn_tracker,
#                 session_id=session_id,
#                 phone_no=phone_number,
#                 start_time=start_time,
#                 end_time=datetime.now(),
#                 org_id=organization_id,
#             )
#             logger.info(f"📊 Session log result: {result}")
#             logger.info(f"Audio saved: {s3_path}")
#         except Exception:
#             logger.exception("Failed to dump session logs")
#         # ──────────────────────────────────────────────────────────
#         # [CHANGE] Publish session_ended to Kafka
#         # ──────────────────────────────────────────────────────────
#         await kafka_producer.publish_session_event(broadcast_id, "session_ended")
#         # [CHANGE] Cleanup WebSocket broadcaster observers
#         await broadcaster.cleanup_session(broadcast_id)
#         await task.cancel()

#     runner = PipelineRunner(handle_sigint=False)
#     await runner.run(task)


##############

import asyncio
import json
import os
import sys
import uuid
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
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.processors.transcript_processor import TranscriptProcessor
from pipecat.serializers.genesys import GenesysAudioHookSerializer
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.llm_service import FunctionCallParams

from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

from metrics_tracker import TurnTracker
from metrics_collector import MetricsCollector, wrap_tool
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
from pipeline_factory import build_pipeline_from_config
from worker_helper import build_retrieve_booking_handler

# ──────────────────────────────────────────────────────────────
# [CHANGE] Import WebSocket broadcaster + pipeline observer
# ──────────────────────────────────────────────────────────────
from transcription_broadcaster import broadcaster, TranscriptionBroadcastObserver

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
    start_time = datetime.now()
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
            serializer=ProtobufFrameSerializer(),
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

    initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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
            # [CHANGE] Attach the STT observer to the pipeline
            observers=[stt_observer],
            allow_interruptions=True,
            interruption_strategies=[MinWordsInterruptionStrategy(min_words=1)],
        ),
        idle_timeout_secs=180,  # 3 minutes
        cancel_on_idle_timeout=False  # Don't auto-cancel
    )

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
    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        for msg in frame.messages:
            if msg.role == "user":
                turn_tracker.record_user_transcription(msg.content)
            elif msg.role == "assistant":
                turn_tracker.record_assistant_response(msg.content)
                # [CHANGE] Broadcast assistant to WebSocket observers
                await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
                # [CHANGE] Publish assistant to Kafka
                await kafka_producer.publish(broadcast_id, "assistant", msg.content)

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        await audio_buffer.start_recording()
        await kafka_producer.publish_audio_stream_event(
            broadcast_id, "stream_started", input_sample_rate=16000
        )
        await task.queue_frames([LLMRunFrame()])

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
                end_time=datetime.now(),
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


async def run_bot_twilio(websocket_client, stream_sid: str = "", call_sid: str = "", phone_number: str = "", email: str = "", track_id: str = ""):
    """For Twilio Media Streams

    Args:
        websocket_client: The WebSocket connection from Twilio
        stream_sid: The Twilio Stream SID (from the 'start' event)
        call_sid: The Twilio Call SID (needed for auto_hang_up)
        phone_number: Optional caller phone number for tracking
        email: The email address for Redis configuration
        track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
    """

    session_id = str(uuid.uuid4())[:12]
    start_time = datetime.now()
    turn_tracker = TurnTracker()

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] broadcast_id is used ONLY for broadcaster + Kafka.
    #          session_id stays untouched for logs, audio, etc.
    # ──────────────────────────────────────────────────────────────
    broadcast_id = track_id or session_id

    logger.info(
        f"[Twilio] Session {session_id} started | "
        f"stream_sid={stream_sid} phone={phone_number}"
    )

    # ── Load prompt and tools from Redis (falls back to indigo_default.json) ──
    system_prompt, greeting_message, redis_tools, full_config, voice = load_config_from_redis(email)

    tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
    tools = ToolsSchema(standard_tools=function_schemas)

    # ── Twilio serializer handles mulaw 8kHz ↔ PCM conversion ──
    twilio_serializer = TwilioFrameSerializer(
        stream_sid=stream_sid,
        call_sid=call_sid,
        account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
        auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
    )

    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=twilio_serializer,
        ),
    )

    transcript = TranscriptProcessor()
    metrics_collector = MetricsCollector(turn_tracker=turn_tracker)

    # ── Audio recording setup ──
    # buffer_size=0 → on_audio_data fires only once when stop_recording() is called
    # sample_rate=16000 → both user (8kHz) and bot (24kHz) resampled to 16kHz for consistent quality

    # audio_buffer = AudioBufferProcessor(sample_rate=16000)
    
    audio_buffer = AudioBufferProcessor(sample_rate=16000, user_continuous_stream=True)

    audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
    audio_flush_complete = asyncio.Event()

    # ── Real-time audio streaming to Kafka (admin live-listen) ──
    audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

    initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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
            logger.warning("[run_bot_twilio] Tools loaded from default file — no HTTP handlers registered")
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
            # [CHANGE] Attach the STT observer to the pipeline
            observers=[stt_observer],
            allow_interruptions=True,
            # interruption_strategies=[MinWordsInterruptionStrategy(min_words=2)]
        ),
        idle_timeout_secs=180,
        cancel_on_idle_timeout=False,
    )

    @audio_buffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        duration_secs = len(audio) / (sample_rate * num_channels * 2)
        logger.info(
            f"[Twilio] on_audio_data — {len(audio)} bytes, "
            f"sample_rate={sample_rate}, channels={num_channels}, "
            f"duration={duration_secs:.2f}s"
        )
        audio_uploader.accumulate(audio, sample_rate, num_channels)
        audio_flush_complete.set()

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
    #          WebSocket and Kafka. User STT handled by observer.
    # ──────────────────────────────────────────────────────────────
    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        for msg in frame.messages:
            if msg.role == "user":
                turn_tracker.record_user_transcription(msg.content)
            elif msg.role == "assistant":
                turn_tracker.record_assistant_response(msg.content)
                # [CHANGE] Broadcast assistant to WebSocket observers
                await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
                # [CHANGE] Publish assistant to Kafka
                await kafka_producer.publish(broadcast_id, "assistant", msg.content)

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("[Twilio] Client connected")
        await audio_buffer.start_recording()
        await kafka_producer.publish_audio_stream_event(
            broadcast_id, "stream_started", input_sample_rate=8000
        )
        await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("[Twilio] Client disconnected — finalizing audio upload & dumping session logs")
        await kafka_producer.publish_audio_stream_event(broadcast_id, "stream_ended")

        # Flush audio buffer and wait for on_audio_data to fire
        audio_flush_complete.clear()
        await audio_buffer.stop_recording()
        try:
            await asyncio.wait_for(audio_flush_complete.wait(), timeout=10.0)
            logger.info("[Twilio] Audio buffer flush complete")
        except asyncio.TimeoutError:
            logger.warning("[Twilio] Timed out waiting for audio buffer flush")

        try:
            await audio_uploader.finalize_upload()
            s3_path = f"s3://{os.getenv('AWS_BUCKET_NAME')}/{S3_KEY_PREFIX}/{session_id}.wav"
            logger.info(f"[Twilio] Audio saved: {s3_path}")
        except Exception:
            logger.exception("[Twilio] Failed to finalize audio upload")
        try:
            result = dump_session_logs(
                turn_tracker=turn_tracker,
                session_id=session_id,
                phone_no=phone_number,
                start_time=start_time,
                end_time=datetime.now(),
                org_id=os.getenv("ORGANIZATION_ID", "")
            )
            logger.info(f"📊 [Twilio] Session log result: {result}")
        except Exception:
            logger.exception("[Twilio] Failed to dump session logs")
        # ──────────────────────────────────────────────────────────
        # [CHANGE] Publish session_ended to Kafka
        # ──────────────────────────────────────────────────────────
        await kafka_producer.publish_session_event(broadcast_id, "session_ended")
        # [CHANGE] Cleanup WebSocket broadcaster observers
        await broadcaster.cleanup_session(broadcast_id)
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)


async def run_bot(websocket_client, phone_number: str = "", session_id: str = "", organization_id: str = "", email: str = "", track_id: str = ""):
    """For Genesys AudioHook

    Args:
        websocket_client: The WebSocket connection from Genesys
        phone_number: Optional phone number from URL path parameter or query string for tracking
        track_id: Session tracking ID used by broadcaster/Kafka (from server.py tracker)
    """

    # session_id = str(uuid.uuid4())[:12]
    start_time = datetime.now()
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

    # Build tool schemas — Redis tools + human transfer (file-based)
    tools_list, function_schemas = build_pipecat_tools_from_redis(redis_tools)
    tools_list.append(HUMAN_TRANSFER_TOOL_SCHEMA)
    function_schemas.append(FunctionSchema(
        name=HUMAN_TRANSFER_TOOL_SCHEMA["name"],
        description=HUMAN_TRANSFER_TOOL_SCHEMA["description"],
        properties=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["properties"],
        required=HUMAN_TRANSFER_TOOL_SCHEMA["parameters"]["required"],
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
    # buffer_size=0 → on_audio_data fires only once when stop_recording() is called
    # sample_rate=16000 → both user (8kHz) and bot (24kHz) resampled to 16kHz for consistent quality
    # audio_buffer = AudioBufferProcessor(buffer_size=AUDIO_BUFFER_SIZE, num_channels=2)

    # audio_buffer = AudioBufferProcessor(sample_rate=16000)
    audio_buffer = AudioBufferProcessor(sample_rate=16000, user_continuous_stream=True)

    audio_uploader = AudioUploader(session_id, S3_KEY_PREFIX)
    audio_flush_complete = asyncio.Event()

    # ── Real-time audio streaming to Kafka (admin live-listen) ──
    audio_streamer = AudioStreamProcessor(session_id=broadcast_id, producer=kafka_producer)

    initial_message = greeting_message if greeting_message else "Greet the user and introduce yourself"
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
            logger.warning("[run_bot] Tools loaded from default file — no HTTP handlers registered")

        # llm.register_function("retrieve_booking_by_pnr", wrap_tool(build_retrieve_booking_handler(), "retrieve_booking_by_pnr", turn_tracker))
        # Register human transfer handler (file-based — sends Genesys disconnect event)
        transfer_handler = make_transfer_to_agent_handler(websocket_client, genesys_serializer)
        llm.register_function("transfer_to_agent", wrap_tool(transfer_handler, "transfer_to_agent", turn_tracker))

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Pipeline observer for instant STT → WebSocket + Kafka
    # ──────────────────────────────────────────────────────────────
    stt_observer = TranscriptionBroadcastObserver(broadcast_id)

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
            # [CHANGE] Attach the STT observer to the pipeline
            observers=[stt_observer],
            allow_interruptions=True,
            interruption_strategies=[MinWordsInterruptionStrategy(min_words=1)],
        ),
        idle_timeout_secs=180,  # 3 minutes
        cancel_on_idle_timeout=False  # Don't auto-cancel
    )

    @genesys_serializer.event_handler("on_open")
    async def on_open(serializer, message):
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

        # Build enriched system prompt with caller context
        extra = f"\n\nCaller ANI: {caller_number}, DNIS: {called_number}"
        if input_vars:
            extra += f"\nSession variables: {json.dumps(input_vars)}"
        await llm.update_instructions(system_prompt + extra)
        logger.info("[on_open] System prompt updated with participant/input_vars")

        # Start LLM session after instructions are set
        await task.queue_frames([LLMRunFrame()])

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

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] on_transcript_update broadcasts ASSISTANT to both
    #          WebSocket and Kafka. User STT handled by observer.
    # ──────────────────────────────────────────────────────────────
    @transcript.event_handler("on_transcript_update")
    async def on_transcript_update(processor, frame):
        for msg in frame.messages:
            if msg.role == "user":
                turn_tracker.record_user_transcription(msg.content)
            elif msg.role == "assistant":
                turn_tracker.record_assistant_response(msg.content)
                # [CHANGE] Broadcast assistant to WebSocket observers
                await broadcaster.broadcast(broadcast_id, "assistant", msg.content)
                # [CHANGE] Publish assistant to Kafka
                await kafka_producer.publish(broadcast_id, "assistant", msg.content)

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Genesys client connected")
        await audio_buffer.start_recording()
        await kafka_producer.publish_audio_stream_event(
            broadcast_id, "stream_started", input_sample_rate=8000
        )
        # LLMRunFrame is queued in on_open after participant data is available

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Genesys client disconnected — finalizing audio upload & dumping session logs")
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

        # Flush any buffered assistant text that hasn't been flushed yet
        # (happens when call drops while bot is still speaking — BotStoppedSpeakingFrame never fires)
        assistant_proc = transcript._assistant_processor
        if assistant_proc and assistant_proc._current_assistant_text_parts:
            logger.info("Flushing pending assistant transcript before logging")
            await assistant_proc._emit_aggregated_assistant_text()

        try:
            result = dump_session_logs(
                turn_tracker=turn_tracker,
                session_id=session_id,
                phone_no=phone_number,
                start_time=start_time,
                end_time=datetime.now(),
                org_id=organization_id,
            )
            logger.info(f"📊 Session log result: {result}")
            logger.info(f"Audio saved: {s3_path}")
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