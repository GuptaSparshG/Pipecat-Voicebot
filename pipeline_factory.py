"""
Dynamic pipecat pipeline factory.

Supported providers (REALTIME — integrated STT + LLM + TTS):
  "Azure-Realtime"   → AzureRealtimeBetaLLMService
  "Gemini-Realtime"  → GeminiMultimodalLiveLLMService
  "Azure-VoiceLive"  → AzureVoiceLiveLLMService

Environment variables
  AZURE_REALTIME_API_KEY, AZURE_REALTIME_BASE_URL   # Azure Realtime
  GOOGLE_API_KEY                                     # Gemini Realtime
  model_voice                                        # realtime voice override
"""

import os
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.processors.frame_processor import FrameProcessor

# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC ENTRY POINT
# ─────────────────────────────────────────────────────────────────────────────

def build_pipeline_from_config(
    config: Dict[str, Any],
    voice:str,
    ws_transport,
    system_prompt: str,
    tools_list: List[dict],
    tools_schema: ToolsSchema,
    initial_message: str,
    after_llm_processors: Optional[List[FrameProcessor]] = None,
    after_output_processors: Optional[List[FrameProcessor]] = None,
) -> Tuple[Pipeline, Any]:
    """
    Build the correct realtime pipeline based on the Redis config.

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
        OpenAI-format tool dicts — fed into SessionProperties.tools.
    tools_schema
        ToolsSchema for OpenAILLMContext.
    initial_message
        Greeting / first trigger placed in the LLM context.
    after_llm_processors
        Processors injected after the LLM node.
        Typical: [MetricsCollector, transcript.user()]
    after_output_processors
        Processors injected after ws_transport.output().
        Typical: [AudioBufferProcessor, transcript.assistant()]

    Returns
    -------
    (Pipeline, service)
        service is the LLMService — call register_function() on it.
    """

    model_cfg = config.get("model_config", {})
    agent_cfg  = config.get("config", {})
    model_obj  = agent_cfg.get("model", {})

    architecture = model_obj.get("architecture", "REALTIME").upper()
    stt_provider = model_cfg.get("stt", "").strip().lower()
    llm_provider = model_cfg.get("llm", "").strip().lower()
    tts_provider = model_cfg.get("tts", "").strip().lower()

    voice       = voice if voice else agent_cfg.get("voice", os.getenv("model_voice", "coral"))
    temperature = float(agent_cfg.get("temperature", 0.2))

    logger.info(
        f"[pipeline_factory] arch={architecture}  "
        f"stt={stt_provider or '—'}  "
        f"llm={llm_provider or '—'}  "
        f"tts={tts_provider or '—'}"
    )

    after_llm = after_llm_processors or []
    after_out = after_output_processors or []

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

    # llm = AzureVoiceLiveLLMService(
    #     endpoint=os.getenv("AZURE_VOICELIVE_ENDPOINT", ""),
    #     credential=AzureKeyCredential(os.getenv("AZURE_VOICELIVE_API_KEY", "")),
    #     model=os.getenv("AZURE_VOICELIVE_MODEL", "gpt-4o"),
    #     voice=voice,
    #     instructions=system_prompt,
    #     tools=tools_list,
    #     params=InputParams(
    #         echo_cancellation=True,
    #         echo_cancellation_type="server_echo_cancellation", 
    #         noise_reduction=True,
    #         turn_detection_type="azure_semantic_vad_multilingual", ##### Added New 
    #         noise_reduction_type="azure_deep_noise_suppression",
    #         enable_input_transcription=True,
    #         transcription_model="azure-speech", 
    #         # input_transcription_model="whisper-1", 
    #         transcription_language="en-IN,hi-IN",  
    #         input_language="en-IN,hi-IN",
    #         # input_transcription_language="en-IN,hi-IN",
    #                 # EOU Detection — the key addition
    #         remove_filler_words=False,
    #         eou_threshold=0.01,      # very conservative — waits for complete sentences
    #         eou_timeout=2,           # max 2 seconds before forcing turn end
    #         vad=AzureVoiceLiveVADParams(
    #             threshold=0.8,## 0.9
    #             prefix_padding_ms=600,##300
    #             silence_duration_ms=1200,
    #         ),
    #     ),
    #     start_audio_paused=False,
    #     temperature=0.2,
    #     # temperature=temperature,
    # )


    llm = AzureVoiceLiveLLMService(
        endpoint=os.getenv("AZURE_VOICELIVE_ENDPOINT", ""),
        credential=AzureKeyCredential(os.getenv("AZURE_VOICELIVE_API_KEY", "")),
        model=os.getenv("AZURE_VOICELIVE_MODEL", "gpt-4o"),
        voice=voice,
        instructions=system_prompt,
        tools=tools_list,
        params=InputParams(
            echo_cancellation=True,
            echo_cancellation_type="server_echo_cancellation", 
            noise_reduction=True,
            turn_detection_type="azure_semantic_vad_multilingual",
            noise_reduction_type="azure_deep_noise_suppression",
            enable_input_transcription=True,
            transcription_model="gpt-4o-transcribe", #### azure-speech , whisper-1, gpt-4o-transcribe, gpt-4o-mini-transcribe, gpt-4o-transcribe-diarize, azure-fast-transcription, azure-speech, mai-transcribe-1
            transcription_prompt="""
                The speaker will speak in Hindi and English (Hinglish). 
                1. IMPORTANT: Even if the speaker is speaking Hindi, ALWAYS transcribe alphanumeric codes and numbers in English (e.g., B-4-W-B-S-R, 0-9).
                2. For any digits, use Arabic numerals (0, 1, 2, 3) instead of words.
                3. Use hyphens for all alphanumeric strings.
                4. Make sure listen user input clearly.
                """,
            # input_language="en-IN,hi-IN",        # ← REMOVE — SDK rejects it, causes fallback chain
            input_audio_format="pcm16",             # ← ADD
            input_audio_sampling_rate=16000,        # ← ADD — native 16kHz for Genesys
            remove_filler_words=False,
            eou_threshold="low",#### low, medium, default, high
            eou_timeout=1,
            vad=AzureVoiceLiveVADParams(
                threshold=0.3, ##0.5 ,0.7  0.8                   # ← lowered from 0.8 — EOU handles the smart part
                prefix_padding_ms=600,##600
                silence_duration_ms=600, ###500 ,600           # ← lowered from 1200 — EOU prevents premature cuts
                speech_duration_ms=10,
            ),
        ),
        start_audio_paused=False,
        temperature=0.2,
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
