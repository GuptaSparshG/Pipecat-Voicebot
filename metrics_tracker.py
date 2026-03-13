# """
# metrics_tracker.py
# Per-turn conversation tracking for Pipecat pipelines.
# """

# import datetime
# import json
# import uuid
# from dataclasses import dataclass, field
# from typing import Any, Dict, List, Optional, Union
# from loguru import logger


# @dataclass
# class ConversationTurn:
#     speech_id: str
#     ts: datetime.datetime = field(default_factory=datetime.datetime.now)
#     turn_number: int = 1
#     user_input: str = ""
#     stt_duration: float = 0.0
#     stt_audio_duration: float = 0.0
#     stt_transcription: str = ""
#     llm_ttft: float = 0.0
#     llm_duration: float = 0.0
#     llm_prompt_tokens: int = 0
#     llm_completion_tokens: int = 0
#     llm_prompt_cached_tokens: int = 0
#     llm_total_tokens: int = 0
#     llm_tokens_per_second: float = 0.0
#     llm_response: str = ""
#     tts_ttfb: float = 0.0
#     tts_duration: float = 0.0
#     tts_audio_duration: float = 0.0
#     tts_characters_count: int = 0
#     is_complete: bool = False
#     tool_calls: List[Dict[str, Union[str, dict]]] = field(default_factory=list)

#     def to_dict(self) -> dict:
#         return {
#             "speech_id": self.speech_id,
#             "ts": self.ts.isoformat(),
#             "turn_number": self.turn_number,
#             "user_input": self.user_input,
#             "stt_duration": self.stt_duration,
#             "stt_audio_duration": self.stt_audio_duration,
#             "stt_transcription": self.stt_transcription,
#             "llm_ttft": self.llm_ttft,
#             "llm_duration": self.llm_duration,
#             "llm_prompt_tokens": self.llm_prompt_tokens,
#             "llm_completion_tokens": self.llm_completion_tokens,
#             "llm_prompt_cached_tokens": self.llm_prompt_cached_tokens,
#             "llm_total_tokens": self.llm_total_tokens,
#             "llm_tokens_per_second": self.llm_tokens_per_second,
#             "llm_response": self.llm_response,
#             "tts_ttfb": self.tts_ttfb,
#             "tts_duration": self.tts_duration,
#             "tts_audio_duration": self.tts_audio_duration,
#             "tts_characters_count": self.tts_characters_count,
#             "total_latency": self.llm_ttft + self.tts_ttfb,
#             "tool_calls": self.tool_calls,
#             "is_complete": self.is_complete,
#         }


# class TurnTracker:
#     def __init__(self):
#         self._turns: Dict[str, ConversationTurn] = {}
#         self._turn_number = 0
#         self._pending_tool_calls: List[Dict[str, Any]] = []

#     def _new_turn(self) -> ConversationTurn:
#         self._turn_number += 1
#         sid = str(uuid.uuid4())
#         turn = ConversationTurn(speech_id=sid, turn_number=self._turn_number)
#         self._turns[sid] = turn
#         if self._pending_tool_calls:
#             turn.tool_calls.extend(self._pending_tool_calls)
#             self._pending_tool_calls.clear()
#         return turn

#     def _latest(self) -> Optional[ConversationTurn]:
#         return list(self._turns.values())[-1] if self._turns else None

#     def record_user_transcription(self, text: str) -> ConversationTurn:
#         text = (text or "").strip()
#         if not text:
#             return self._latest() or self._new_turn()
#         latest = self._latest()
#         if latest is None or (latest.user_input and latest.llm_response):
#             turn = self._new_turn()
#         else:
#             turn = latest
#         turn.user_input = text
#         turn.stt_transcription = text
#         logger.info(f"📝 Turn {turn.turn_number} user: '{text[:80]}'")
#         return turn

#     def record_assistant_response(self, text: str) -> Optional[ConversationTurn]:
#         text = (text or "").strip()
#         if not text:
#             return None
#         turn = self._latest()
#         if turn is None:
#             turn = self._new_turn()
#         turn.llm_response = text
#         turn.tts_characters_count = len(text)
#         turn.is_complete = True
#         logger.info(f"🤖 Turn {turn.turn_number} assistant: '{text[:80]}'")
#         return turn

