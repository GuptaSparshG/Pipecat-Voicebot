# ################## Tool registration change in it ###################

# """
# Redis → Pipecat (Azure Realtime Beta LLM) configuration builder.

# Loads system prompt, greeting, and tools from Redis and converts them
# into pipecat-compatible types (FunctionSchema, ToolsSchema, async handlers).

# Human-transfer tool is kept file-based (not Redis) because it sends a
# Genesys disconnect event with convIntent — not a normal API call.
# """

# import os
# import traceback
# import json
# from enum import Enum
# from datetime import datetime
# from typing import Optional, Dict, Any, Tuple, List
# import certifi

# import httpx
# import redis as redis_lib
# from dotenv import load_dotenv
# from loguru import logger

# from pipecat.adapters.schemas.function_schema import FunctionSchema
# from pipecat.services.llm_service import FunctionCallParams

# from tool_helper import (
#     find_matching_key,
#     safe_json_load,
#     sanitize_tool_name,
#     extract_parameters,
#     extract_headers,
#     extract_base_url,
#     extract_http_method,
#     extract_description,
# )

# load_dotenv()

# tool_base_url = os.getenv("TOOL_BASE_URL", "https://")


# # =====================================================================
# # INTENT ENUM
# # =====================================================================

# class ConvIntent(str, Enum):
#     """
#     Intents sent as convIntent in the Genesys disconnect event during
#     human transfer. Genesys Architect uses this to route the call.
#     """
#     FlightStatus = "FlightStatus"
#     BookingStatus = "BookingStatus"
#     RefundStatus = "RefundStatus"
#     TerminalInfo = "TerminalInfo"
#     BaggagePolicyInfo = "BaggagePolicyInfo"


# # =====================================================================
# # HUMAN TRANSFER TOOL SCHEMA  (file-based — not from Redis)
# # =====================================================================

# HUMAN_TRANSFER_TOOL_SCHEMA = {
#     "type": "function",
#     "name": "transfer_to_agent",
#     "description": (
#         "Transfer the caller to a human agent when they explicitly request one "
#         "or when the bot cannot resolve the issue. Always call this when the "
#         "customer asks to speak to a person or agent."
#     ),
#     "parameters": {
#         "type": "object",
#         "properties": {
#             "reason": {
#                 "type": "string",
#                 "description": "The reason for transferring to a human agent",
#             },
#             "intent": {
#                 "type": "string",
#                 "enum": [e.value for e in ConvIntent],
#                 "description": (
#                     "The customer's primary intent that triggered the transfer. "
#                     "Use 'FlightStatus' for flight status / schedule queries, "
#                     "'Cancellation' for cancellation or refund requests."
#                 ),
#             },
#         },
#         "required": ["reason", "intent"],
#     },
# }


# # =====================================================================
# # REDIS CONFIG LOADER
# # =====================================================================

# DEFAULT_CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "indigo_default.json")


# def _load_default_config() -> Dict[str, Any]:
#     """Load and return the data dict from indigo_default.json."""
#     with open(DEFAULT_CONFIG_FILE, "r", encoding="utf-8") as f:
#         payload = json.load(f)
#     return payload.get("data", payload)


# def _extract_config(data: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any], str]:
#     """Pull systemPrompt, greetingMessage, and tools out of a parsed config dict."""
#     config_obj = data.get("config", {})
#     voice = config_obj.get("voice", "coral")
#     system_prompt = config_obj.get("systemPrompt", "")
#     greeting_message = config_obj.get("greetingMessage", "")
#     tools_dict = data.get("tools", {})

#     today = datetime.now().strftime("%Y-%m-%d")
#     system_prompt = system_prompt.replace("{{TODAY_DATE}}", today)

#     return system_prompt, greeting_message, tools_dict, voice


# _BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# # =====================================================================
# # [CHANGED] FILE CONFIG LOADER — now merges tool_schema.txt +
# #           tool_definitions.txt into Redis dict format so that
# #           bot_fast_api.py auto-registers HTTP handlers.
# # =====================================================================

# def _load_file_config() -> Tuple[Optional[str], Optional[str], Any, Dict[str, Any], Optional[str]]:
#     """
#     Load config from local files (CONFIG_SOURCE=file mode).

#       system_prompt.md      → systemPrompt (with {{TODAY_DATE}} substitution)
#       tool_schema.txt       → tools (OpenAI list format — what the LLM sees)
#       tool_definitions.txt  → HTTP endpoint configs (merged into Redis dict format)
#       voice.txt             → voice name

#     Returns the same 5-tuple as the Redis path so callers are identical.
#     tools_raw is returned as a DICT (Redis format) so that the auto-registration
#     loop in bot_fast_api.py works automatically.
#     """
#     today = datetime.now().strftime("%Y-%m-%d")

#     # ── System prompt ──
#     prompt_path = os.path.join(_BASE_DIR, "system_prompt.md")
#     try:
#         with open(prompt_path, "r", encoding="utf-8") as f:
#             system_prompt = f.read().replace("{{TODAY_DATE}}", today)
#         logger.info(f"[pipecat_config] Loaded system_prompt.md ({len(system_prompt)} chars)")
#     except FileNotFoundError:
#         logger.error(f"[pipecat_config] system_prompt.md not found at {prompt_path}")
#         system_prompt = ""

#     # ── Voice ──
#     voice_path = os.path.join(_BASE_DIR, "voice.txt")
#     try:
#         with open(voice_path, "r", encoding="utf-8") as f:
#             voice = f.read().strip()
#         logger.info(f"[pipecat_config] Loaded voice.txt ({len(voice)} chars)")
#     except FileNotFoundError:
#         logger.error(f"[pipecat_config] voice.txt not found at {voice_path}")
#         voice = os.getenv("voice", "coral")

