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
from pipecat.frames.frames import InputAudioRawFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class AudioInputGate(FrameProcessor):
    """Gate that blocks InputAudioRawFrame from reaching the LLM until explicitly opened.

    Sits between ws_transport.input() and ctx.user() in the pipeline.
    audio_in_enabled stays True on the transport so Azure VoiceLive session initialises
    normally — frames are dropped here, after the transport queue is created.
    """

    def __init__(self):
        super().__init__()
        self._open = False

    def open(self):
        self._open = True
        logger.info("[AudioInputGate] opened — user audio now reaches LLM")

    def close(self):
        self._open = False
        logger.info("[AudioInputGate] closed — user audio blocked from LLM")

    async def process_frame(self, frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame) and not self._open:
            return  # drop silently
        await self.push_frame(frame, direction)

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
    connect_gate=None,
    audio_gate: Optional["AudioInputGate"] = None,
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
        connect_gate=connect_gate,
        audio_gate=audio_gate,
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
    connect_gate=None,
    audio_gate=None,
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
            connect_gate=connect_gate,
            audio_gate=audio_gate,
        )
    # Default → Azure Realtime Beta
    return _build_azure_realtime(
        ws_transport, system_prompt, tools_list, tools_schema,
        initial_message, voice, temperature, after_llm, after_out,
        audio_gate=audio_gate,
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
    audio_gate=None,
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

    audio_input_nodes = [ws_transport.input()]
    if audio_gate is not None:
        audio_input_nodes.append(audio_gate)

    pipeline = Pipeline(
        audio_input_nodes + [ctx.user(), llm]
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
    connect_gate=None,
    audio_gate=None,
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
            transcription_model="azure-speech", #### azure-speech , whisper-1, gpt-4o-transcribe, gpt-4o-mini-transcribe, gpt-4o-transcribe-diarize, azure-fast-transcription, azure-speech, mai-transcribe-1
            # transcription_language="en-IN,hi-IN",
            transcription_language="en-IN,es-ES",
            # transcription_phrase_list=[
            #     # Individual letters — each spoken as its name
            #     "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M",
            #     "N", "O", "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z",
            #     # Digits spoken one at a time
            #     "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
            #     # NATO phonetic alphabet
            #     "Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel",
            #     "India", "Juliet", "Kilo", "Lima", "Mike", "November", "Oscar", "Papa",
            #     "Quebec", "Romeo", "Sierra", "Tango", "Uniform", "Victor", "Whiskey",
            #     "Xray", "Yankee", "Zulu",
            #     # Common confusable pairs — reinforce distinct forms
            #     "Bee", "Pee", "Em", "En", "Tee", "Dee", "Vee", "Ef", "Es",
            #     # PNR context
            #     "PNR", "IndiGo",
            #     # Flight number prefix — IndiGo uses 6E (e.g. 6E320, 6E2341)
            #     "6E", "Six E", "IndiGo flight",
            #     # Common Indian last names — North Indian / Hindi belt
            #     "Sharma", "Singh", "Kumar", "Verma", "Gupta", "Agarwal", "Agrawal",
            #     "Mishra", "Pandey", "Joshi", "Tiwari", "Trivedi", "Shukla", "Dwivedi",
            #     "Yadav", "Srivastava", "Srivastav", "Chaudhary", "Chaudhuri", "Chauhan",
            #     "Rajput", "Thakur", "Dubey", "Pathak", "Upadhyay", "Bajpai", "Dixit",
            #     "Saxena", "Awasthi", "Soni", "Rastogi", "Kapoor", "Arora", "Bhatia",
            #     "Malhotra", "Mehra", "Khanna", "Chopra", "Anand", "Nanda", "Chandra",
            #     # Punjabi
            #     "Kaur", "Gill", "Sidhu", "Grewal", "Sandhu", "Bains", "Dhaliwal",
            #     "Mann", "Randhawa", "Bajwa", "Sekhon", "Dhillon", "Khatri", "Sethi",
            #     # Gujarati / Rajasthani
            #     "Patel", "Shah", "Desai", "Mehta", "Modi", "Gandhi", "Parikh",
            #     "Jain", "Trivedi", "Sheth", "Doshi", "Bhatt", "Vyas", "Pandya",
            #     "Solanki", "Rathod", "Rathore", "Chauhan", "Choksi",
            #     # Marathi
            #     "Patil", "Kulkarni", "More", "Jadhav", "Shinde", "Pawar", "Bhosale",
            #     "Naik", "Gaikwad", "Salve", "Mane", "Rane", "Deshpande", "Joshi",
            #     "Chitnis", "Sathe", "Karnik", "Gokhale", "Phadke",
            #     # Bengali
            #     "Chatterjee", "Mukherjee", "Banerjee", "Chakraborty", "Chakrabarti",
            #     "Ghosh", "Bose", "Das", "Sen", "Roy", "Datta", "Dey", "Pal",
            #     "Biswas", "Majumdar", "Sarkar", "Bhattacharya", "Ganguly", "Mitra",
            #     # South Indian — Telugu
            #     "Reddy", "Rao", "Naidu", "Sharma", "Varma", "Raju", "Babu",
            #     "Prasad", "Nair", "Krishna", "Murthy", "Chandra", "Sekhar",
            #     # South Indian — Tamil / Kannada / Malayalam
            #     "Iyer", "Iyengar", "Pillai", "Menon", "Nambiar", "Namboothiri",
            #     "Krishnan", "Rajan", "Subramaniam", "Venkataraman", "Balakrishnan",
            #     "Ramachandran", "Venkatesh", "Srinivasan", "Natarajan", "Sundaram",
            #     "Gowda", "Hegde", "Shetty", "Kamath", "Bhat", "Prabhu",
            #     # Sindhi / Kashmiri / Other
            #     "Advani", "Wadhwa", "Mirpuri", "Punjabi", "Thadani", "Mulchandani",
            #     "Mattoo", "Dhar", "Koul", "Bhat", "Raina", "Pandit", "Handoo",
            # ],
            # input_language="en-IN,hi-IN",        # ← REMOVE — SDK rejects it, causes fallback chain
            input_audio_format="pcm16",             # ← ADD
            input_audio_sampling_rate=16000,  #16000      # 16000← ADD — native 16kHz for Genesys
            remove_filler_words=False,
            # eou_threshold="low",  # was "low" — cut off mid-sentence PNR dictation; "medium" waits for natural pauses
            # eou_timeout=2,       #1    # was 1s — give users 2s to complete thought before turn ends
            # vad=AzureVoiceLiveVADParams(
            #     threshold=0.3,           # was 0.3 — triggered on background noise/echo; 0.5 requires real voice energy
            #     prefix_padding_ms=800,
            #     silence_duration_ms=1000, #800 was 600 — slightly longer than eou_timeout to avoid race condition
            #     speech_duration_ms=10,  # was 10ms — caught single noise bursts; 100ms requires sustained speech
            # ),
            eou_threshold="low",
            eou_timeout=1,
            vad=AzureVoiceLiveVADParams(
                threshold=0.3,
                prefix_padding_ms=800,
                silence_duration_ms=400,
                speech_duration_ms=10,
            ),
        ),
        start_audio_paused=False,  # let _create_initial_response auto-fire after session ready (or after reconnect)
        temperature=0.2,
    )

    if connect_gate is not None:
        llm._connect_gate = connect_gate  # delay _connect() until on_open has set the correct instructions

    context = OpenAILLMContext(
        [{"role": "user", "content": initial_message}],
        tools_schema,
    )
    ctx = llm.create_context_aggregator(context)

    audio_input_nodes = [ws_transport.input()]
    if audio_gate is not None:
        audio_input_nodes.append(audio_gate)  # gate sits before ctx.user() — blocks user audio from reaching LLM

    pipeline = Pipeline(
        audio_input_nodes + [ctx.user(), llm]
        + after_llm
        + [ws_transport.output()]
        + after_out
        + [ctx.assistant()]
    )
    return pipeline, llm
