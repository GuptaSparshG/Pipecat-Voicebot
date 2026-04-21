import asyncio
import json
import logging
import os
import time
import uuid
from datetime import datetime

from pipecat.frames.frames import LLMMessagesAppendFrame, LLMRunFrame

import aiohttp
import psutil
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

import uvicorn
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Request, WebSocket, status, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from prometheus_client import Gauge, Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

# ── WhatsApp Transport ──
from pipecat.transports.whatsapp.api import WhatsAppWebhookRequest, WhatsAppConnectCallValue
from pipecat.transports.whatsapp.client import WhatsAppClient

# from bot_fast_api import run_bot, run_bot_rtvi, run_bot_twilio
from bot_fast_api import run_bot, run_bot_rtvi, run_bot_whatsapp  # run_bot_twilio disabled (Twilio not in use)
from routing_enums import INTENT_SKILL_MAP

from session_registry import session_registry

# ──────────────────────────────────────────────────────────────
# [CHANGE] Import WebSocket broadcaster
# ──────────────────────────────────────────────────────────────
from transcription_broadcaster import broadcaster

# ──────────────────────────────────────────────────────────────
# [CHANGE] Import Kafka producer
# ──────────────────────────────────────────────────────────────
from transcription_kafka_producer import kafka_producer

########################################################################
# ──────────────────────────────────────────────────────────────
# ─── OpenTelemetry ───
# ──────────────────────────────────────────────────────────────
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry._logs import set_logger_provider
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter


load_dotenv(override=True)
logger = logging.getLogger(__name__)

HOST = os.getenv("SERVER_HOST", "0.0.0.0")
PORT = int(os.getenv("SERVER_PORT", "7860"))
POD_NAME = os.getenv("POD_NAME", "unknown")
MAX_CONCURRENT_BOTS = int(os.getenv("MAX_CONCURRENT_BOTS", "10"))

# ── WhatsApp env vars ──
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_WEBHOOK_VERIFICATION_TOKEN = os.getenv("WHATSAPP_WEBHOOK_VERIFICATION_TOKEN")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET")  # optional: for signature validation

# Global WhatsApp client (initialized in lifespan)
whatsapp_client: Optional[WhatsAppClient] = None
_aiohttp_session: Optional[aiohttp.ClientSession] = None



# # ─── OpenTelemetry Setup ──

###############

if os.getenv("OTEL_SDK_DISABLED", "false").lower() != "true":
    _otel_endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    _otel_resource = Resource.create({
        "service.name": os.getenv("OTEL_SERVICE_NAME", "agent-indigo"),
        "service.version": os.getenv("OTEL_SERVICE_VERSION", "1.0.0"),
        "deployment.environment": os.getenv("DEPLOYMENT_ENV", "uat"),
        "namespace.name": os.getenv("K8S_NAMESPACE", "default"),
        "host.name": os.getenv("HOSTNAME", "localhost"),
    })

    # Traces
    _tracer_provider = TracerProvider(resource=_otel_resource)
    _tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{_otel_endpoint}/v1/traces")))
    trace.set_tracer_provider(_tracer_provider)
    tracer = trace.get_tracer(__name__)

    # Logs — match working reference pattern
    _logger_provider = LoggerProvider(resource=_otel_resource)
    _logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{_otel_endpoint}/v1/logs")))
    set_logger_provider(_logger_provider)

    _otel_handler = LoggingHandler(level=logging.INFO, logger_provider=_logger_provider)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[
            logging.StreamHandler(),   # console output (keeps existing behavior)
            _otel_handler,             # OTel export to Alloy/Grafana
        ],
        force=True,
    )

    logger = logging.getLogger(__name__)
    logger.info("OpenTelemetry enabled — exporting to %s", _otel_endpoint)

else:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    logger = logging.getLogger(__name__)
    logger.info("OpenTelemetry disabled (OTEL_SDK_DISABLED=true)")

###############################################################



# ─── Metrics ───
active_bots = Gauge(
    "voice_active_bot_sessions",
    "Number of active bot sessions",
    ["pod"]
)

active_bots.labels(pod=os.getenv("POD_NAME", "unknown")).set(0)

total_sessions = Counter(
    "voice_total_bot_sessions",
    "Total bot sessions handled",
    ["pod"]
)
session_duration = Histogram(
    "voice_bot_session_duration_seconds",
    "Duration of bot sessions",
    ["pod"],
    buckets=[30, 60, 120, 300, 600, 1200, 1800, 3600]
)
rejected_sessions = Counter(
    "voice_rejected_sessions",
    "Sessions rejected due to capacity",
    ["pod"]
)

class SessionTracker:
    def __init__(self):
        self.active_sessions: dict[str, dict] = {}
        self._lock = asyncio.Lock()

    @property
    def count(self):
        return len(self.active_sessions)

    @property
    def at_capacity(self):
        return self.count >= MAX_CONCURRENT_BOTS

    async def add(self, session_id: str, session_type: str, identifier: str):
        async with self._lock:
            self.active_sessions[session_id] = {
                "type": session_type,  # "genesys", "twilio", "webui"
                "identifier": identifier,  # phone_number, mobile_number, call_sid
                "started_at": asyncio.get_event_loop().time(),
                "pod": POD_NAME,
            }
            active_bots.labels(pod=POD_NAME).set(self.count)
            total_sessions.labels(pod=POD_NAME).inc()

    async def remove(self, session_id: str):
        async with self._lock:
            session = self.active_sessions.pop(session_id, None)
            active_bots.labels(pod=POD_NAME).set(self.count)
            if session:
                duration = asyncio.get_event_loop().time() - session["started_at"]
                session_duration.labels(pod=POD_NAME).observe(duration)