#     # ── Tool schema (OpenAI list — what the LLM sees) ──
#     schema_path = os.path.join(_BASE_DIR, "tool_schema.txt")
#     tools_schema_list = []
#     try:
#         with open(schema_path, "r", encoding="utf-8") as f:
#             tools_schema_list = json.load(f)
#         logger.info(f"[pipecat_config] Loaded tool_schema.txt — {len(tools_schema_list)} tools")
#     except (FileNotFoundError, json.JSONDecodeError) as e:
#         logger.error(f"[pipecat_config] tool_schema.txt error: {e}")

#     # ── Tool definitions (HTTP configs — for auto handler registration) ──
#     defs_path = os.path.join(_BASE_DIR, "tool_definitions.txt")
#     tool_defs = {}
#     try:
#         with open(defs_path, "r", encoding="utf-8") as f:
#             tool_defs = json.load(f)
#         logger.info(f"[pipecat_config] Loaded tool_definitions.txt — {len(tool_defs)} definitions")
#     except (FileNotFoundError, json.JSONDecodeError) as e:
#         logger.warning(f"[pipecat_config] tool_definitions.txt not found or invalid: {e}")

#     # ── Merge: Convert to Redis dict format so auto-registration works ──
#     # Combines tool_schema.txt (LLM schema) + tool_definitions.txt (HTTP config)
#     # into a single dict that build_pipecat_tools_from_redis() and
#     # build_redis_tool_handler() can process automatically.
#     tools_as_redis_dict = {}

#     for tool_def_name, tool_def_config in tool_defs.items():
#         # Skip transfer_to_agent — it's hardcoded, not an HTTP tool
#         if tool_def_config.get("type") == "transfer":
#             continue

#         # Find matching schema from tool_schema.txt for parameter info
#         matching_schema = next(
#             (t for t in tools_schema_list if t.get("name") == tool_def_name),
#             None
#         )

#         # Build parameter list in Redis format
#         params_list = []
#         if matching_schema:
#             props = matching_schema.get("parameters", {}).get("properties", {})
#             required = matching_schema.get("parameters", {}).get("required", [])
#             for param_name, param_info in props.items():
#                 params_list.append({
#                     "name": param_name,
#                     "required": param_name in required,
#                     "schema": {
#                         "type": param_info.get("type", "string"),
#                         "description": param_info.get("description", ""),
#                     }
#                 })

#         # Build Redis-style dict entry
#         tools_as_redis_dict[tool_def_name] = {
#             "description": tool_def_config.get("description", ""),
#             "api": {
#                 "endpoint": tool_def_config.get("url", ""),
#                 "method": tool_def_config.get("method", "POST"),
#                 "headers": tool_def_config.get("headers", {}),
#             },
#             "parameters": params_list,
#         }

#     if tools_as_redis_dict:
#         logger.info(f"[pipecat_config] Merged {len(tools_as_redis_dict)} tools into Redis dict format for auto-registration")
#     else:
#         logger.warning("[pipecat_config] No tool definitions merged — handlers won't auto-register")

#     # ── Synthetic full_config that drives the pipeline factory ──
#     full_config: Dict[str, Any] = {
#         "config": {
#             "model": {"architecture": "REALTIME"},
#             "systemPrompt": system_prompt,
#             "greetingMessage": "",
#             "voice": os.getenv("AZURE_VOICELIVE_VOICE", "hi-IN-Meera:DragonHDV2.3NeuralAashiNeural"),
#             "temperature": float(os.getenv("model_temperature", "0.2")),
#             "defaultLanguage": os.getenv("model_language", "en-IN"),
#         },
#         "model_config": {
#             "stt": "azure-voicelive",
#             "llm": "",
#             "tts": "",
#         },
#         "tools": tools_as_redis_dict,
#     }

#     # Return tools_as_redis_dict (not the list!) so isinstance(redis_tools, dict) == True
#     # This makes the auto-registration loop in bot_fast_api.py work automatically
#     return system_prompt, "", tools_as_redis_dict, full_config, voice


# def load_config_from_redis(email: str = os.getenv("REDIS_EMAIL_KEY", "unknown")) -> Tuple[Optional[str], Optional[str], Any, Dict[str, Any], Optional[str]]:
#     """
#     Load agent config from Redis or local files.

#     Dispatch is controlled by the CONFIG_SOURCE environment variable:
#         CONFIG_SOURCE=redis  (default) — connect to Redis; fall back to indigo_default.json
#         CONFIG_SOURCE=file             — read system_prompt.md + tool_schema.txt + tool_definitions.txt
#                                          Tools are merged into Redis dict format for auto-registration.

#     Returns:
#         (system_prompt, greeting_message, tools_raw, full_config, voice)
#         - tools_raw:    dict (Redis format) — always a dict now in both modes
#         - full_config:  complete config dict — pass to build_pipeline_from_config()
#     """
#     config_source = os.getenv("CONFIG_SOURCE", "redis").strip().lower()
#     if config_source == "file":
#         logger.info("[pipecat_config] CONFIG_SOURCE=file — loading from local files")
#         return _load_file_config()

#     # ── Redis path ──────────────────────────────────────────────────────────────
#     HOST = os.getenv("REDIS_HOST")
#     PORT = int(os.getenv("REDIS_PORT", "6379"))
#     PASSWORD = os.getenv("REDIS_PASSWORD")
#     EMAIL_KEY = email

#     data: Optional[Dict[str, Any]] = None

#     use_ssl = os.getenv("REDIS_SSL", "true").strip().lower() == "true"
#     ssl_kwargs = {"ssl": True, "ssl_ca_certs": certifi.where()} if use_ssl else {}

#     try:
#         r = redis_lib.Redis(
#             host=HOST, port=PORT, password=PASSWORD,
#             decode_responses=True,
#             socket_connect_timeout=2,
#             socket_timeout=2,
#             **ssl_kwargs,
#         )
#         r.ping()
#         logger.info("[pipecat_config] Connected to Redis")

#         keys = list(r.scan_iter("*"))
#         logger.info(f"[pipecat_config] Redis keys: {keys}")
#         chosen_key = find_matching_key(keys, EMAIL_KEY)