#     def record_tool_call(self, function_name: str, arguments: Any, result: Any):
#         info = {
#             "function_name": function_name,
#             "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments or {}),
#             "result": str(result) if result is not None else "",
#             "timestamp": datetime.datetime.now().isoformat(),
#         }
#         turn = self._latest()
#         if turn:
#             turn.tool_calls.append(info)
#             logger.info(f"🔧 Tool '{function_name}' → turn {turn.turn_number}")
#         else:
#             self._pending_tool_calls.append(info)
#             logger.info(f"🔧 Tool '{function_name}' queued (no turn yet)")

#     def record_usage(self, prompt_tokens=0, completion_tokens=0, cached_tokens=0):
#         turn = self._latest()
#         if turn:
#             turn.llm_prompt_tokens = prompt_tokens
#             turn.llm_completion_tokens = completion_tokens
#             turn.llm_prompt_cached_tokens = cached_tokens
#             turn.llm_total_tokens = prompt_tokens + completion_tokens

#     def record_metrics(self, metrics_data: dict):
#         turn = self._latest()
#         if not turn:
#             return
#         for entry in (metrics_data.get("ttfb") or []):
#             proc = entry.get("processor", "").lower()
#             val = entry.get("value", 0.0)
#             if "llm" in proc:
#                 turn.llm_ttft = val
#             elif "tts" in proc:
#                 turn.tts_ttfb = val
#         for entry in (metrics_data.get("processing") or []):
#             proc = entry.get("processor", "").lower()
#             val = entry.get("value", 0.0)
#             if "llm" in proc:
#                 turn.llm_duration = val
#             elif "tts" in proc:
#                 turn.tts_duration = val
#             elif "stt" in proc:
#                 turn.stt_duration = val

#     def get_all_turns(self) -> List[ConversationTurn]:
#         return list(self._turns.values())

#     def get_transcript(self) -> List[Dict[str, str]]:
#         return [
#             {"user": t.user_input or "", "assistant": t.llm_response or "", "timestamp": t.ts.isoformat()}
#             for t in self._turns.values() if t.user_input or t.llm_response
#         ]


#####


"""
metrics_tracker.py
Per-turn conversation tracking for Pipecat pipelines.
"""

import datetime
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union
from loguru import logger


@dataclass
class ConversationTurn:
    speech_id: str
    ts: datetime.datetime = field(default_factory=datetime.datetime.now)
    turn_number: int = 1
    user_input: str = ""
    stt_duration: float = 0.0
    stt_audio_duration: float = 0.0
    stt_transcription: str = ""
    llm_ttft: float = 0.0
    llm_duration: float = 0.0
    llm_prompt_tokens: int = 0
    llm_completion_tokens: int = 0
    llm_prompt_cached_tokens: int = 0
    llm_total_tokens: int = 0
    llm_tokens_per_second: float = 0.0
    llm_response: str = ""
    tts_ttfb: float = 0.0
    tts_duration: float = 0.0
    tts_audio_duration: float = 0.0
    tts_characters_count: int = 0
    is_complete: bool = False
    tool_calls: List[Dict[str, Union[str, dict]]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "speech_id": self.speech_id,
            "ts": self.ts.isoformat(),
            "turn_number": self.turn_number,
            "user_input": self.user_input,
            "stt_duration": self.stt_duration,
            "stt_audio_duration": self.stt_audio_duration,
            "stt_transcription": self.stt_transcription,
            "llm_ttft": self.llm_ttft,
            "llm_duration": self.llm_duration,
            "llm_prompt_tokens": self.llm_prompt_tokens,
            "llm_completion_tokens": self.llm_completion_tokens,
            "llm_prompt_cached_tokens": self.llm_prompt_cached_tokens,
            "llm_total_tokens": self.llm_total_tokens,
            "llm_tokens_per_second": self.llm_tokens_per_second,
            "llm_response": self.llm_response,
            "tts_ttfb": self.tts_ttfb,
            "tts_duration": self.tts_duration,
            "tts_audio_duration": self.tts_audio_duration,
            "tts_characters_count": self.tts_characters_count,
            "total_latency": self.llm_ttft + self.tts_ttfb,
            "tool_calls": self.tool_calls,
            "is_complete": self.is_complete,
        }