tracker = SessionTracker()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global whatsapp_client, _aiohttp_session

    logger.info(f"Starting Genesys-Pipecat bridge on {HOST}:{PORT}...")
    logger.info(f"Pod {POD_NAME} starting. Max concurrent bots: {MAX_CONCURRENT_BOTS}")
    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Start Kafka producer at server startup
    # ──────────────────────────────────────────────────────────────
    await kafka_producer.start()

    # ── WhatsApp client (only if env vars are configured) ──
    if WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID:
        _aiohttp_session = aiohttp.ClientSession()
        whatsapp_client = WhatsAppClient(
            whatsapp_token=WHATSAPP_TOKEN,
            phone_number_id=WHATSAPP_PHONE_NUMBER_ID,
            session=_aiohttp_session,
            whatsapp_secret=WHATSAPP_APP_SECRET,
        )
        logger.info("WhatsApp client initialized")
    else:
        logger.info("WhatsApp env vars not set — WhatsApp transport disabled")

    yield

    # Graceful shutdown — wait for active sessions to finish
    logger.info("Shutting down server...")
    if tracker.count > 0:
        logger.info(f"Shutting down with {tracker.count} active sessions. "
                    "Waiting for completion...")
        # Give sessions time to wrap up
        for _ in range(30):  # wait up to 30 seconds
            if tracker.count == 0:
                break
            await asyncio.sleep(1)
        logger.info(f"Shutdown complete. Remaining sessions: {tracker.count}")

    # ── Cleanup WhatsApp client ──
    if whatsapp_client:
        await whatsapp_client.terminate_all_calls()
        logger.info("WhatsApp calls terminated")
    if _aiohttp_session:
        await _aiohttp_session.close()

    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Stop Kafka producer at server shutdown
    # ──────────────────────────────────────────────────────────────
    await kafka_producer.stop()


app = FastAPI(
    title="Genesys-Pipecat Bridge",
    version="1.0.0",
    lifespan=lifespan,
)


##########################################
# ─── OpenTelemetry: Instrument FastAPI app ───
FastAPIInstrumentor.instrument_app(app)
##########################################

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check() -> Dict[str, Any]:
    proc = psutil.Process()
    mem_rss_mb = round(proc.memory_info().rss / 1024 / 1024, 1)
    asyncio_tasks = len(asyncio.all_tasks())
    return {
        "status": "healthy",
        "host": HOST,
        "port": PORT,
        "pod": POD_NAME,
        "active_sessions": tracker.count,
        "max_sessions": MAX_CONCURRENT_BOTS,
        "at_capacity": tracker.at_capacity,
        "memory_rss_mb": mem_rss_mb,
        "asyncio_tasks": asyncio_tasks,
    }

@app.get("/metrics")
async def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

@app.get("/ready")
async def readiness():
    """Returns 503 when at capacity so k8s stops sending new connections."""
    if tracker.at_capacity:
        return Response(status_code=503, content="at capacity")
    return {"status": "ready", "available_slots": MAX_CONCURRENT_BOTS - tracker.count}


# ──────────────────────────────────────────────────────────────
# [CHANGE] NEW ENDPOINT — List active sessions so observer knows
#          which session_id to subscribe to for live transcription
# ──────────────────────────────────────────────────────────────
@app.get("/sessions")
async def list_sessions():
    """List all active sessions. Use a session_id from here to connect to /transcription/{session_id}."""
    return {
        "active_sessions": {
            sid: {
                "type": info["type"],
                "identifier": info["identifier"],
                "pod": info["pod"],
            }
            for sid, info in tracker.active_sessions.items()
        }
    }



# ──────────────────────────────────────────────────────────────
# NEW — List transferable sessions
# ──────────────────────────────────────────────────────────────
# @app.get("/transfer/sessions")
# async def list_transferable_sessions():
#     """List all active Genesys sessions that can be transferred."""
#     return {"transferable_sessions": session_registry.list_sessions()}


@app.get("/transfer/sessions")
async def list_transferable_sessions():
    """List all active Genesys sessions that can be transferred."""
    registry_sessions = session_registry.list_sessions()

    transferable = []
    for sid, info in tracker.active_sessions.items():
        if "genesys" in info.get("type", ""):
            clean_sid = sid.split(":")[-1] if ":" in sid else sid
            transferable.append({
                "session_id": clean_sid,
                "phone_number": info["identifier"],
                "type": info["type"],
                "pod": info["pod"],
            })

    return {
        "transferable_sessions": transferable,
        "registry_sessions": registry_sessions,
    }