#         if chosen_key:
#             raw = r.get(chosen_key)
#             if raw:
#                 s = raw if isinstance(raw, str) else raw.decode("utf-8", errors="ignore")
#                 data = safe_json_load(s)
#                 if data:
#                     logger.info(f"[pipecat_config] Loaded from Redis key: {chosen_key}")
#                 else:
#                     logger.warning(f"[pipecat_config] Failed to parse JSON for key: {chosen_key}")
#             else:
#                 logger.warning(f"[pipecat_config] Empty value for Redis key: {chosen_key}")
#         else:
#             logger.warning(f"[pipecat_config] No matching Redis key for '{EMAIL_KEY}'")

#     except Exception as e:
#         logger.error(f"[pipecat_config] Redis connection failed: {e}")

#     if data is None:
#         logger.warning(f"[pipecat_config] Falling back to local default: {DEFAULT_CONFIG_FILE}")
#         try:
#             data = _load_default_config()
#         except Exception as e:
#             logger.error(f"[pipecat_config] Failed to load default config: {e}")
#             return None, None, {}, {}

#     system_prompt, greeting_message, tools_raw, voice = _extract_config(data)

#     tools_count = len(tools_raw) if isinstance(tools_raw, (dict, list)) else 0
#     logger.info(f"[pipecat_config] Config ready — {tools_count} tools loaded")
#     print("***************", voice, "*****************")
#     return system_prompt, greeting_message, tools_raw, data, voice


# # =====================================================================
# # TOOL SCHEMA BUILDER
# # =====================================================================

# def build_pipecat_tools_from_redis(
#     tools_raw: Any
# ) -> Tuple[List[dict], List[FunctionSchema]]:
#     """
#     Convert tool configs into pipecat-compatible structures.

#     Handles two formats:
#       - Dict  (Redis format):  {tool_name: {url, method, headers, params, …}}
#       - List  (OpenAI format): [{"type": "function", "name": …, "parameters": …}]
#         Used when falling back to indigo_default.json.

#     Args:
#         tools_raw: Tool data from Redis or the default config file.

#     Returns:
#         (tools_list, function_schemas)
#         - tools_list: raw dicts for SessionProperties.tools (sent to the LLM)
#         - function_schemas: FunctionSchema objects for ToolsSchema / OpenAILLMContext
#     """
#     if isinstance(tools_raw, list):
#         return _build_tools_from_openai_list(tools_raw)
#     if isinstance(tools_raw, dict):
#         return _build_tools_from_redis_dict(tools_raw)
#     logger.warning("[pipecat_config] Unexpected tools format — returning empty tool set")
#     return [], []


# def _build_tools_from_openai_list(
#     tools: List[dict],
# ) -> Tuple[List[dict], List[FunctionSchema]]:
#     """Build from OpenAI-format list (default file / indigo_default.json)."""
#     tools_list: List[dict] = []
#     function_schemas: List[FunctionSchema] = []

#     for tool in tools:
#         if tool.get("type") != "function":
#             continue
#         name        = tool.get("name", "")
#         description = tool.get("description", "")
#         params      = tool.get("parameters", {})
#         properties  = params.get("properties", {})
#         required    = params.get("required", [])

#         entry = dict(tool)
#         entry["type"] = "function"
#         tools_list.append(entry)
#         function_schemas.append(FunctionSchema(
#             name=name,
#             description=description,
#             properties=properties,
#             required=required,
#         ))

#     return tools_list, function_schemas


# def _build_tools_from_redis_dict(
#     tools_dict: Dict[str, Any],
# ) -> Tuple[List[dict], List[FunctionSchema]]:
#     """Build from Redis format dict (tool_name → tool_config with url/method/headers)."""
#     tools_list: List[dict] = []
#     function_schemas: List[FunctionSchema] = []

#     for tool_name, tool_config in tools_dict.items():
#         sanitized_name = sanitize_tool_name(tool_name)
#         description = extract_description(tool_config)
#         param_details, _ = extract_parameters(tool_config)

#         properties: Dict[str, dict] = {}
#         required: List[str] = []

#         for p in param_details:
#             param_schema: Dict[str, Any] = {"type": p["type"]}
#             if p.get("description"):
#                 param_schema["description"] = p["description"]
#             properties[p["name"]] = param_schema
#             if p["required"]:
#                 required.append(p["name"])

#         tools_list.append({
#             "type": "function",
#             "name": sanitized_name,
#             "description": description,
#             "parameters": {
#                 "type": "object",
#                 "properties": properties,
#                 "required": required,
#             },
#         })
#         function_schemas.append(FunctionSchema(
#             name=sanitized_name,
#             description=description,
#             properties=properties,
#             required=required,
#         ))

#     return tools_list, function_schemas


# # =====================================================================
# # TOOL HANDLER BUILDER  (async — for realtime providers via register_function)
# # =====================================================================

# def build_redis_tool_handler(tool_name: str, tool_config: dict):
#     """
#     Build an async pipecat FunctionCallParams handler from a Redis tool config.

#     The returned coroutine makes an HTTP call to the tool's configured endpoint
#     and passes the JSON response back via params.result_callback.

#     Args:
#         tool_name: Original tool name (will be sanitized internally)
#         tool_config: Tool config dict from Redis

#     Returns:
#         Async handler function compatible with llm.register_function()
#     """
#     sanitized_name = sanitize_tool_name(tool_name)
#     headers = extract_headers(tool_config)
#     base_url = extract_base_url(tool_base_url, tool_config)
#     http_method = extract_http_method(tool_config).lower()
#     param_details, _ = extract_parameters(tool_config)

#     async def handler(params: FunctionCallParams):
#         try:
#             args = params.arguments
#             logger.info(f"[tool:{sanitized_name}] called with args: {args}")