class TurnTracker:
    def __init__(self):
        self._turns: Dict[str, ConversationTurn] = {}
        self._turn_number = 0
        self._pending_tool_calls: List[Dict[str, Any]] = []

    def _new_turn(self) -> ConversationTurn:
        self._turn_number += 1
        sid = str(uuid.uuid4())
        turn = ConversationTurn(speech_id=sid, turn_number=self._turn_number)
        self._turns[sid] = turn
        if self._pending_tool_calls:
            turn.tool_calls.extend(self._pending_tool_calls)
            self._pending_tool_calls.clear()
        return turn

    def _latest(self) -> Optional[ConversationTurn]:
        return list(self._turns.values())[-1] if self._turns else None

    def record_user_transcription(self, text: str) -> ConversationTurn:
        text = (text or "").strip()
        if not text:
            return self._latest() or self._new_turn()
        latest = self._latest()
        # Create a new turn if:
        # - No turns exist yet
        # - The latest turn already has a user_input (interrupted turn or next turn)
        # - The latest turn has a bot greeting (llm_response set, no user_input yet)
        #   — preserve the greeting as its own turn, start fresh for the user
        if latest is None or latest.user_input or latest.llm_response:
            turn = self._new_turn()
        else:
            turn = latest
        turn.user_input = text
        turn.stt_transcription = text
        logger.info(f"📝 Turn {turn.turn_number} user: '{text[:80]}'")
        return turn

    def record_assistant_response(self, text: str) -> Optional[ConversationTurn]:
        text = (text or "").strip()
        if not text:
            return None
        turn = self._latest()
        if turn is None:
            turn = self._new_turn()
        turn.llm_response = text
        turn.tts_characters_count = len(text)
        turn.is_complete = True
        logger.info(f"🤖 Turn {turn.turn_number} assistant: '{text[:80]}'")
        return turn

    def record_tool_call(self, function_name: str, arguments: Any, result: Any):
        info = {
            "function_name": function_name,
            "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments or {}),
            "result": str(result) if result is not None else "",
            "timestamp": datetime.datetime.now().isoformat(),
        }
        turn = self._latest()
        if turn:
            turn.tool_calls.append(info)
            logger.info(f"🔧 Tool '{function_name}' → turn {turn.turn_number}")
        else:
            self._pending_tool_calls.append(info)
            logger.info(f"🔧 Tool '{function_name}' queued (no turn yet)")

    def record_llm_usage(self, prompt_tokens=0, completion_tokens=0, cached_tokens=0):
        turn = self._latest()
        if turn:
            turn.llm_prompt_tokens = prompt_tokens
            turn.llm_completion_tokens = completion_tokens
            turn.llm_prompt_cached_tokens = cached_tokens
            turn.llm_total_tokens = prompt_tokens + completion_tokens

    def record_ttfb(self, processor: str, value: float):
        turn = self._latest()
        if not turn:
            return
        p = processor.lower()
        if "llm" in p:
            turn.llm_ttft = value
        elif "tts" in p:
            turn.tts_ttfb = value

    def record_processing(self, processor: str, value: float):
        turn = self._latest()
        if not turn:
            return
        p = processor.lower()
        if "llm" in p:
            turn.llm_duration = value
        elif "tts" in p:
            turn.tts_duration = value
        elif "stt" in p:
            turn.stt_duration = value

    def get_all_turns(self) -> List[ConversationTurn]:
        return list(self._turns.values())

    def get_transcript(self) -> List[Dict[str, str]]:
        return [
            {"user": t.user_input or "", "assistant": t.llm_response or "", "timestamp": t.ts.isoformat()}
            for t in self._turns.values() if t.user_input or t.llm_response
        ]