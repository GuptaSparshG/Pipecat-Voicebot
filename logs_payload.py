"""
logs_payload.py
Builds & POSTs the session log payload.
"""

import json
import os
import requests
from datetime import datetime
from typing import Any, Dict, List, Optional, Union
from loguru import logger

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

LOGGER_URL = os.getenv("LOGGER_URL", "")


def _round(val, n=3):
    try:
        return round(float(val), n)
    except Exception:
        return val


def _sanitize(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if v is None:
                continue
            sv = _sanitize(v)
            if isinstance(sv, dict) and not sv:
                continue
            out[k] = sv
        return out
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, float):
        return _round(obj)
    return obj


def dump_session_logs(
    turn_tracker,
    session_id: str = "",
    phone_no: str = "",
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    org_id: str = "",
    context_transcript: Optional[List[dict]] = None,
    intents: Optional[Dict[str, List[dict]]] = None,
    dry_run: bool = False,
    human_transfer: bool = False,
    call_outcome: Optional[str] = None,
    transfer_reason: Optional[str] = None,
    transfer_reason_category: Optional[str] = None,
) -> Union[str, dict]:

    url = LOGGER_URL
    now = datetime.utcnow()
    start_time = start_time or now
    end_time = end_time or now
    ts_str = now.strftime("%Y%m%d_%H%M%S")

    all_turns = turn_tracker.get_all_turns()

    transcript_detailed = []
    agg = dict(total_stt_duration=0.0, total_llm_duration=0.0, total_tts_duration=0.0,
               total_latency=0.0, total_prompt_tokens=0, total_completion_tokens=0, total_tts_characters=0)

    turns_list = []
    for idx, turn in enumerate(all_turns, 1):
        t = turn.to_dict()
        stt_d = float(t.get("stt_duration", 0))
        llm_d = float(t.get("llm_duration", 0))
        tts_d = float(t.get("tts_duration", 0))
        pt = int(t.get("llm_prompt_tokens", 0))
        ct = int(t.get("llm_completion_tokens", 0))
        tc = int(t.get("tts_characters_count", 0))
        lat = float(t.get("total_latency", stt_d + llm_d + tts_d))

        agg["total_stt_duration"] += stt_d
        agg["total_llm_duration"] += llm_d
        agg["total_tts_duration"] += tts_d
        agg["total_latency"] += lat
        agg["total_prompt_tokens"] += pt
        agg["total_completion_tokens"] += ct
        agg["total_tts_characters"] += tc

        transcript_detailed.append({
            "turn_number": str(idx),
            "speech_id": t.get("speech_id", ""),
            "timestamp": t.get("ts", ""),
            "user_input": {
                "text": t.get("user_input", ""),
                "stt_duration": _round(stt_d),
                "stt_audio_duration": _round(float(t.get("stt_audio_duration", 0))),
                "stt_transcription": t.get("stt_transcription", ""),
            },
            "llm_processing": {
                "response": t.get("llm_response", ""),
                "ttft": _round(float(t.get("llm_ttft", 0))),
                "duration": _round(llm_d),
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "prompt_cached_tokens": int(t.get("llm_prompt_cached_tokens", 0)),
                "total_tokens": int(t.get("llm_total_tokens", pt + ct)),
                "tokens_per_second": _round(float(t.get("llm_tokens_per_second", 0))),
            },
            "tts_output": {
                "synthesized_text": t.get("llm_response", ""),
                "ttfb": _round(float(t.get("tts_ttfb", 0))),
                "duration": _round(tts_d),
                "audio_duration": _round(float(t.get("tts_audio_duration", 0))),
                "characters_count": tc,
            },
            "performance": {"total_latency": _round(lat)},
            "tool_calls": t.get("tool_calls", []),
        })

        turns_list.append({
            "turn_number": t.get("turn_number"),
            "speech_id": t.get("speech_id"),
            "stt": {"duration": stt_d, "audio_duration": float(t.get("stt_audio_duration", 0)),
                     "transcription": t.get("stt_transcription", "")},
            "llm": {"ttft": float(t.get("llm_ttft", 0)), "duration": llm_d, "prompt_tokens": pt,
                     "completion_tokens": ct, "prompt_cached_tokens": int(t.get("llm_prompt_cached_tokens", 0)),
                     "total_tokens": int(t.get("llm_total_tokens", 0)),
                     "tokens_per_second": float(t.get("llm_tokens_per_second", 0)),
                     "response": t.get("llm_response", "")},
            "tts": {"ttfb": float(t.get("tts_ttfb", 0)), "duration": tts_d,
                     "audio_duration": float(t.get("tts_audio_duration", 0)), "characters_count": tc},
            "total_latency": lat,
            "tool_calls": t.get("tool_calls", []),
        })

    simple_transcript = context_transcript or turn_tracker.get_transcript()

    payload = {
        "auditCategory": "voicebot_auth_key",
        "metaMap": {
            "room_name": session_id,
            "timestamp": ts_str,
            "pid": "", "job_id": "",
            "mobile_number": phone_no or "",
            "start_time": start_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_time": end_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "audio_file_path": f"{os.getenv('S3_BUCKET_PATH', '')}/{session_id}.wav",
        },
        "modelMetrics": {
            "total_turns": len(all_turns),
            "pending_turns": 0,
            "successful_api_logs": 0,
            "total_stt_duration": _round(agg["total_stt_duration"]),
            "total_llm_duration": _round(agg["total_llm_duration"]),
            "total_tts_duration": _round(agg["total_tts_duration"]),
            "total_latency": _round(agg["total_latency"]),
            "total_prompt_tokens": agg["total_prompt_tokens"],
            "total_completion_tokens": agg["total_completion_tokens"],
            "total_tts_characters": agg["total_tts_characters"],
        },
        "transcript": transcript_detailed,
        "turn_metrics": {"total_turns": len(turns_list), "turns": turns_list},
        "simple_transcript": simple_transcript,
        "intents": intents or {},
        "createdBy": "indigo-agent-service",
        "description": "Pipecat voice session log",
        "message": "call is successfull",
        "entity": "SSE",
        "sentBy": "voicebot-indigo-agent",
        "orgId": org_id or "Indigo-voicebot",
        "eventType": "VOICEBOT_CONV",
        "humanTransfer": human_transfer,
        "callOutcome": call_outcome,
        "transferReasonCategory": transfer_reason_category,
        "transferReason": transfer_reason,
    }

    payload_sanitized = _sanitize(payload)
    if intents is not None:
        payload_sanitized["intents"] = intents

    if dry_run or not url:
        if not url:
            logger.warning("LOGGER_URL not set — returning payload without posting")
        print(json.dumps(payload_sanitized, indent=2, default=str))
        return payload_sanitized

    payload_json = json.dumps(payload_sanitized, default=str)
    logger.info(f"Posting session log to {url}, size={len(payload_json)}")
    print(payload_json)
    try:
        resp = requests.post(url, headers={"Content-Type": "application/json"}, data=payload_json, timeout=15)
        if resp.status_code in (200, 201):
            return "True"
        return f"False - HTTP {resp.status_code}: {resp.text}"
    except requests.RequestException as e:
        logger.exception("dump_session_logs failed")
        return f"False - {e}"