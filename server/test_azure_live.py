#
# example_azure_voicelive.py
#
# Example: Using Azure Voice Live with Pipecat
#
# pip install azure-ai-voicelive[aiohttp] azure-identity pipecat-ai pipecat-ai[daily]
#

import asyncio
import json
import logging
import os
from datetime import datetime, timezone

from azure.core.credentials import AzureKeyCredential
from azure.ai.voicelive.models import FunctionTool, Tool
from dotenv import load_dotenv

from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.transports.services.daily import DailyParams, DailyTransport

# Import the Azure Voice Live plugin
from azure_voicelive import (
    AzureVoiceLiveConfig,
    AzureVoiceLiveContext,
    AzureVoiceLiveService,
)

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# Define tools / functions
# ─────────────────────────────────────────────────────────────

def get_current_time(args: dict) -> dict:
    """Get the current time."""
    tz_arg = args.get("timezone", "local")
    now = datetime.now(timezone.utc) if tz_arg.lower() == "utc" else datetime.now()
    return {
        "time": now.strftime("%I:%M:%S %p"),
        "date": now.strftime("%A, %B %d, %Y"),
        "timezone": tz_arg,
    }


def get_weather(args: dict) -> dict:
    """Simulated weather lookup."""
    location = args.get("location", "Unknown")
    unit = args.get("unit", "celsius")
    return {
        "location": location,
        "temperature": 22 if unit == "celsius" else 72,
        "unit": unit,
        "condition": "Partly Cloudy",
        "humidity": 65,
    }


# Tool definitions for Voice Live
TOOLS: list[Tool] = [
    FunctionTool(
        name="get_current_time",
        description="Get the current time in a given timezone",
        parameters={
            "type": "object",
            "properties": {
                "timezone": {
                    "type": "string",
                    "description": "Timezone, e.g. 'UTC' or 'local'",
                }
            },
            "required": [],
        },
    ),
    FunctionTool(
        name="get_weather",
        description="Get current weather for a location",
        parameters={
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "City and state, e.g. 'San Francisco, CA'",
                },
                "unit": {
                    "type": "string",
                    "enum": ["celsius", "fahrenheit"],
                },
            },
            "required": ["location"],
        },
    ),
]


# ─────────────────────────────────────────────────────────────
# Example 1: Basic voice assistant (Daily transport)
# ─────────────────────────────────────────────────────────────

async def run_basic_assistant():
    """Basic voice assistant without function calling."""

    # Daily WebRTC transport (replace with your transport)
    transport = DailyTransport(
        room_url=os.getenv("DAILY_ROOM_URL", ""),
        token=os.getenv("DAILY_TOKEN", ""),
        bot_name="Azure Voice Live Bot",
        params=DailyParams(
            audio_in_sample_rate=24000,
            audio_out_sample_rate=24000,
            audio_in_channels=1,
            audio_out_channels=1,
        ),
    )

    # Voice Live configuration
    config = AzureVoiceLiveConfig(
        endpoint=os.getenv("AZURE_VOICELIVE_ENDPOINT", ""),
        model=os.getenv("AZURE_VOICELIVE_MODEL", "gpt-4o"),
        voice="en-US-Ava:DragonHDLatestNeural",
        instructions=(
            "You are a friendly AI assistant. Respond naturally "
            "and conversationally. Keep responses concise."
        ),
        echo_cancellation=True,
        noise_reduction=True,
    )

    credential = AzureKeyCredential(
        os.getenv("AZURE_VOICELIVE_API_KEY", "")
    )

    voicelive = AzureVoiceLiveService(
        config=config,
        credential=credential,
    )

    # Simple pipeline: transport input → Voice Live → transport output
    pipeline = Pipeline([
        transport.input(),
        voicelive,
        transport.output(),
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(allow_interruptions=True),
    )

    runner = PipelineRunner()

    @transport.event_handler("on_first_participant_joined")
    async def on_joined(transport, participant):
        logger.info("Participant joined: %s", participant["id"])
        # Optionally trigger a greeting
        await voicelive.trigger_response()

    @transport.event_handler("on_participant_left")
    async def on_left(transport, participant, reason):
        logger.info("Participant left: %s", participant["id"])
        await task.queue_frame(EndFrame())

    await runner.run(task)


# ─────────────────────────────────────────────────────────────
# Example 2: Voice assistant WITH function calling
# ─────────────────────────────────────────────────────────────

async def run_function_calling_assistant():
    """Voice assistant with function calling support."""

    transport = DailyTransport(
        room_url=os.getenv("DAILY_ROOM_URL", ""),
        token=os.getenv("DAILY_TOKEN", ""),
        bot_name="Azure Voice Live Bot",
        params=DailyParams(
            audio_in_sample_rate=24000,
            audio_out_sample_rate=24000,
            audio_in_channels=1,
            audio_out_channels=1,
        ),
    )

    # Create context with function handlers
    context = AzureVoiceLiveContext(
        instructions=(
            "You are a helpful AI assistant with access to tools. "
            "Use get_current_time when asked about the time. "
            "Use get_weather when asked about weather. "
            "Include function results naturally in your spoken responses."
        ),
        tools=TOOLS,
    )

    # Register function handlers
    context.register_function("get_current_time", get_current_time)
    context.register_function("get_weather", get_weather)

    config = AzureVoiceLiveConfig(
        endpoint=os.getenv("AZURE_VOICELIVE_ENDPOINT", ""),
        model=os.getenv("AZURE_VOICELIVE_MODEL", "gpt-4o"),
        voice="en-US-Ava:DragonHDLatestNeural",
        enable_input_transcription=True,
        tools=TOOLS,
    )

    credential = AzureKeyCredential(
        os.getenv("AZURE_VOICELIVE_API_KEY", "")
    )

    voicelive = AzureVoiceLiveService(
        config=config,
        credential=credential,
        context=context,
    )

    pipeline = Pipeline([
        transport.input(),
        voicelive,
        transport.output(),
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(allow_interruptions=True),
    )

    runner = PipelineRunner()

    @transport.event_handler("on_first_participant_joined")
    async def on_joined(transport, participant):
        await voicelive.trigger_response()

    @transport.event_handler("on_participant_left")
    async def on_left(transport, participant, reason):
        from pipecat.frames.frames import EndFrame
        await task.queue_frame(EndFrame())

    await runner.run(task)


# ─────────────────────────────────────────────────────────────
# Example 3: Using Azure token credential (Entra ID)
# ─────────────────────────────────────────────────────────────

async def run_with_entra_id():
    """Example using Azure Entra ID (keyless) authentication."""
    from azure.identity.aio import DefaultAzureCredential

    credential = DefaultAzureCredential()

    config = AzureVoiceLiveConfig(
        endpoint=os.getenv("AZURE_VOICELIVE_ENDPOINT", ""),
        model="gpt-4o",
        voice="en-US-Ava:DragonHDLatestNeural",
        instructions="You are a helpful assistant.",
    )

    voicelive = AzureVoiceLiveService(
        config=config,
        credential=credential,
    )

    # ... build pipeline as above ...
    print("Entra ID auth configured. Build your pipeline with `voicelive`.")


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    examples = {
        "basic": run_basic_assistant,
        "functions": run_function_calling_assistant,
        "entra": run_with_entra_id,
    }

    choice = sys.argv[1] if len(sys.argv) > 1 else "basic"

    if choice not in examples:
        print(f"Usage: python example_azure_voicelive.py [{' | '.join(examples)}]")
        sys.exit(1)

    print(f"Running '{choice}' example...")
    asyncio.run(examples[choice]())