#             payload = {
#                 p["name"]: args[p["name"]]
#                 for p in param_details
#                 if args.get(p["name"]) is not None
#             }

#             async with httpx.AsyncClient() as client:
#                 if http_method == "get":
#                     response = await client.get(base_url, headers=headers, params=payload, timeout=100)
#                 elif http_method == "patch":
#                     response = await client.patch(base_url, headers=headers, json=payload, timeout=10)
#                 elif http_method == "delete":
#                     response = await client.delete(base_url, headers=headers, json=payload, timeout=10)
#                 else:  # post (default)
#                     response = await client.post(base_url, headers=headers, json=payload, timeout=100)

#                 try:
#                     data = response.json()
#                 except Exception:
#                     data = {"error": "Invalid response", "status_code": response.status_code}

#             await params.result_callback({
#                 "operation": sanitized_name,
#                 "request": payload,
#                 "response": data,
#             })

#         except Exception as e:
#             logger.error(f"[tool:{sanitized_name}] error: {e}\n{traceback.format_exc()}")
#             await params.result_callback({"error": str(e)})

#     return handler




#########

################## Tool Schema Change for WhatsApp outbound message ###################

"""
Redis → Pipecat (Azure Realtime Beta LLM) configuration builder.

Loads system prompt, greeting, and tools from Redis and converts them
into pipecat-compatible types (FunctionSchema, ToolsSchema, async handlers).

Human-transfer tool is kept file-based (not Redis) because it sends a
Genesys disconnect event with convIntent — not a normal API call.
"""

import asyncio
import os
import traceback
import json
from enum import Enum
from datetime import datetime
from typing import Optional, Dict, Any, Tuple, List
import certifi
from routing_enums import INTENT_SKILL_MAP

import httpx
import redis as redis_lib
from redis.connection import ConnectionPool
from dotenv import load_dotenv
from loguru import logger

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.services.llm_service import FunctionCallParams

from tool_helper import (
    find_matching_key,
    safe_json_load,
    sanitize_tool_name,
    extract_parameters,
    extract_headers,
    extract_base_url,
    extract_http_method,
    extract_description,
)

load_dotenv()

tool_base_url = os.getenv("TOOL_BASE_URL", "https://")


# =====================================================================
# CUSTOM PAYLOAD TRANSFORMERS (for tools with complex API payloads)
# =====================================================================
def _strip_country_code(phone: str) -> str:
    phone = phone.replace("+", "")
    return phone[2:] if phone.startswith("91") else phone

# PAYLOAD_TRANSFORMERS = {
#     "send_whatsapp_message": lambda args: {
#         "to": args.get("to", "").replace("+", ""),
#     },
# }

PAYLOAD_TRANSFORMERS = {}

# SFMC_CONTACT_KEY=vai-7626884738
# SFMC_DEFINITION_KEY=WA_Msg_IndiGo_Test

# =====================================================================
# INTENT → ROUTING
# Driven by INTENT_SKILL_MAP from routing_enums.py
# Valid intent strings = keys of INTENT_SKILL_MAP
# =====================================================================

VALID_INTENTS = set(INTENT_SKILL_MAP.keys())


# =====================================================================
# HUMAN TRANSFER & DISCONNECT TOOL SCHEMAS  (loaded from tool_schema.txt)
# =====================================================================

def _load_schema_by_name(schema_name: str) -> dict:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tool_schema.txt")
    with open(path, "r", encoding="utf-8") as f:
        schemas = json.load(f)
    return next(s for s in schemas if s["name"] == schema_name)


HUMAN_TRANSFER_TOOL_SCHEMA = _load_schema_by_name("transfer_to_agent")
DISCONNECT_TOOL_SCHEMA = _load_schema_by_name("disconnect_call")

# =====================================================================
# UPDATE CALL DATA TOOL SCHEMA  (lightweight — no async, pure call_data write)
# =====================================================================

UPDATE_CALL_DATA_TOOL_SCHEMA = {
    "type": "function",
    "name": "update_call_data",
    "description": (
        "Record known details about the customer's query as soon as they become clear during the conversation. "
        "Call this immediately once you identify the intent, PNR, or customer details — do NOT wait until the end of the call. "
        "This ensures data is captured even if the call drops unexpectedly. "
        "You can call it multiple times to update fields as you learn more."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "intents": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "List of intent(s) identified. Use the same values accepted by disconnect_call/transfer_to_agent "
                    "(e.g. 'Booking_Status', 'Cancel_Booking', 'Refund_Status', 'Other_Query', etc.)."
                ),
            },
            "pnr": {
                "type": "string",
                "description": "Customer's PNR/booking reference if known, otherwise omit.",
            },
            "FirstName": {
                "type": "string",
                "description": "Customer's first name if known, otherwise omit.",
            },
            "LastName": {
                "type": "string",
                "description": "Customer's last name if known, otherwise omit.",
            },
            "language": {
                "type": "string",
                "description": "Language the customer is speaking in (e.g. 'English', 'Hindi'), otherwise omit.",
            },
        },
        "required": ["intents"],
    },
}


# =====================================================================
# PLAY AUDIO TOOL SCHEMA  (file-based — not from Redis)
# =====================================================================

PLAY_AUDIO_TOOL_SCHEMA = {
    "type": "function",
    "name": "play_audio",
    "description": (
        "Play hold music to the caller for a specified number of seconds. "
        "Use during the WhatsApp PNR waiting period between spoken messages."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "duration": {
                "type": "integer",
                "description": "Duration in seconds to play hold music (e.g. 11)",
            },
        },
        "required": ["duration"],
    },
}


# =====================================================================
# REDIS CONFIG LOADER
# =====================================================================

DEFAULT_CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "indigo_default.json")


def _load_default_config() -> Dict[str, Any]:
    """Load and return the data dict from indigo_default.json."""
    with open(DEFAULT_CONFIG_FILE, "r", encoding="utf-8") as f:
        payload = json.load(f)
    return payload.get("data", payload)


