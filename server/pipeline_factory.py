"""
Dynamic pipecat pipeline factory.

Supported providers
  REALTIME  (integrated STT + LLM + TTS):
    "Azure-Realtime"   → AzureRealtimeBetaLLMService
    "Gemini-Realtime"  → GeminiMultimodalLiveLLMService

  CLASSIC  (separate services — 2-tier):
    "Ultravox"         → UltravoxSTTService (handles audio→text+LLM) + Sarvam TTS

Decision: architecture == "REALTIME" AND stt in realtime set AND llm/tts empty
             → realtime path
          everything else
             → Ultravox classic path

Environment variables
  AZURE_REALTIME_API_KEY, AZURE_REALTIME_BASE_URL   # Azure Realtime
  GOOGLE_API_KEY                                     # Gemini Realtime
  ULTRAVOX_API_URL                                   # Ultravox hosted model
  SARVAM_API_KEY                                     # Sarvam TTS (classic path)
  model_voice                                        # TTS / realtime voice override
"""

import os
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.processors.frame_processor import FrameProcessor

# ── Realtime-integrated provider names ────────────────────────────────────────
_REALTIME_STT = frozenset({
    "azure-realtime",
    "azure-realtime-mini",
    "openai-realtime",
    "gemini-live",
    "gemini-realtime",
})


# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC ENTRY POINT
# ─────────────────────────────────────────────────────────────────────────────

def build_pipeline_from_config(
    config: Dict[str, Any],
    ws_transport,
    system_prompt: str,
    tools_list: List[dict],
    tools_schema: ToolsSchema,
    initial_message: str,
    after_llm_processors: Optional[List[FrameProcessor]] = None,
    after_output_processors: Optional[List[FrameProcessor]] = None,
    tool_dispatcher=None,
) -> Tuple[Pipeline, Any]:
    """
    Build the correct pipeline based on the Redis config.

    Parameters
    ----------
    config
        Full config dict from Redis or indigo_default.json.
        Shape: {"config": {...}, "model_config": {...}, "tools": [...]}
    ws_transport
        FastAPIWebsocketTransport already created by the caller.
    system_prompt
        System prompt with {{TODAY_DATE}} already substituted.
    tools_list
        OpenAI-format tool dicts — fed into SessionProperties.tools (realtime)
        or converted to Ultravox format (classic).
    tools_schema
        ToolsSchema for OpenAILLMContext (realtime path only).
    initial_message
        Greeting / first trigger placed in the LLM context.
    after_llm_processors
        Processors injected after the LLM / STT node.
        Typical: [MetricsCollector, transcript.user()]
    after_output_processors
        Processors injected after ws_transport.output().
        Typical: [AudioBufferProcessor, transcript.assistant()]
    tool_dispatcher
        Sync callable (name, args) -> dict for Ultravox classic path.
        Ignored for realtime providers (use register_function() instead).

    Returns
    -------
    (Pipeline, service)
        - For realtime: service is the LLMService — call register_function() on it.
        - For Ultravox: service is UltravoxSTTService — tools + dispatcher are
          wired at init time; register_function() is NOT available.
    """
    model_cfg = config.get("model_config", {})
    agent_cfg  = config.get("config", {})
    model_obj  = agent_cfg.get("model", {})

    architecture = model_obj.get("architecture", "REALTIME").upper()
    stt_provider = model_cfg.get("stt", "").strip().lower()
    llm_provider = model_cfg.get("llm", "").strip().lower()
    tts_provider = model_cfg.get("tts", "").strip().lower()

    voice       = agent_cfg.get("voice", os.getenv("model_voice", "coral"))
    temperature = float(agent_cfg.get("temperature", 0.8))
    language    = agent_cfg.get("defaultLanguage", "en-IN")

    logger.info(
        f"[pipeline_factory] arch={architecture}  "
        f"stt={stt_provider or '—'}  "
        f"llm={llm_provider or '—'}  "
        f"tts={tts_provider or '—'}"
    )

    after_llm = after_llm_processors or []
    after_out = after_output_processors or []

    # ── Realtime: single integrated service ───────────────────────────────
    if (
        architecture == "REALTIME"
        and stt_provider in _REALTIME_STT
        and not llm_provider
        and not tts_provider
    ):
        return _build_realtime_pipeline(
            stt_provider=stt_provider,
            ws_transport=ws_transport,
            system_prompt=system_prompt,
            tools_list=tools_list,
            tools_schema=tools_schema,
            initial_message=initial_message,
            voice=voice,
            temperature=temperature,
            after_llm=after_llm,
            after_out=after_out,
        )

    # ── Classic: Ultravox (audio→LLM) + Sarvam TTS ───────────────────────
    return _build_ultravox_pipeline(
        ws_transport=ws_transport,
        system_prompt=system_prompt,
        tools_list=tools_list,
        voice=voice,
        language=language,
        after_llm=after_llm,
        after_out=after_out,
        tool_dispatcher=tool_dispatcher,
    )


# ─────────────────────────────────────────────────────────────────────────────
# REALTIME PATH
# ─────────────────────────────────────────────────────────────────────────────

