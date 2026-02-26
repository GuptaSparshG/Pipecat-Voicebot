"""
Redis → Pipecat (Azure Realtime Beta LLM) configuration builder.

Analogous to gen_config.py but for the pipecat bot architecture.
Loads system prompt, greeting, and tools from Redis and converts them
into pipecat-compatible types (FunctionSchema, ToolsSchema, async handlers).

Human-transfer tool is kept file-based (not Redis) because it sends a
Genesys disconnect event with convIntent — not a normal API call.
"""

import os
import traceback
import asyncio
import json
from enum import Enum
from datetime import datetime
from typing import Optional, Dict, Any, Tuple, List

import httpx
import redis as redis_lib
from dotenv import load_dotenv
from loguru import logger

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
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

tool_base_url = os.getenv("TOOL_BASE_URL", "https://agentsvr.saudia.aionos.ai")


# =====================================================================
# INTENT ENUM
# =====================================================================

class ConvIntent(str, Enum):
    """
    Intents sent as convIntent in the Genesys disconnect event during
    human transfer. Genesys Architect uses this to route the call.
    """
    FlightStatus = "FlightStatus"
    Cancellation = "Cancellation"


# =====================================================================
# HUMAN TRANSFER TOOL SCHEMA  (file-based — not from Redis)
# =====================================================================

# This schema is injected into every Genesys bot session alongside the
# Redis tools. The handler is NOT a normal API call — it sends a Genesys
# AudioHook disconnect message, so it must stay hardcoded here.
HUMAN_TRANSFER_TOOL_SCHEMA = {
    "type": "function",
    "name": "transfer_to_agent",
    "description": (
        "Transfer the caller to a human agent when they explicitly request one "
        "or when the bot cannot resolve the issue. Always call this when the "
        "customer asks to speak to a person or agent."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "description": "The reason for transferring to a human agent",
            },
            "intent": {
                "type": "string",
                "enum": [e.value for e in ConvIntent],
                "description": (
                    "The customer's primary intent that triggered the transfer. "
                    "Use 'FlightStatus' for flight status / schedule queries, "
                    "'Cancellation' for cancellation or refund requests."
                ),
            },
        },
        "required": ["reason", "intent"],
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
    return payload.get("data", payload)  # unwrap {"success": true, "data": {...}}


def _extract_config(data: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
    """Pull systemPrompt, greetingMessage, and tools out of a parsed config dict."""
    config_obj = data.get("config", {})
    system_prompt = config_obj.get("systemPrompt", "")
    greeting_message = config_obj.get("greetingMessage", "")
    tools_dict = data.get("tools", {})

    # Replace date placeholder — same pattern as the old file-based load_system_prompt()
    today = datetime.now().strftime("%Y-%m-%d")
    system_prompt = system_prompt.replace("{{TODAY_DATE}}", today)

    return system_prompt, greeting_message, tools_dict


def load_config_from_redis() -> Tuple[Optional[str], Optional[str], Dict[str, Any]]:
    """
    Connect to Redis and load the agent config for the configured email key.
    Falls back to indigo_default.json if Redis is unavailable or the key is missing.

    Environment variables used:
        REDIS_HOST, REDIS_PORT (default 6379), REDIS_PASSWORD, REDIS_EMAIL_KEY

    Returns:
        (system_prompt, greeting_message, tools_dict)
    """
    HOST = os.getenv("REDIS_HOST")
    PORT = int(os.getenv("REDIS_PORT", "6379"))
    PASSWORD = os.getenv("REDIS_PASSWORD")
    EMAIL_KEY = os.getenv("REDIS_EMAIL_KEY", "")

    data: Optional[Dict[str, Any]] = None

    try:
        r = redis_lib.Redis(host=HOST, port=PORT, password=PASSWORD, decode_responses=True)
        r.ping()
        logger.info("[pipecat_config] Connected to Redis")

        keys = r.keys("*")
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
            return None, None, {}

    system_prompt, greeting_message, tools_dict = _extract_config(data)
    logger.info(f"[pipecat_config] Config ready — {len(tools_dict)} tools loaded")
    return system_prompt, greeting_message, tools_dict


# =====================================================================
# TOOL SCHEMA BUILDER
# =====================================================================

def build_pipecat_tools_from_redis(
    tools_dict: Dict[str, Any]
) -> Tuple[List[dict], List[FunctionSchema]]:
    """
    Convert Redis tool configs into pipecat-compatible structures.

    Args:
        tools_dict: Raw tools dict from Redis (tool_name → tool_config)

    Returns:
        (tools_list, function_schemas)
        - tools_list: raw dicts for SessionProperties.tools (sent to the LLM)
        - function_schemas: FunctionSchema objects for ToolsSchema / OpenAILLMContext
    """
    tools_list: List[dict] = []
    function_schemas: List[FunctionSchema] = []

    for tool_name, tool_config in tools_dict.items():
        sanitized_name = sanitize_tool_name(tool_name)
        description = extract_description(tool_config)
        param_details, _ = extract_parameters(tool_config)

        properties: Dict[str, dict] = {}
        required: List[str] = []

        for p in param_details:
            param_schema: Dict[str, Any] = {"type": p["type"]}
            if p.get("description"):
                param_schema["description"] = p["description"]
            properties[p["name"]] = param_schema
            if p["required"]:
                required.append(p["name"])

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
# TOOL HANDLER BUILDER
# =====================================================================

def build_redis_tool_handler(tool_name: str, tool_config: dict):
    """
    Build an async pipecat FunctionCallParams handler from a Redis tool config.

    The returned coroutine makes an HTTP call to the tool's configured endpoint
    and passes the JSON response back via params.result_callback.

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

            payload = {
                p["name"]: args[p["name"]]
                for p in param_details
                if args.get(p["name"]) is not None
            }

            async with httpx.AsyncClient() as client:
                if http_method == "get":
                    response = await client.get(base_url, headers=headers, params=payload, timeout=100)
                elif http_method == "patch":
                    response = await client.patch(base_url, headers=headers, json=payload, timeout=10)
                elif http_method == "delete":
                    response = await client.delete(base_url, headers=headers, json=payload, timeout=10)
                else:  # post (default)
                    response = await client.post(base_url, headers=headers, json=payload, timeout=100)

                try:
                    data = response.json()
                except Exception:
                    data = {"error": "Invalid response", "status_code": response.status_code}

            await params.result_callback({
                "operation": sanitized_name,
                "request": payload,
                "response": data,
            })

        except Exception as e:
            logger.error(f"[tool:{sanitized_name}] error: {e}\n{traceback.format_exc()}")
            await params.result_callback({"error": str(e)})

    return handler