def _extract_config(data: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any], str]:
    """Pull systemPrompt, greetingMessage, and tools out of a parsed config dict."""
    config_obj = data.get("config", {})
    voice = config_obj.get("voice", "coral")
    system_prompt = config_obj.get("systemPrompt", "")
    # greeting_message = config_obj.get("greetingMessage", "")  # disabled: greeting is built dynamically in on_open
    greeting_message = ""
    tools_dict = data.get("tools", {})

    today = datetime.now().strftime("%Y-%m-%d")
    system_prompt = system_prompt.replace("{{TODAY_DATE}}", today)

    return system_prompt, greeting_message, tools_dict, voice


_BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# =====================================================================
# [CHANGED] FILE CONFIG LOADER — now merges tool_schema.txt +
#           tool_definitions.txt into Redis dict format so that
#           bot_fast_api.py auto-registers HTTP handlers.
# =====================================================================

def _load_file_config() -> Tuple[Optional[str], Optional[str], Any, Dict[str, Any], Optional[str]]:
    """
    Load config from local files (CONFIG_SOURCE=file mode).

      system_prompt.md      → systemPrompt (with {{TODAY_DATE}} substitution)
      tool_schema.txt       → tools (OpenAI list format — what the LLM sees)
      tool_definitions.txt  → HTTP endpoint configs (merged into Redis dict format)
      voice.txt             → voice name

    Returns the same 5-tuple as the Redis path so callers are identical.
    tools_raw is returned as a DICT (Redis format) so that the auto-registration
    loop in bot_fast_api.py works automatically.
    """
    today = datetime.now().strftime("%Y-%m-%d")

    # ── System prompt ──
    prompt_path = os.path.join(_BASE_DIR, "system_prompt.md")
    try:
        with open(prompt_path, "r", encoding="utf-8") as f:
            system_prompt = f.read().replace("{{TODAY_DATE}}", today)
        logger.info(f"[pipecat_config] Loaded system_prompt.md ({len(system_prompt)} chars)")
    except FileNotFoundError:
        logger.error(f"[pipecat_config] system_prompt.md not found at {prompt_path}")
        system_prompt = ""

    # ── Voice ──
    voice_path = os.path.join(_BASE_DIR, "voice.txt")
    try:
        with open(voice_path, "r", encoding="utf-8") as f:
            voice = f.read().strip()
        logger.info(f"[pipecat_config] Loaded voice.txt ({len(voice)} chars)")
    except FileNotFoundError:
        logger.error(f"[pipecat_config] voice.txt not found at {voice_path}")
        voice = os.getenv("voice", "coral")

    # ── Tool schema (OpenAI list — what the LLM sees) ──
    schema_path = os.path.join(_BASE_DIR, "tool_schema.txt")
    tools_schema_list = []
    try:
        with open(schema_path, "r", encoding="utf-8") as f:
            tools_schema_list = json.load(f)
        logger.info(f"[pipecat_config] Loaded tool_schema.txt — {len(tools_schema_list)} tools")
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.error(f"[pipecat_config] tool_schema.txt error: {e}")

    # ── Tool definitions (HTTP configs — for auto handler registration) ──
    defs_path = os.path.join(_BASE_DIR, "tool_definitions.txt")
    tool_defs = {}
    try:
        with open(defs_path, "r", encoding="utf-8") as f:
            tool_defs = json.load(f)
        logger.info(f"[pipecat_config] Loaded tool_definitions.txt — {len(tool_defs)} definitions")
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.warning(f"[pipecat_config] tool_definitions.txt not found or invalid: {e}")

    # ── Merge: Convert to Redis dict format so auto-registration works ──
    tools_as_redis_dict = {}

    for tool_def_name, tool_def_config in tool_defs.items():
        # Skip transfer_to_agent — it's hardcoded, not an HTTP tool
        if tool_def_config.get("type") == "transfer":
            continue

        # Find matching schema from tool_schema.txt for parameter info
        matching_schema = next(
            (t for t in tools_schema_list if t.get("name") == tool_def_name),
            None
        )

        # Build parameter list in Redis format
        params_list = []
        if matching_schema:
            props = matching_schema.get("parameters", {}).get("properties", {})
            required = matching_schema.get("parameters", {}).get("required", [])
            for param_name, param_info in props.items():
                
                # params_list.append({
                #     "name": param_name,
                #     "required": param_name in required,
                #     "schema": {
                #         "type": param_info.get("type", "string"),
                #         "description": param_info.get("description", ""),
                #     }
                # })
################# Added this change for new tool of Phonetic name match contains array ############
                schema_entry = {
                    "type": param_info.get("type", "string"),
                    "description": param_info.get("description", ""),
                }
                if "items" in param_info:
                    schema_entry["items"] = param_info["items"]
                if "enum" in param_info:
                    schema_entry["enum"] = param_info["enum"]

                params_list.append({
                    "name": param_name,
                    "required": param_name in required,
                    "schema": schema_entry,
                })
####################################################################################################

        ## Build Redis-style dict entry
        # tools_as_redis_dict[tool_def_name] = {
        #     "description": tool_def_config.get("description", ""),
        #     "api": {
        #         "endpoint": tool_def_config.get("url", ""),
        #         "method": tool_def_config.get("method", "POST"),
        #         "headers": tool_def_config.get("headers", {}),
        #         "send_as": tool_def_config.get("send_as", ""), 
        #     },
        #     "parameters": params_list,
        # }

        # Build Redis-style dict entry
        tools_as_redis_dict[tool_def_name] = {
            "description": tool_def_config.get("description", ""),
            "api": {
                "endpoint": tool_def_config.get("url", ""),
                "method": tool_def_config.get("method", "POST"),
                "headers": tool_def_config.get("headers", {}),
                "send_as": tool_def_config.get("send_as", ""),
            },
            "parameters": params_list,
        }

    if tools_as_redis_dict:
        logger.info(f"[pipecat_config] Merged {len(tools_as_redis_dict)} tools into Redis dict format for auto-registration")
    else:
        logger.warning("[pipecat_config] No tool definitions merged — handlers won't auto-register")

    # ── Synthetic full_config that drives the pipeline factory ──
    full_config: Dict[str, Any] = {
        "config": {
            "model": {"architecture": "REALTIME"},
            "systemPrompt": system_prompt,
            "greetingMessage": "",
            "voice": os.getenv("AZURE_VOICELIVE_VOICE", "hi-IN-Meera:DragonHDV2.3NeuralAashiNeural"),
            "temperature": float(os.getenv("model_temperature", "0.2")),
            "defaultLanguage": os.getenv("model_language", "en-IN"),
        },
        "model_config": {
            "stt": "azure-voicelive",
            "llm": "",
            "tts": "",
        },
        "tools": tools_as_redis_dict,
    }

    return system_prompt, "", tools_as_redis_dict, full_config, voice


