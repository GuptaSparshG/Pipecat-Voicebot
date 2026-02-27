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
    "azure-voicelive",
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

    # ── Fallback: Ultravox Realtime (integrated STT + LLM + TTS) ─────────
    return _build_ultravox_pipeline(
        ws_transport=ws_transport,
        system_prompt=system_prompt,
        tools_schema=tools_schema,
        initial_message=initial_message,
        voice=voice,
        temperature=temperature,
        after_llm=after_llm,
        after_out=after_out,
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
    if "voicelive" in stt_provider:
        return _build_azure_voicelive(
            ws_transport, system_prompt, tools_list, tools_schema,
            initial_message, voice, temperature, after_llm, after_out,
        )
    # Default → Azure Realtime Beta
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


def _build_azure_voicelive(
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
    from azure.core.credentials import AzureKeyCredential
    from azure_voicelive import (
        AzureVoiceLiveLLMService,
        AzureVoiceLiveVADParams,
        InputParams,
    )

    llm = AzureVoiceLiveLLMService(
        endpoint=os.getenv("AZURE_VOICELIVE_ENDPOINT", ""),
        credential=AzureKeyCredential(os.getenv("AZURE_VOICELIVE_API_KEY", "")),
        model=os.getenv("AZURE_VOICELIVE_MODEL", "gpt-4o"),
        voice=os.getenv("AZURE_VOICELIVE_VOICE", voice),
        instructions=system_prompt,
        tools=tools_list,
        params=InputParams(
            echo_cancellation=True,
            noise_reduction=True,
            noise_reduction_type="azure_deep_noise_suppression",
            enable_input_transcription=True,
            vad=AzureVoiceLiveVADParams(
                threshold=0.9,
                prefix_padding_ms=300,
                silence_duration_ms=500,
            ),
        ),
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


# ─────────────────────────────────────────────────────────────────────────────
# FALLBACK PATH — Ultravox Realtime (integrated STT + LLM + TTS)
# ─────────────────────────────────────────────────────────────────────────────

def _build_ultravox_pipeline(
    ws_transport,
    system_prompt: str,
    tools_schema: ToolsSchema,
    initial_message: str,
    voice: str,
    temperature: float,
    after_llm: list,
    after_out: list,
) -> Tuple[Pipeline, Any]:
    """
    Ultravox Realtime pipeline: single integrated service (STT + LLM + TTS).

    Calls https://api.ultravox.ai/api/calls to obtain a WebSocket join URL,
    then streams bidirectional audio. Tools are registered via register_function()
    after the pipeline is built (same pattern as Azure / Gemini realtime).

    Environment variables:
        ULTRAVOX_API_KEY   — Ultravox API key (required)
        ULTRAVOX_MODEL     — model ID (default: fixie-ai/ultravox)
    """
    from pipecat.services.ultravox.llm import UltravoxRealtimeLLMService, OneShotInputParams
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair,
        LLMUserAggregatorParams,
    )
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams

    # ULTRAVOX_VOICE env var takes priority; the generic config voice (e.g. "coral")
    # is an Azure voice name and will be rejected by the Ultravox API.
    ultravox_voice = os.getenv("ULTRAVOX_VOICE") or voice
    logger.info(f"[pipeline_factory] Ultravox Realtime voice={ultravox_voice!r}")

    params = OneShotInputParams(
        api_key=os.getenv("ULTRAVOX_API_KEY", ""),
        system_prompt=system_prompt,
        model=os.getenv("ULTRAVOX_MODEL", "fixie-ai/ultravox"),
        temperature=temperature,
        extra={"voice": ultravox_voice},  # voice name string (overrides the UUID field)
    )

    llm = UltravoxRealtimeLLMService(
        params=params,
        one_shot_selected_tools=tools_schema,
    )

    @llm.event_handler("on_error")
    async def _on_ultravox_error(svc, error_frame):
        if error_frame.exception:
            logger.error(
                f"[Ultravox] {error_frame.error}: {error_frame.exception}"
            )

    context = LLMContext([{"role": "user", "content": initial_message}])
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
