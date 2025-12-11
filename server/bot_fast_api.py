#
# Copyright (c) 2025, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#
import os
import sys

from dotenv import load_dotenv
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

from plugins import SarvamTTSService, UltravoxSTTService
from tools import ALL_TOOLS, tool_dispatcher

load_dotenv(override=True)

logger.remove(0)
logger.add(sys.stderr, level="DEBUG")

# Validate required environment variables
for var in ["HF_TOKEN", "SARVAM_API_KEY", "SARVAM_VOICE_ID"]:
    if not os.getenv(var):
        raise EnvironmentError(f"Environment variable {var} not set!")

# Initialize services
ultravox_processor = None
sarvam_service = None

try:
    logger.info("Initializing UltravoxSTTService...")

    ultravox_processor = UltravoxSTTService(
        api_url="http://154.201.127.0:5000/v1/chat/completions",
        model_name="self-hosted",
        temperature=0.1,
        max_tokens=300,
        tools=ALL_TOOLS,
        tool_dispatcher=tool_dispatcher,
    )

    logger.info("UltravoxSTTService initialized successfully with tools.")

    logger.info("Initializing SarvamTTSService...")

    sarvam_service = SarvamTTSService(
        api_key=os.getenv("SARVAM_API_KEY", ""),
        voice_id=os.getenv("SARVAM_VOICE_ID", ""),
    )

    logger.info("SarvamTTSService initialized successfully.")

except Exception as e:
    logger.error(f"Exception while initializing services: {e}", exc_info=True)
    raise


async def run_bot(websocket_client, audio_in_sample_rate=16000, audio_out_sample_rate=16000):
    ws_transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            transcription_enabled=False,
            vad_enabled=True,
            # vad_analyzer=SileroVADAnalyzer(),
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
            vad_audio_passthrough=True,
            serializer=ProtobufFrameSerializer(),
            audio_in_sample_rate=audio_in_sample_rate,
            audio_out_sample_rate=audio_out_sample_rate
        ),
    )

    # llm = GeminiMultimodalLiveLLMService(
    #     api_key=os.getenv("GOOGLE_API_KEY"),
    #     voice_id="Puck",  # Aoede, Charon, Fenrir, Kore, Puck
    #     transcribe_model_audio=True,
    #     system_instruction=SYSTEM_INSTRUCTION,
    # )

    # context = OpenAILLMContext(
    #     [
    #         {
    #             "role": "user",
    #             "content": "Start by greeting the user warmly and introducing yourself.",
    #         }
    #     ],
    # )
    # context_aggregator = llm.create_context_aggregator(context)

    # RTVI events for Pipecat client UI
    rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

    pipeline = Pipeline(
        [
            ws_transport.input(),
            # context_aggregator.user(),
            rtvi,
            ultravox_processor,
            sarvam_service, 
            # elevenlabs_service,
            # llm,  # LLM
            ws_transport.output(),
            # context_aggregator.assistant(),
        ]
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            allow_interruptions=True,
            enable_metrics=True,
            enable_tool_calling=True,
            enable_usage_metrics=True,
        ),
        observers=[RTVIObserver(rtvi)],
    )

    @rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        logger.info("Pipecat client ready.")
        await rtvi.set_bot_ready()
        # Kick off the conversation.
        await task.queue_frames([LLMRunFrame()])

    @ws_transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Pipecat Client connected")

    @ws_transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Pipecat Client disconnected")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)

    await runner.run(task)