_REDIS_POOL: Optional[ConnectionPool] = None
_REDIS_POOL_KEY: tuple = ()


def _get_redis_pool(host, port, password, ssl_kwargs: dict) -> ConnectionPool:
    """Return a shared ConnectionPool; create once and reuse across sessions."""
    global _REDIS_POOL, _REDIS_POOL_KEY
    key = (host, port, bool(ssl_kwargs))
    if _REDIS_POOL is None or _REDIS_POOL_KEY != key:
        _REDIS_POOL = ConnectionPool(
            host=host, port=port, password=password,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
            max_connections=20,
            **ssl_kwargs,
        )
        _REDIS_POOL_KEY = key
    return _REDIS_POOL


def load_config_from_redis(email: str = os.getenv("REDIS_EMAIL_KEY", "unknown")) -> Tuple[Optional[str], Optional[str], Any, Dict[str, Any], Optional[str]]:
    """
    Load agent config from Redis or local files.

    Dispatch is controlled by the CONFIG_SOURCE environment variable:
        CONFIG_SOURCE=redis  (default) — connect to Redis; fall back to indigo_default.json
        CONFIG_SOURCE=file             — read system_prompt.md + tool_schema.txt + tool_definitions.txt
                                         Tools are merged into Redis dict format for auto-registration.

    Returns:
        (system_prompt, greeting_message, tools_raw, full_config, voice)
        - tools_raw:    dict (Redis format) — always a dict now in both modes
        - full_config:  complete config dict — pass to build_pipeline_from_config()
    """
    config_source = os.getenv("CONFIG_SOURCE", "redis").strip().lower()
    if config_source == "file":
        logger.info("[pipecat_config] CONFIG_SOURCE=file — loading from local files")
        return _load_file_config()

    # ── Redis path ──────────────────────────────────────────────────────────────
    HOST = os.getenv("REDIS_HOST")
    PORT = int(os.getenv("REDIS_PORT", "6379"))
    PASSWORD = os.getenv("REDIS_PASSWORD")
    EMAIL_KEY = email

    data: Optional[Dict[str, Any]] = None

    use_ssl = os.getenv("REDIS_SSL", "true").strip().lower() == "true"
    ssl_kwargs = {"ssl": True, "ssl_ca_certs": certifi.where()} if use_ssl else {}

    try:
        pool = _get_redis_pool(HOST, PORT, PASSWORD, ssl_kwargs)
        r = redis_lib.Redis(connection_pool=pool)
        r.ping()
        logger.info("[pipecat_config] Connected to Redis")

        keys = list(r.scan_iter("*"))
        logger.info(f"[pipecat_config] Redis keys: {keys}")
        chosen_key = find_matching_key(keys, EMAIL_KEY)

        if chosen_key:
            raw = r.get(chosen_key)
            if raw:
                s = raw if isinstance(raw, str) else raw.decode("utf-8", errors="ignore")
                data = safe_json_load(s)
                if data:
                    logger.info(f"[pipecat_config] Loaded from Redis key: {chosen_key}")
                else:
                    logger.warning(f"[pipecat_config] Failed to parse JSON for key: {chosen_key}")
            else:
                logger.warning(f"[pipecat_config] Empty value for Redis key: {chosen_key}")
        else:
            logger.warning(f"[pipecat_config] No matching Redis key for '{EMAIL_KEY}'")

    except Exception as e:
        logger.error(f"[pipecat_config] Redis connection failed: {e}")

    if data is None:
        logger.warning(f"[pipecat_config] Falling back to local default: {DEFAULT_CONFIG_FILE}")
        try:
            data = _load_default_config()
        except Exception as e:
            logger.error(f"[pipecat_config] Failed to load default config: {e}")
            return None, None, {}, {}

    system_prompt, greeting_message, tools_raw, voice = _extract_config(data)

    tools_count = len(tools_raw) if isinstance(tools_raw, (dict, list)) else 0
    logger.info(f"[pipecat_config] Config ready — {tools_count} tools loaded")
    print("***************", voice, "*****************")
    return system_prompt, greeting_message, tools_raw, data, voice


# =====================================================================
# TOOL SCHEMA BUILDER
# =====================================================================

def build_pipecat_tools_from_redis(
    tools_raw: Any
) -> Tuple[List[dict], List[FunctionSchema]]:
    """
    Convert tool configs into pipecat-compatible structures.

    Handles two formats:
      - Dict  (Redis format):  {tool_name: {url, method, headers, params, …}}
      - List  (OpenAI format): [{"type": "function", "name": …, "parameters": …}]
        Used when falling back to indigo_default.json.

    Args:
        tools_raw: Tool data from Redis or the default config file.

    Returns:
        (tools_list, function_schemas)
        - tools_list: raw dicts for SessionProperties.tools (sent to the LLM)
        - function_schemas: FunctionSchema objects for ToolsSchema / OpenAILLMContext
    """
    if isinstance(tools_raw, list):
        return _build_tools_from_openai_list(tools_raw)
    if isinstance(tools_raw, dict):
        return _build_tools_from_redis_dict(tools_raw)
    logger.warning("[pipecat_config] Unexpected tools format — returning empty tool set")
    return [], []