# ──────────────────────────────────────────────────────────────
# NEW — Transfer active Genesys call to human agent
# ──────────────────────────────────────────────────────────────
@app.post("/transfer/{session_id}")
async def transfer_to_human(session_id: str, request: Request):
    """
    Transfer an active Genesys call to a human agent.
    Use session_id from GET /transfer/sessions.
    Optional JSON body: {"reason": "...", "intent": "..."}
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    reason = body.get("reason", "Supervisor initiated transfer to human agent")
    intent = body.get("intent", "Other_Query")

    session = session_registry.get(session_id)
    if not session:
        return {
            "status": "error",
            "message": f"Session '{session_id}' not found. Use GET /transfer/sessions to list transferable sessions.",
        }

    logger.info(f"[Transfer] Initiating transfer for session: {session.session_id}, reason: {reason}")

    if intent not in INTENT_SKILL_MAP:
        intent = "Other_Query"
    routing = INTENT_SKILL_MAP[intent]
    queue = routing["Queue"].value
    skill = routing["Skill"].value
    queue_name = routing["QueueName"]

    try:
        serializer = session.serializer
        ws = session.websocket
        task = session.task
        extra = session.extra or {}
        call_data = extra.get("call_data", {})
        messages_catalog = extra.get("messages_catalog", {})
        bot_stopped_speaking = extra.get("bot_stopped_speaking")
        input_vars = call_data.get("_input_vars", {})

        output_vars = {
            "Agent_Transfer": "true",
            "Queue": queue,
            "Skill": skill,
            "Language": input_vars.get("SF_language") or call_data.get("Language", "English"),
            "PNR": call_data.get("PNR", ""),
            "FirstName": call_data.get("FirstName") or call_data.get("Loyalty_First_Name__c", ""),
            "LastName": call_data.get("LastName") or call_data.get("Loyalty_Last_Name__c", ""),
        }

        logger.info(f"[Transfer] Prepared output variables for transfer: {output_vars}")

        # Speak goodbye message before transferring (mirrors _speak_timeout_goodbye_and_transfer)
        lang_key = "hi" if str(output_vars["Language"]).strip().lower() == "hindi" else "en"
        goodbye_msg = (messages_catalog.get("MSG_TIMEOUT_GOODBYE") or {}).get(lang_key, "")
        llm = extra.get("llm")
        if goodbye_msg and bot_stopped_speaking:
            bot_stopped_speaking.clear()
            if llm and hasattr(llm, "inject_text_input"):
                # Barge-in: cancel whatever the bot is currently saying
                if hasattr(llm, "cancel_current_response"):
                    await llm.cancel_current_response()
                # Azure Voice Live: inject text then trigger response
                await llm.inject_text_input(f'[system: say exactly this and nothing else: "{goodbye_msg}"]')
                if hasattr(llm, "trigger_response"):
                    try:
                        await llm.trigger_response()
                    except Exception as e:
                        logger.warning(f"[Transfer] trigger_response failed: {e}")
            elif task:
                # Standard LLMs: queue frames atomically
                goodbye_frame = [{"role": "user", "content": f'[system: say exactly this and nothing else: "{goodbye_msg}"]'}]
                await task.queue_frames([
                    LLMMessagesAppendFrame(messages=goodbye_frame),
                    LLMRunFrame(),
                ])
            try:
                await asyncio.wait_for(bot_stopped_speaking.wait(), timeout=12.0)
                logger.info(f"[Transfer] Goodbye spoken for session {session.session_id}")
            except asyncio.TimeoutError:
                logger.warning(f"[Transfer] Timed out waiting for goodbye — proceeding with transfer")

        serializer.set_output_variables(output_vars)
        disconnect_msg = serializer.create_disconnect_message(
            reason="completed", action="transfer", output_variables=output_vars, info=reason,
        )
        await ws.send_text(json.dumps(disconnect_msg))

        logger.info(f"[Transfer] Successfully transferred session: {session.session_id}, intent='{intent}', output_vars={output_vars}")
        return {"status": "success", "session_id": session.session_id, "reason": reason, "intent": intent}
    except Exception as e:
        logger.error(f"[Transfer] Failed for session {session.session_id}: {e}")
        return {"status": "error", "message": str(e)}


######### Whatsapp message input ############

# ──────────────────────────────────────────────────────────────
# NEW — Inject text message into active call (e.g. from WhatsApp)
# ──────────────────────────────────────────────────────────────

@app.post("/message/{session_id}")
async def inject_message(session_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        return {"status": "error", "message": "JSON body required with 'text' field"}

    text = body.get("text", "").strip()
    if not text:
        return {"status": "error", "message": "'text' field is required"}

    session = session_registry.get(session_id)
    if not session:
        return {"status": "error", "message": f"Session '{session_id}' not found"}

    logger.info(f"[Message] Injecting into session {session.session_id}: {text}")

    try:
        llm = session.extra.get("llm")

        # Azure Voice Live
        if llm and hasattr(llm, 'inject_text_input'):
            await llm.inject_text_input(text)
            logger.info(f"[Message] Injected via Voice Live")
            return {"status": "success", "session_id": session.session_id, "text": text}

        # Standard LLMs
        if session.task:
            from pipecat.frames.frames import LLMMessagesAppendFrame, LLMRunFrame
            msg = [{"role": "user", "content": text}]
            await session.task.queue_frames([LLMMessagesAppendFrame(messages=msg), LLMRunFrame()])
            logger.info(f"[Message] Injected via pipeline frames")
            return {"status": "success", "session_id": session.session_id, "text": text}

        return {"status": "error", "message": "No LLM or task found"}
    except Exception as e:
        logger.error(f"[Message] Failed: {e}")
        return {"status": "error", "message": str(e)}

####### Phone number mapping endpoint for whatsapp #####

@app.post("/message/phone/{phone_number:path}")
async def inject_message_by_phone(phone_number: str, request: Request):
    try:
        body = await request.json()
    except Exception as e:
        logger.error(f"[WhatsApp] /message/phone/{phone_number} — failed to parse JSON body: {e}")
        return {"status": "error", "message": "JSON body required with 'text' field"}

    logger.info(f"[WhatsApp] /message/phone/{phone_number} — raw body: {body}")

    raw_text = body.get("text", "").strip()
    if not raw_text:
        logger.warning(f"[WhatsApp] /message/phone/{phone_number} — 'text' field missing or empty in body: {body}")
        return {"status": "error", "message": "'text' field is required"}

    text = f"[WhatsApp reply from customer]: {raw_text}"
    logger.info(f"[WhatsApp] /message/phone/{phone_number} — injecting: {text}")

    # Find session by phone number from tracker
    session_id = None
    for sid, info in tracker.active_sessions.items():
        if info.get("identifier") == phone_number and "genesys" in info.get("type", ""):
            session_id = sid.split(":")[-1] if ":" in sid else sid
            break

    if not session_id:
        return {"status": "error", "message": f"No active session for phone '{phone_number}'"}

    session = session_registry.get(session_id)
    if not session:
        return {"status": "error", "message": f"Session '{session_id}' not found in registry"}

    try:
        llm = session.extra.get("llm")

        if llm and hasattr(llm, 'inject_text_input'):
            await llm.inject_text_input(text)
            return {"status": "success", "session_id": session_id, "phone": phone_number, "text": text}

        if session.task:
            from pipecat.frames.frames import LLMMessagesAppendFrame, LLMRunFrame
            msg = [{"role": "user", "content": text}]
            await session.task.queue_frames([LLMMessagesAppendFrame(messages=msg), LLMRunFrame()])
            return {"status": "success", "session_id": session_id, "phone": phone_number, "text": text}

        return {"status": "error", "message": "No LLM or task found"}
    except Exception as e:
        logger.error(f"[Message] Failed for {phone_number}: {e}")
        return {"status": "error", "message": str(e)}

# ──────────────────────────────────────────────────────────────
# [CHANGE] NEW ENDPOINT — Real-time transcription observer feed
#          (WebSocket). Frontend can also consume from Kafka instead.
# ──────────────────────────────────────────────────────────────
@app.websocket("/transcription/{session_id}")
async def transcription_feed(websocket: WebSocket, session_id: str):
    """Observer connects here to receive real-time transcription for a specific session."""
    if websocket.url.scheme != "wss":
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    api_key = websocket.query_params.get("x-api-key")
    if api_key != os.getenv("GENESYS_API_KEY"):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    if session_id not in tracker.active_sessions:
        await websocket.accept()
        await websocket.send_json({
            "event": "error",
            "message": f"Session '{session_id}' not found. Use GET /sessions to list active sessions."
        })
        await websocket.close(code=1008)
        return

    await broadcaster.handle_observer(session_id, websocket)


# ──────────────────────────────────────────────────────────────
# WhatsApp Webhook — GET (verification) + POST (call events)
# ──────────────────────────────────────────────────────────────

@app.get("/whatsapp")
async def whatsapp_verify(request: Request):
    """WhatsApp webhook verification — called once by Meta when you set up the webhook URL."""
    if not whatsapp_client:
        return Response(status_code=503, content="WhatsApp transport not configured")
    if not WHATSAPP_WEBHOOK_VERIFICATION_TOKEN:
        return Response(status_code=503, content="WHATSAPP_WEBHOOK_VERIFICATION_TOKEN not set")
    try:
        result = await whatsapp_client.handle_verify_webhook_request(
            params=dict(request.query_params),
            expected_verification_token=WHATSAPP_WEBHOOK_VERIFICATION_TOKEN,
        )
        logger.info("WhatsApp webhook verification successful")
        return result
    except ValueError as e:
        logger.warning(f"WhatsApp webhook verification failed: {e}")
        return Response(status_code=403, content="Verification failed")


# @app.post("/whatsapp")
# async def whatsapp_webhook(request: Request, background_tasks: BackgroundTasks):
#     """WhatsApp webhook — receives incoming call events from Meta."""
#     if not whatsapp_client:
#         return Response(status_code=503, content="WhatsApp transport not configured")

#     raw_body = await request.body()
#     sha256_signature = request.headers.get("X-Hub-Signature-256")

#     # [DEBUG] Log raw body to diagnose call event structure — remove after fix
#     logger.info(f"[WhatsApp DEBUG] Raw webhook body: {raw_body.decode('utf-8', errors='replace')}")

#     # --- Step 1: Handle call_permission_reply BEFORE attempting WhatsAppWebhookRequest parse ---
#     # When a user accepts the call permission prompt on WhatsApp, Meta sends a webhook with
#     # field: "messages" containing an interactive message of type "call_permission_reply".
#     # WhatsAppWebhookRequest only parses field: "calls" events, so this arrives as a parse
#     # failure and was silently ignored. We must acknowledge it with 200 so Meta knows delivery
#     # succeeded, and log it for visibility. The actual "connect" call event arrives separately
#     # after the permission is granted.
#     try:
#         _data = json.loads(raw_body)
#         for _entry in _data.get("entry", []):
#             for _change in _entry.get("changes", []):
#                 _value = _change.get("value", {})
#                 for _msg in _value.get("messages", []):
#                     if _msg.get("type") == "interactive":
#                         _interactive = _msg.get("interactive", {})
#                         if _interactive.get("type") == "call_permission_reply":
#                             _reply_id = _interactive.get("call_permission_reply", {}).get("id", "")
#                             # OLD: return {"status": "permission_received"}  — removed early return so call connect can still be processed below
#                             logger.info(f"[WhatsApp] call_permission_reply received — id={_reply_id}. Continuing to process.")
#     except Exception as _e:
#         logger.debug(f"[WhatsApp] call_permission_reply pre-check failed (non-critical): {_e}")

#     # --- Step 2: Parse actual call events (field: "calls") ---
#     # try:
#     #     body = WhatsAppWebhookRequest.model_validate_json(raw_body)
#     # except Exception as e:
#     #     # OLD: logger.info("[WhatsApp] Non-call webhook received — ignoring")
#     #     # OLD: return {"status": "ignored"}
#     #     logger.warning(f"[WhatsApp] Parse failed — passing raw to client: {e}")
#     #     try:
#     #         await whatsapp_client.handle_webhook_request(
#     #             None,  # body not parsed
#     #             connection_callback=connection_callback,
#     #             raw_body=raw_body,
#     #             sha256_signature=sha256_signature,
#     #         )
#     #     except Exception as inner_e:
#     #         logger.error(f"[WhatsApp] Raw handling also failed: {inner_e}")
#     #     return {"status": "ok"}

#     # if body.object != "whatsapp_business_account":
#     #     # [FIX] Same reason — return 200 not 400 for unknown object types.
#     #     # OLD: logger.warning(f"[WhatsApp] Unexpected object type: {body.object}")
#     #     # OLD: return Response(status_code=400, content="Invalid object type")
#     #     logger.info(f"[WhatsApp] Unknown object type: {body.object} — ignoring")
#     #     return {"status": "ignored"}

#     await whatsapp_client.handle_webhook_request(
#     None,
#     connection_callback=connection_callback,
#     raw_body=raw_body,
#     sha256_signature=sha256_signature,
#     )
#     return {"status": "ok"}

#     # Extract caller phone number from the first connect event (for session tracking)
#     caller_phone = ""
#     try:
#         for entry in body.entry:
#             for change in entry.changes:
#                 if isinstance(change.value, WhatsAppConnectCallValue):
#                     for call in change.value.calls:
#                         if call.event == "connect":
#                             caller_phone = call.from_
#                             break
#     except Exception:
#         pass  # non-critical — session still works without phone number

#     organization_id = os.getenv("ORGANIZATION_ID", "unknown")
#     email = os.getenv("REDIS_EMAIL_KEY", "unknown")
#     session_id = f"whatsapp-{caller_phone or 'unknown'}-{str(uuid.uuid4())[:8]}"
#     track_id = f"{POD_NAME}:whatsapp:{session_id}"

#     if tracker.at_capacity:
#         logger.warning(f"[WhatsApp] Pod {POD_NAME} at capacity — rejecting call from {caller_phone}")
#         rejected_sessions.labels(pod=POD_NAME).inc()
#         return Response(status_code=503, content="at capacity")

#     async def connection_callback(connection):
#         """Called by WhatsAppClient once WebRTC is established."""
#         logger.info(f"[WhatsApp] WebRTC connection ready for {session_id}")
#         await tracker.add(track_id, "whatsapp", caller_phone or "unknown")
#         await kafka_producer.publish_session_event(track_id, "session_started", {
#             "type": "whatsapp",
#             "identifier": caller_phone or "unknown",
#         })

#         async def _run():
#             try:
#                 await run_bot_whatsapp(
#                     connection,
#                     phone_number=caller_phone,
#                     session_id=session_id,
#                     organization_id=organization_id,
#                     email=email,
#                     track_id=track_id,
#                 )
#             except Exception as e:
#                 logger.error(f"[WhatsApp] Exception in run_bot_whatsapp: {e}", exc_info=True)
#             finally:
#                 await tracker.remove(track_id)
#                 logger.info(f"[WhatsApp] Session ended: {session_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")

#         background_tasks.add_task(_run)

#     try:
#         await whatsapp_client.handle_webhook_request(
#             body,
#             connection_callback=connection_callback,
#             raw_body=raw_body,
#             sha256_signature=sha256_signature,
#         )
#     except ValueError as e:
#         logger.warning(f"[WhatsApp] Webhook processing warning: {e}")
#     except Exception as e:
#         logger.error(f"[WhatsApp] Webhook processing error: {e}", exc_info=True)
#         return Response(status_code=500, content="Internal error")

#     return {"status": "ok"}

@app.post("/whatsapp")
async def whatsapp_webhook(request: Request, background_tasks: BackgroundTasks):

    if not whatsapp_client:
        return Response(status_code=503, content="WhatsApp transport not configured")

    raw_body = await request.body()
    sha256_signature = request.headers.get("X-Hub-Signature-256")

    logger.info(f"[WhatsApp DEBUG] Raw webhook body: {raw_body.decode('utf-8', errors='replace')}")

    # -------------------------------
    # STEP 1 — Handle permission (just logging)
    # -------------------------------
    try:
        data = json.loads(raw_body)
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []):
                    if msg.get("type") == "interactive":
                        interactive = msg.get("interactive", {})
                        if interactive.get("type") == "call_permission_reply":
                            logger.info("[WhatsApp] call_permission_reply received — continuing")
    except Exception:
        pass

    # -------------------------------
    # STEP 2 — Parse request (MANDATORY)
    # -------------------------------
    try:
        body = WhatsAppWebhookRequest.model_validate_json(raw_body)
    except Exception as e:
        logger.warning(f"[WhatsApp] Parse failed — ignoring non-call event: {e}")
        return {"status": "ok"}   # IMPORTANT: don't crash

    # -------------------------------
    # STEP 3 — Extract caller (optional)
    # -------------------------------
    caller_phone = "unknown"
    try:
        for entry in body.entry:
            for change in entry.changes:
                if isinstance(change.value, WhatsAppConnectCallValue):
                    for call in change.value.calls:
                        if call.event == "connect":
                            caller_phone = call.from_
    except Exception:
        pass

    # -------------------------------
    # STEP 4 — Session setup
    # -------------------------------
    organization_id = os.getenv("ORGANIZATION_ID", "unknown")
    email = os.getenv("REDIS_EMAIL_KEY", "unknown")

    session_id = f"whatsapp-{caller_phone}-{str(uuid.uuid4())[:8]}"
    track_id = f"{POD_NAME}:whatsapp:{session_id}"

    if tracker.at_capacity:
        logger.warning("[WhatsApp] Capacity reached")
        rejected_sessions.labels(pod=POD_NAME).inc()
        return Response(status_code=503, content="at capacity")

    # -------------------------------
    # STEP 5 — DEFINE CALLBACK (IMPORTANT)
    # -------------------------------
    async def connection_callback(connection):
        logger.info(f"[WhatsApp] WebRTC connection ready for {session_id}")

        await tracker.add(track_id, "whatsapp", caller_phone)

        await kafka_producer.publish_session_event(track_id, "session_started", {
            "type": "whatsapp",
            "identifier": caller_phone,
        })

        async def _run():
            try:
                await run_bot_whatsapp(
                    connection,
                    phone_number=caller_phone,
                    session_id=session_id,
                    organization_id=organization_id,
                    email=email,
                    track_id=track_id,
                )
            except Exception as e:
                logger.error(f"[WhatsApp] Bot error: {e}", exc_info=True)
            finally:
                await tracker.remove(track_id)
                logger.info(f"[WhatsApp] Session ended: {session_id}")

        background_tasks.add_task(_run)

    # -------------------------------
    # STEP 6 — Call Pipecat (CORRECT WAY)
    # -------------------------------
    try:
        await whatsapp_client.handle_webhook_request(
            body,   # ✅ NOT None
            connection_callback=connection_callback,
            raw_body=raw_body,
            sha256_signature=sha256_signature,
        )
    except Exception as e:
        logger.error(f"[WhatsApp] Webhook error: {e}", exc_info=True)
        return Response(status_code=500, content="Internal error")

    return {"status": "ok"}

@app.post("/connect")
async def bot_connect(request: Request) -> Dict[Any, Any]:
    """Returns WebSocket URL for the web UI (RTVI client)"""
    # Use forwarded host (ngrok) if available, otherwise fallback to local
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", f"{HOST}:{PORT}")
    proto = "wss" if request.headers.get("x-forwarded-proto") == "https" else "ws"
    
    # Extract mobileNumber from request body if provided
    try:
        body = await request.json()
        mobile_number = body.get("mobileNumber", "")
        organization_id = body.get("organizationId", "")
        email = body.get("email", "")
    except Exception:
        print("No JSON body in /connect request, defaulting mobileNumber to empty string")
        mobile_number = ""
        organization_id = ""
        email = ""
    # Build WebSocket URL with mobileNumber and organizationId as query parameters if provided
    ws_url = f"{proto}://{host}/ws"
    GENESYS_API_KEY = os.getenv("GENESYS_API_KEY")
    if GENESYS_API_KEY:
        ws_url += f"?x-api-key={GENESYS_API_KEY}"
    if mobile_number:
        ws_url += f"&mobileNumber={mobile_number}"
    if organization_id:
        ws_url += f"&organizationId={organization_id}"
    if email:
        ws_url += f"&email={email}"    
    
    logger.info(f"Connect request - mobileNumber: {mobile_number}, organizationId: {organization_id}")
    return {"ws_url": ws_url}


# ✅ WEB UI connects here — RTVI + ProtobufSerializer (same as old working setup)
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    logger.info(f"WebSocket connection attempt with URL: {websocket.url} and {websocket.url.scheme} and query params: {websocket.query_params}")
    # if websocket.url.scheme != "wss":
    #     await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
    #     return
    # [DISABLED FOR LOCAL TESTING — re-enable for production]
    # proto = websocket.headers.get("x-forwarded-proto")
    # if proto != "https":
    #     await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
    #     return

    # logger.info(f"WebSocket connection attempt with query params: {websocket.query_params}")
    # api_key = websocket.query_params.get("x-api-key")
    # if api_key != os.getenv("GENESYS_API_KEY"):
    #     await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
    #     return

    # Check capacity before accepting
    if tracker.at_capacity:
        logger.warning(f"Pod {POD_NAME} at capacity ({tracker.count}/{MAX_CONCURRENT_BOTS}). "
                       "Rejecting Web UI connection.")
        rejected_sessions.labels(pod=POD_NAME).inc()
        await websocket.close(code=1013)
        return

    await websocket.accept()
    # Extract mobileNumber from query parameters if provided
    mobile_number = websocket.query_params.get("mobileNumber", "")
    organization_id = websocket.query_params.get("organizationId", os.getenv("ORGANIZATION_ID", "unknown"))
    email = websocket.query_params.get("email", os.getenv("REDIS_EMAIL_KEY", "unknown"))
    session_id = f"web-{mobile_number or 'unknown'}"
    
    logger.info(f"Web UI connected via /ws - mobileNumber: {mobile_number}, organizationId: {organization_id}, email: {email}, session_id: {session_id}")
    
    await tracker.add(session_id, "webui", mobile_number or "unknown")
    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Publish session_started to Kafka
    # ──────────────────────────────────────────────────────────────
    await kafka_producer.publish_session_event(session_id, "session_started", {
        "type": "webui",
        "identifier": mobile_number or "unknown",
    })
    try:
        # [CHANGE] Pass session_id as track_id for broadcaster/Kafka
        await run_bot_rtvi(websocket, mobile_number=mobile_number, organization_id=organization_id, session_id=session_id, email=email, track_id=session_id)
    except Exception as e:
        logger.error(f"Exception in run_bot_rtvi: {e}", exc_info=True)
    finally:
        await tracker.remove(session_id)
        logger.info(f"Web UI session ended: {session_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")


# ✅ GENESYS also connects here (old URL kept for compatibility)
@app.websocket("/intelliconverse/tel:{phone_number}")
async def genesys_audiohook_endpoint(websocket: WebSocket, phone_number: str):
    # Check capacity before accepting
    if tracker.at_capacity:
        logger.warning(f"Pod {POD_NAME} at capacity ({tracker.count}/{MAX_CONCURRENT_BOTS}). "
                       "Rejecting Genesys audiohook connection.")
        rejected_sessions.labels(pod=POD_NAME).inc()
        await websocket.close(code=1013)
        return

    api_key = websocket.headers.get("X-Api-Key")
    # organization_id = websocket.headers.get("Audiohook-Organization-Id", os.getenv("ORGANIZATION_ID", "unknown"))
    organization_id =os.getenv("ORGANIZATION_ID", "unknown")
    email = websocket.headers.get("Audiohook-Email", os.getenv("REDIS_EMAIL_KEY", "unknown"))
    raw_session_id = websocket.headers.get("Audiohook-Session-Id", "unknown-session")
    # session_id = f"genesys-{raw_session_id}"
    session_id = f"genesys-{phone_number}-{raw_session_id}" ###### Added to display the number in the session ID of genesys
    print(f"Received WebSocket connection with headers: {websocket.headers}")
    logger.info(f"Genesys WebSocket connection attempt for phone number: {phone_number} with API Key: {api_key}")
    require_api_key = os.getenv("REQUIRE_API_KEY", "false").lower() == "true"
    if require_api_key and api_key != os.getenv("GENESYS_API_KEY"):
        logger.error("Unauthorized connection attempt: Invalid API Key")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    logger.info(f"[{session_id}] WebSocket connection attempt.")
    await websocket.accept()
    wss_connect_time = time.monotonic()
    print(f"\n{'='*60}", flush=True)
    print(f"[WSS-CONNECT] {datetime.utcnow().isoformat()}Z", flush=True)
    print(f"  phone={phone_number}  session={session_id}", flush=True)
    print(f"{'='*60}\n", flush=True)
    logger.info(f"Genesys connected via /intelliconverse/tel - phone_number: {phone_number} and session_id: {session_id}")

    # Use a composite session ID for tracking
    track_id = f"{POD_NAME}:genesys_audiohook:{session_id}"
    await tracker.add(track_id, "genesys_audiohook", phone_number)
    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Publish session_started to Kafka
    # ──────────────────────────────────────────────────────────────
    await kafka_producer.publish_session_event(track_id, "session_started", {
        "type": "genesys_audiohook",
        "identifier": phone_number,
    })

    try:
        # [CHANGE] Pass track_id for broadcaster/Kafka. session_id untouched for logs.
        await run_bot(websocket, phone_number=phone_number, session_id=session_id, organization_id=organization_id, email=email, track_id=track_id, wss_connect_time=wss_connect_time)
    except Exception as e:
        logger.error(f"Exception in run_bot: {e}", exc_info=True)
    finally:
        await tracker.remove(track_id)
        await session_registry.unregister(session_id)  # guard: covers crash before on_client_disconnected fires
        logger.info(f"Genesys audiohook session ended: {track_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")


# ─────────────────────────────────────────────────────────────
# TWILIO — disabled (Twilio integration not in use)
# ─────────────────────────────────────────────────────────────

# @app.post("/twilio/incoming", response_class=PlainTextResponse)
# async def twilio_incoming_call(request: Request):
#     """Twilio hits this when a call comes in. Returns TwiML to start a Media Stream."""
#     form_data = await request.form()
#     caller = form_data.get("From", "unknown")
#     call_sid = form_data.get("CallSid", "")
#
#     logger.info(f"[Twilio] Incoming call from {caller}, CallSid={call_sid}")
#
#     host = request.headers.get("x-forwarded-host") or request.headers.get("host", f"{HOST}:{PORT}")
#     scheme = "wss" if request.headers.get("x-forwarded-proto") == "https" else "ws"
#     ws_url = f"{scheme}://{host}/twilio/ws"
#
#     twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
# <Response>
#     <Connect>
#         <Stream url="{ws_url}">
#             <Parameter name="caller" value="{caller}" />
#             <Parameter name="callSid" value="{call_sid}" />
#         </Stream>
#     </Connect>
# </Response>"""
#
#     return PlainTextResponse(content=twiml, media_type="application/xml")
#
#
# @app.websocket("/twilio/ws")
# async def twilio_media_stream(websocket: WebSocket):
#     if tracker.at_capacity:
#         logger.warning(f"Pod {POD_NAME} at capacity ({tracker.count}/{MAX_CONCURRENT_BOTS}). "
#                        "Rejecting Twilio connection.")
#         rejected_sessions.labels(pod=POD_NAME).inc()
#         await websocket.close(code=1013)
#         return
#
#     await websocket.accept()
#     email = os.getenv("REDIS_EMAIL_KEY", "unknown")
#
#     stream_sid = ""
#     phone_number = ""
#     call_sid = ""
#     session_id = ""
#
#     try:
#         while True:
#             raw = await websocket.receive_text()
#             data = json.loads(raw)
#             event = data.get("event", "")
#
#             if event == "connected":
#                 logger.info("[Twilio WS] Connected event received")
#                 continue
#
#             if event == "start":
#                 start_info = data.get("start", {})
#                 stream_sid = start_info.get("streamSid", "")
#                 call_sid = start_info.get("callSid", "")
#                 custom_params = start_info.get("customParameters", {})
#                 phone_number = custom_params.get("caller", "")
#                 session_id = f"twilio-{stream_sid}"
#                 logger.info(
#                     f"[Twilio WS] Stream started | "
#                     f"streamSid={stream_sid} callSid={call_sid} caller={phone_number}"
#                 )
#                 break
#     except Exception as e:
#         logger.error(f"[Twilio WS] Error during handshake: {e}", exc_info=True)
#         return
#
#     await tracker.add(session_id, "twilio", f"{phone_number}:{call_sid}")
#     await kafka_producer.publish_session_event(session_id, "session_started", {
#         "type": "twilio",
#         "identifier": f"{phone_number}:{call_sid}",
#     })
#     try:
#         await run_bot_twilio(websocket, stream_sid=stream_sid, call_sid=call_sid, phone_number=phone_number, email=email, track_id=session_id)
#     except Exception as e:
#         logger.error(f"Exception in run_bot_twilio: {e}", exc_info=True)
#     finally:
#         await tracker.remove(session_id)
#         logger.info(f"Twilio session ended: {session_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")