def _build_realtime_pipeline(
    stt_provider: str,
    ws_transport,
    system_prompt: str,
    tools_list: list,
    tools_schema: ToolsSchema,
    initial_message: str,
    voice: str,
    temperature: float,
    after_llm: list,
    after_out: list,
) -> Tuple[Pipeline, Any]:
    if "gemini" in stt_provider:
        return _build_gemini_realtime(
            ws_transport, system_prompt, tools_list, tools_schema,
            initial_message, voice, temperature, after_llm, after_out,
        )
    # Default → Azure Realtime
    return _build_azure_realtime(
        ws_transport, system_prompt, tools_list, tools_schema,
        initial_message, voice, temperature, after_llm, after_out,
    )


def _build_azure_realtime(
    ws_transport,
    system_prompt: str,
    tools_list: list,
    tools_schema: ToolsSchema,
    initial_message: str,
    voice: str,
    temperature: float,
    after_llm: list,
    after_out: list,
) -> Tuple[Pipeline, Any]:
    from pipecat.services.openai_realtime_beta import (
        AzureRealtimeBetaLLMService,
        InputAudioNoiseReduction,
        InputAudioTranscription,
        SessionProperties,
        TurnDetection,
    )

    session_props = SessionProperties(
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
        voice=voice,
        session_properties=session_props,
        start_audio_paused=False,
        temperature=temperature,
    )

    context = OpenAILLMContext(
        [{"role": "user", "content": initial_message}],
        tools_schema,
    )
    ctx = llm.create_context_aggregator(context)

    pipeline = Pipeline(
        [ws_transport.input(), ctx.user(), llm]
        + after_llm
        + [ws_transport.output()]
        + after_out
        + [ctx.assistant()]
    )
    return pipeline, llm


def _build_gemini_realtime(
    ws_transport,
    system_prompt: str,
    tools_list: list,
    tools_schema: ToolsSchema,
    initial_message: str,
    voice: str,
    temperature: float,
    after_llm: list,
    after_out: list,
) -> Tuple[Pipeline, Any]:
    try:
        from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
        from pipecat.processors.aggregators.llm_context import LLMContext
        from pipecat.processors.aggregators.llm_response_universal import (
            LLMContextAggregatorPair,
            LLMUserAggregatorParams,
        )
        from pipecat.audio.vad.silero import SileroVADAnalyzer
        from pipecat.audio.vad.vad_analyzer import VADParams
    except ImportError as e:
        raise ImportError(
            f"Gemini Live requires pipecat-ai[google,silero]. "
            f"Install: pip install 'pipecat-ai[google,silero]'\n{e}"
        )

    llm = GeminiLiveLLMService(
        api_key=os.getenv("GOOGLE_API_KEY"),
        voice_id="Aoede",  # Puck, Charon, Kore, Fenrir, Aoede=voice,
        system_instruction=system_prompt,
        tools=tools_schema,
    )

    context = LLMContext(
        [{"role": "user", "content": initial_message}],
    )
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.5))
        ),
    )

    pipeline = Pipeline(
        [ws_transport.input(), user_aggregator, llm]
        + after_llm
        + [ws_transport.output()]
        + after_out
        + [assistant_aggregator]
    )
    return pipeline, llm


# ─────────────────────────────────────────────────────────────────────────────
# CLASSIC PATH — Ultravox (audio→LLM) + Sarvam TTS
# ─────────────────────────────────────────────────────────────────────────────

def _build_ultravox_pipeline(
    ws_transport,
    system_prompt: str,
    tools_list: list,
    voice: str,
    language: str,
    after_llm: list,
    after_out: list,
    tool_dispatcher=None,
) -> Tuple[Pipeline, Any]:
    """
    2-tier pipeline: Ultravox (processes audio → text) + Sarvam TTS.

    Ultravox handles STT + LLM in one step. Tools are passed at init time
    (converted to OpenAI parallel-function-call format). Tool handlers are
    wired via tool_dispatcher — NOT via register_function().
    """
    from plugins.ultravox.final_audio_stt import UltravoxSTTService
    from plugins.sarvam.tts import SarvamTTSService

    # Ultravox expects tools as {"type": "function", "function": {name, desc, params}}
    ultravox_tools = [
        {
            "type": "function",
            "function": {
                "name": t.get("name", ""),
                "description": t.get("description", ""),
                "parameters": t.get("parameters", {}),
            },
        }
        for t in tools_list
        if t.get("type") == "function"
    ]

    stt_llm = UltravoxSTTService(
        api_url=os.getenv("ULTRAVOX_API_URL", "http://localhost:5000/v1/chat/completions"),
        system_prompt=system_prompt,
        tools=ultravox_tools if ultravox_tools else None,
        tool_dispatcher=tool_dispatcher,
    )

    tts = SarvamTTSService(
        api_key=os.getenv("SARVAM_API_KEY"),
        voice_id=voice,
    )

    # Layout: input → ultravox → [after_llm] → tts → output → [after_out]
    pipeline = Pipeline(
        [ws_transport.input(), stt_llm]
        + after_llm
        + [tts, ws_transport.output()]
        + after_out
    )
    return pipeline, stt_llm