def _build_tools_from_openai_list(
    tools: List[dict],
) -> Tuple[List[dict], List[FunctionSchema]]:
    """Build from OpenAI-format list (default file / indigo_default.json)."""
    tools_list: List[dict] = []
    function_schemas: List[FunctionSchema] = []

    for tool in tools:
        if tool.get("type") != "function":
            continue
        name        = tool.get("name", "")
        description = tool.get("description", "")
        params      = tool.get("parameters", {})
        properties  = params.get("properties", {})
        required    = params.get("required", [])

        entry = dict(tool)
        entry["type"] = "function"
        tools_list.append(entry)
        function_schemas.append(FunctionSchema(
            name=name,
            description=description,
            properties=properties,
            required=required,
        ))

    return tools_list, function_schemas


def _build_tools_from_redis_dict(
    tools_dict: Dict[str, Any],
) -> Tuple[List[dict], List[FunctionSchema]]:
    """Build from Redis format dict (tool_name → tool_config with url/method/headers)."""
    tools_list: List[dict] = []
    function_schemas: List[FunctionSchema] = []

    for tool_name, tool_config in tools_dict.items():
        sanitized_name = sanitize_tool_name(tool_name)
        description = extract_description(tool_config)
        param_details, _ = extract_parameters(tool_config)

        properties: Dict[str, dict] = {}
        required: List[str] = []

        # for p in param_details:
        #     param_schema: Dict[str, Any] = {"type": p["type"]}
        #     if p.get("description"):
        #         param_schema["description"] = p["description"]
        #     properties[p["name"]] = param_schema
        #     if p["required"]:
        #         required.append(p["name"])
        
########### Added this for new tool of Phonetic name match contains array ############
        for p in param_details:
            param_schema: Dict[str, Any] = {"type": p["type"]}
            if p.get("description"):
                param_schema["description"] = p["description"]
            if p.get("items"):
                param_schema["items"] = p["items"]
            if p.get("enum"):
                param_schema["enum"] = p["enum"]
            properties[p["name"]] = param_schema
########################################################################################
        tools_list.append({
            "type": "function",
            "name": sanitized_name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        })
        function_schemas.append(FunctionSchema(
            name=sanitized_name,
            description=description,
            properties=properties,
            required=required,
        ))

    return tools_list, function_schemas


# =====================================================================
# PRE-FETCH CALLER DATA  (called in on_open before LLM starts)
# =====================================================================

async def pre_fetch_caller_data(caller_number: str) -> Tuple[dict, dict]:
    """
    Pre-fetch loyalty and booking data concurrently before the LLM starts.

    Calls loyalty_lookup and search_bookings_by_phone in parallel using TOOL_BASE_URL.
    Returns (loyalty_data, bookings_data). Both default to {} on error or timeout.
    """
    base_url = os.getenv("TOOL_BASE_URL", "").rstrip("/")
    if not base_url or not caller_number or caller_number == "unknown":
        logger.warning("[pre_fetch] Missing TOOL_BASE_URL or caller_number — skipping pre-fetch")
        return {}, {}

    loyalty_url = f"{base_url}/api/tool-service/loyalty"
    bookings_url = f"{base_url}/api/tool-service/tool/bookings/by-phone"
    loyalty_data: dict = {}
    bookings_data: dict = {}

    # Strip tel: prefix and leading + or country code prefix (e.g. "tel:+917719422457" → "7719422457")
    phone_number = caller_number
    if phone_number.lower().startswith("tel:"):
        phone_number = phone_number[4:]
    phone_number = phone_number.lstrip("+")
    if phone_number.startswith("91") and len(phone_number) == 12:
        phone_number = phone_number[2:]
    logger.info(f"[pre_fetch] Normalized phone number: {caller_number!r} → {phone_number!r}")

    try:
        logger.info(f"[pre_fetch] search_bookings_by_phone request: GET {bookings_url} params={{'phone': {phone_number!r}}}")
        async with httpx.AsyncClient() as client:
            loyalty_resp, bookings_resp = await asyncio.gather(
                client.get(loyalty_url, params={"mobile": phone_number}, timeout=5.0),
                client.get(bookings_url, params={"phone": phone_number}, timeout=5.0),
                return_exceptions=True,
            )

        if not isinstance(loyalty_resp, Exception):
            try:
                loyalty_data = loyalty_resp.json()
                loyalty_user = (loyalty_data.get("value") or [{}])[0]
                logger.info("-------------------------------- START loyalty_data & loyalty_user --------------------------------")
                logger.info(f"loyalty_data: {json.dumps(loyalty_data, indent=2)}")
                logger.info(f"loyalty_user: {json.dumps(loyalty_user, indent=2)}")
                logger.info("-------------------------------- END loyalty_data & loyalty_user --------------------------------")
                logger.info(f"[pre_fetch] loyalty_lookup OK: givenName={loyalty_user.get('givenName', '(none)')!r}")
            except Exception as e:
                logger.warning(f"[pre_fetch] loyalty_lookup parse error: {e} | status={loyalty_resp.status_code} | raw_body={loyalty_resp.text!r}")
        else:
            logger.warning(f"[pre_fetch] loyalty_lookup failed: {loyalty_resp}")

        if not isinstance(bookings_resp, Exception):
            try:
                bookings_data = bookings_resp.json()
                count = len(bookings_data) if isinstance(bookings_data, list) else len(bookings_data.get("bookings", bookings_data.get("data", [])))
                logger.info(f"[pre_fetch] search_bookings_by_phone OK: {count} bookings")
            except Exception as e:
                logger.warning(f"[pre_fetch] search_bookings_by_phone parse error: {e}")
        else:
            logger.warning(f"[pre_fetch] search_bookings_by_phone failed: {bookings_resp}")

    except Exception as e:
        logger.error(f"[pre_fetch] Unexpected error: {e}")

    return loyalty_data, bookings_data