async def main():
    config = uvicorn.Config(
        app,
        host=HOST,
        port=PORT,
        log_level="info",
    )
    server = uvicorn.Server(config)
    await server.serve()
 

if __name__ == "__main__":
    asyncio.run(main())

# ngrok http --domain=pseudoorganic-skylar-hedgehoggy.ngrok-free.dev 7860

#### curl http://localhost:7860/metrics
#### curl http://localhost:7860/health
#### curl http://localhost:7860/ready
#### curl http://localhost:7860/sessions          # [CHANGE] NEW — list active sessions
#### curl http://localhost:7860/transfer/sessions
#### Human Call Transfer
# curl -X POST "http://localhost:7860/transfer/genesys-+917007998199-b6777300-903d-4d45-a505-20ebc6fe9434" \
#   -H "Content-Type: application/json" \
#   -d '{"reason": "Supervisor transfer", "intent": "FlightStatus"}'


###### Sending Whatsapp message 
# curl -X POST "https://gecko-top-painfully.ngrok-free.app/message/genesys-9891646950-1eb42963-a8ae-42e5-b97b-9318cf2d3420" \
#   -H "Content-Type: application/json" \
#   -d '{"text": "B4WBSR"}'

##### WhatsApp phone number mapping with session id ######

# curl -X POST "https://gecko-top-painfully.ngrok-free.app/message/phone/+917007998199" \
#   -H "Content-Type: application/json" \
#   -d '{"text": "My PNR is B4WBSR"}'