# =====================================================================
# TOOL HANDLER BUILDER  (async — for realtime providers via register_function)
# =====================================================================

def build_redis_tool_handler(tool_name: str, tool_config: dict):
    """
    Build an async pipecat FunctionCallParams handler from a Redis tool config.

    The returned coroutine makes an HTTP call to the tool's configured endpoint
    and passes the JSON response back via params.result_callback.

    If the tool has a custom PAYLOAD_TRANSFORMER, it uses that to build the
    request payload. Otherwise, it builds a flat payload from the LLM arguments.

    Args:
        tool_name: Original tool name (will be sanitized internally)
        tool_config: Tool config dict from Redis

    Returns:
        Async handler function compatible with llm.register_function()
    """
    sanitized_name = sanitize_tool_name(tool_name)
    headers = extract_headers(tool_config)
    base_url = extract_base_url(tool_base_url, tool_config)
    http_method = extract_http_method(tool_config).lower()
    param_details, _ = extract_parameters(tool_config)

    async def handler(params: FunctionCallParams):
        try:
            args = params.arguments
            logger.info(f"[tool:{sanitized_name}] called with args: {args}")

            payload = PAYLOAD_TRANSFORMERS[sanitized_name](args) if sanitized_name in PAYLOAD_TRANSFORMERS else {
                p["name"]: args[p["name"]]
                for p in param_details
                if args.get(p["name"]) is not None
            }
            logger.info(f"[tool:{sanitized_name}] sending to {base_url} payload: {json.dumps(payload)}")

            if sanitized_name == "send_whatsapp_message":
                # _wa_number = args.get("to", "unknown") #### New schema Change
                _wa_number = args.get("mobile", "unknown")
                _wa_time = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
                logger.info(f"[WhatsApp] WhatsApp is being sent for number {_wa_number} at {_wa_time}")

                _wa_max_attempts = 3
                _wa_attempt = 0
                response = None
                data = None
                while _wa_attempt < _wa_max_attempts:
                    _wa_attempt += 1
                    if _wa_attempt > 1:
                        logger.warning(f"[WhatsApp] 🔁 RETRY attempt {_wa_attempt}/{_wa_max_attempts} for number {_wa_number}")
                    else:
                        logger.info(f"[WhatsApp] attempt {_wa_attempt}/{_wa_max_attempts} — sending to {base_url}")
                    try:
                        async with httpx.AsyncClient() as client:
                            send_as = tool_config.get("api", {}).get("send_as", "") or tool_config.get("send_as", "")
                            if send_as == "query_params":
                                response = await client.post(base_url, headers=headers, params=payload, timeout=15)
                            else:
                                response = await client.post(base_url, headers=headers, json=payload, timeout=15)
                        try:
                            data = response.json()
                        except Exception:
                            data = {"error": "Invalid response", "status_code": response.status_code}
                        logger.info(f"[WhatsApp] attempt {_wa_attempt}/{_wa_max_attempts} status={response.status_code} response={data}")
                        if response.status_code < 500:
                            if _wa_attempt > 1:
                                logger.info(f"[WhatsApp] ✅ Succeeded on retry attempt {_wa_attempt}/{_wa_max_attempts} for number {_wa_number}")
                            break  # success or a 4xx that retrying won't fix
                        if _wa_attempt < _wa_max_attempts:
                            logger.warning(f"[WhatsApp] 5xx (status={response.status_code}) on attempt {_wa_attempt}/{_wa_max_attempts} — sleeping 1s before retry")
                            await asyncio.sleep(1)
                        else:
                            logger.error(f"[WhatsApp] ❌ All {_wa_max_attempts} attempts exhausted for number {_wa_number} — final status={response.status_code}")
                    except Exception as _wa_exc:
                        logger.warning(f"[WhatsApp] network error on attempt {_wa_attempt}/{_wa_max_attempts}: {_wa_exc}")
                        data = {"error": str(_wa_exc)}
                        if _wa_attempt < _wa_max_attempts:
                            logger.warning(f"[WhatsApp] sleeping 1s before retry")
                            await asyncio.sleep(1)
                        else:
                            logger.error(f"[WhatsApp] ❌ All {_wa_max_attempts} attempts exhausted for number {_wa_number} — last error: {_wa_exc}")

                _wa_sent_time = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
                _final_status = response.status_code if response is not None else "no_response"
                logger.info(f"[WhatsApp] WhatsApp send finished for number {_wa_number} at {_wa_sent_time} — final_status={_final_status} attempts={_wa_attempt}")
            else:
                async with httpx.AsyncClient() as client:
                    if http_method == "get":
                        response = await client.get(base_url, headers=headers, params=payload, timeout=10)   # lookups must be fast
                    elif http_method == "patch":
                        response = await client.patch(base_url, headers=headers, json=payload, timeout=10)
                    elif http_method == "delete":
                        response = await client.delete(base_url, headers=headers, json=payload, timeout=10)
                    else:  # post (default) — writes/complex queries get slightly more time
                        send_as = tool_config.get("api", {}).get("send_as", "") or tool_config.get("send_as", "")
                        if send_as == "query_params":
                            response = await client.post(base_url, headers=headers, params=payload, timeout=15)
                        else:
                            response = await client.post(base_url, headers=headers, json=payload, timeout=15)

                try:
                    data = response.json()
                except Exception:
                    data = {"error": "Invalid response", "status_code": response.status_code}
                logger.info(f"[tool:{sanitized_name}] status={response.status_code} response={data}")

            await params.result_callback({
                "operation": sanitized_name,
                "request": payload,
                "response": data,
            })

        except Exception as e:
            logger.error(f"[tool:{sanitized_name}] error: {e}\n{traceback.format_exc()}")
            await params.result_callback({"error": str(e)})

    return handler