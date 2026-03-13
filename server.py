####### This is working with the Genesys and Webcall 

######

# import asyncio
# import logging
# import os
# from contextlib import asynccontextmanager
# from typing import Any, Dict

# import uvicorn
# from dotenv import load_dotenv
# from fastapi import FastAPI, Request, WebSocket, status
# from fastapi.middleware.cors import CORSMiddleware

# from bot_fast_api import run_bot, run_bot_rtvi

# load_dotenv(override=True)
# logger = logging.getLogger(__name__)

# HOST = os.getenv("SERVER_HOST", "0.0.0.0")
# PORT = int(os.getenv("SERVER_PORT", "7860"))


# @asynccontextmanager
# async def lifespan(app: FastAPI):
#     logger.info(f"Starting Genesys-Pipecat bridge on {HOST}:{PORT}...")
#     yield
#     logger.info("Shutting down server...")


# app = FastAPI(
#     title="Genesys-Pipecat Bridge",
#     version="1.0.0",
#     lifespan=lifespan,
# )

# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=["*"],
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
# )


# @app.get("/health")
# async def health_check() -> Dict[str, Any]:
#     return {"status": "healthy", "host": HOST, "port": PORT}


# @app.post("/connect")
# async def bot_connect(request: Request) -> Dict[Any, Any]:
#     """Returns WebSocket URL for the web UI (RTVI client)"""
#     # Use forwarded host (ngrok) if available, otherwise fallback to local
#     host = request.headers.get("x-forwarded-host") or request.headers.get("host", f"{HOST}:{PORT}")
#     proto = "wss" if request.headers.get("x-forwarded-proto") == "https" else "ws"
    
#     # Extract mobileNumber from request body if provided
#     try:
#         body = await request.json()
#         mobile_number = body.get("mobileNumber", "")
#     except Exception:
#         print("No JSON body in /connect request, defaulting mobileNumber to empty string")
#         mobile_number = ""
    
#     # Build WebSocket URL with mobileNumber as query parameter if provided
#     ws_url = f"{proto}://{host}/ws"
#     if mobile_number:
#         ws_url += f"?mobileNumber={mobile_number}"
    
#     logger.info(f"Connect request - mobileNumber: {mobile_number}")
#     return {"ws_url": ws_url}


# # ✅ WEB UI connects here — RTVI + ProtobufSerializer (same as old working setup)
# @app.websocket("/ws")
# async def websocket_endpoint(websocket: WebSocket):
#     await websocket.accept()
#     # Extract mobileNumber from query parameters if provided
#     mobile_number = websocket.query_params.get("mobileNumber", "")
#     logger.info(f"Web UI connected via /ws - mobileNumber: {mobile_number}")
#     try:
#         await run_bot_rtvi(websocket, mobile_number=mobile_number)
#     except Exception as e:
#         logger.error(f"Exception in run_bot_rtvi: {e}", exc_info=True)


# @app.websocket("/genesys")
# async def genesys_endpoint(websocket: WebSocket):
#     await websocket.accept()
#     # Extract phone_number from query parameters if provided
#     phone_number = websocket.query_params.get("phone_number", "")
#     logger.info(f"Genesys connected via /genesys - phone_number: {phone_number}")
#     try:
#         await run_bot(websocket, phone_number=phone_number)
#     except Exception as e:
#         logger.error(f"Exception in run_bot: {e}", exc_info=True)


# # ✅ GENESYS also connects here (old URL kept for compatibility)
# @app.websocket("/intelliconverse/tel:{phone_number}")
# async def genesys_audiohook_endpoint(websocket: WebSocket, phone_number: str):
    
#     api_key = websocket.headers.get("X-Api-Key")
#     print(f"Received WebSocket connection with headers: {websocket.headers}")
#     logger.info(f"Genesys WebSocket connection attempt for phone number: {phone_number} with API Key: {api_key}")
#     require_api_key = os.getenv("REQUIRE_API_KEY", "false").lower() == "true"
#     if require_api_key and api_key != os.getenv("GENESYS_API_KEY"):
#         logger.error("Unauthorized connection attempt: Invalid API Key")
#         await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
#         return

#     session_id = websocket.headers.get("Audiohook-Session-Id", "unknown-session")
#     logger.info(f"[{session_id}] WebSocket connection attempt.")
#     await websocket.accept()
#     logger.info(f"Genesys connected via /intelliconverse/tel - phone_number: {phone_number} and session_id: {session_id} ")
#     try:
#         await run_bot(websocket, phone_number=phone_number)
#     except Exception as e:
#         logger.error(f"Exception in run_bot: {e}", exc_info=True)


# async def main():
#     config = uvicorn.Config(
#         app,
#         host=HOST,
#         port=PORT,
#         log_level="info",
#     )
#     server = uvicorn.Server(config)
#     await server.serve()


# if __name__ == "__main__":
#     asyncio.run(main())

# # ngrok http --domain=pseudoorganic-skylar-hedgehoggy.ngrok-free.dev 7860



##########


###### In this adding functionality for the Twilio Call 


###### IN THIS CODE ADDED SUPPORT WITH TWILIO IN

# import asyncio
# import json
# import logging
# import os
# from contextlib import asynccontextmanager
# from typing import Any, Dict

# import uvicorn
# from dotenv import load_dotenv
# from fastapi import FastAPI, Request, WebSocket, status
# from fastapi.middleware.cors import CORSMiddleware
# from fastapi.responses import PlainTextResponse

# from bot_fast_api import run_bot, run_bot_rtvi, run_bot_twilio

# load_dotenv(override=True)
# logger = logging.getLogger(__name__)

# HOST = os.getenv("SERVER_HOST", "0.0.0.0")
# PORT = int(os.getenv("SERVER_PORT", "7860"))


# @asynccontextmanager
# async def lifespan(app: FastAPI):
#     logger.info(f"Starting Genesys-Pipecat bridge on {HOST}:{PORT}...")
#     yield
#     logger.info("Shutting down server...")


# app = FastAPI(
#     title="Genesys-Pipecat Bridge",
#     version="1.0.0",
#     lifespan=lifespan,
# )

# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=["*"],
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
# )


# @app.get("/health")
# async def health_check() -> Dict[str, Any]:
#     return {"status": "healthy", "host": HOST, "port": PORT}


# @app.post("/connect")
# async def bot_connect(request: Request) -> Dict[Any, Any]:
#     """Returns WebSocket URL for the web UI (RTVI client)"""
#     # Use forwarded host (ngrok) if available, otherwise fallback to local
#     host = request.headers.get("x-forwarded-host") or request.headers.get("host", f"{HOST}:{PORT}")
#     proto = "wss" if request.headers.get("x-forwarded-proto") == "https" else "ws"
    
#     # Extract mobileNumber from request body if provided
#     try:
#         body = await request.json()
#         mobile_number = body.get("mobileNumber", "")
#     except Exception:
#         print("No JSON body in /connect request, defaulting mobileNumber to empty string")
#         mobile_number = ""
    
#     # Build WebSocket URL with mobileNumber as query parameter if provided
#     ws_url = f"{proto}://{host}/ws"
#     if mobile_number:
#         ws_url += f"?mobileNumber={mobile_number}"
    
#     logger.info(f"Connect request - mobileNumber: {mobile_number}")
#     return {"ws_url": ws_url}


# # ✅ WEB UI connects here — RTVI + ProtobufSerializer (same as old working setup)
# @app.websocket("/ws")
# async def websocket_endpoint(websocket: WebSocket):
#     await websocket.accept()
#     # Extract mobileNumber from query parameters if provided
#     mobile_number = websocket.query_params.get("mobileNumber", "")
#     logger.info(f"Web UI connected via /ws - mobileNumber: {mobile_number}")
#     try:
#         await run_bot_rtvi(websocket, mobile_number=mobile_number)
#     except Exception as e:
#         logger.error(f"Exception in run_bot_rtvi: {e}", exc_info=True)


# @app.websocket("/genesys")
# async def genesys_endpoint(websocket: WebSocket):
#     await websocket.accept()
#     # Extract phone_number from query parameters if provided
#     phone_number = websocket.query_params.get("phone_number", "")
#     logger.info(f"Genesys connected via /genesys - phone_number: {phone_number}")
#     try:
#         await run_bot(websocket, phone_number=phone_number)
#     except Exception as e:
#         logger.error(f"Exception in run_bot: {e}", exc_info=True)


# # ✅ GENESYS also connects here (old URL kept for compatibility)
# @app.websocket("/intelliconverse/tel:{phone_number}")
# async def genesys_audiohook_endpoint(websocket: WebSocket, phone_number: str):
    
#     api_key = websocket.headers.get("X-Api-Key")
#     print(f"Received WebSocket connection with headers: {websocket.headers}")
#     logger.info(f"Genesys WebSocket connection attempt for phone number: {phone_number} with API Key: {api_key}")
#     require_api_key = os.getenv("REQUIRE_API_KEY", "false").lower() == "true"
#     if require_api_key and api_key != os.getenv("GENESYS_API_KEY"):
#         logger.error("Unauthorized connection attempt: Invalid API Key")
#         await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
#         return

#     session_id = websocket.headers.get("Audiohook-Session-Id", "unknown-session")
#     logger.info(f"[{session_id}] WebSocket connection attempt.")
#     await websocket.accept()
#     logger.info(f"Genesys connected via /intelliconverse/tel - phone_number: {phone_number} and session_id: {session_id} ")
#     try:
#         await run_bot(websocket, phone_number=phone_number)
#     except Exception as e:
#         logger.error(f"Exception in run_bot: {e}", exc_info=True)


# # ─────────────────────────────────────────────────────────────
# # ✅ TWILIO — Incoming call webhook + Media Stream WebSocket
# # ─────────────────────────────────────────────────────────────

# @app.post("/twilio/incoming", response_class=PlainTextResponse)
# async def twilio_incoming_call(request: Request):
#     """Twilio hits this when a call comes in. Returns TwiML to start a Media Stream."""
#     form_data = await request.form()
#     caller = form_data.get("From", "unknown")
#     call_sid = form_data.get("CallSid", "")

#     logger.info(f"[Twilio] Incoming call from {caller}, CallSid={call_sid}")

#     # Build the WebSocket URL for the <Stream>
#     host = request.headers.get("x-forwarded-host") or request.headers.get("host", f"{HOST}:{PORT}")
#     scheme = "wss" if request.headers.get("x-forwarded-proto") == "https" else "ws"
#     ws_url = f"{scheme}://{host}/twilio/ws"

#     twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
# <Response>
#     <Connect>
#         <Stream url="{ws_url}">
#             <Parameter name="caller" value="{caller}" />
#             <Parameter name="callSid" value="{call_sid}" />
#         </Stream>
#     </Connect>
# </Response>"""

#     return PlainTextResponse(content=twiml, media_type="application/xml")


# @app.websocket("/twilio/ws")
# async def twilio_media_stream(websocket: WebSocket):
#     """Twilio connects here with the audio stream after TwiML <Stream> is processed."""
#     await websocket.accept()

#     stream_sid = ""
#     phone_number = ""

#     call_sid = ""

#     # Wait for Twilio's 'start' event which carries streamSid + custom params
#     try:
#         while True:
#             raw = await websocket.receive_text()
#             data = json.loads(raw)
#             event = data.get("event", "")

#             if event == "connected":
#                 logger.info("[Twilio WS] Connected event received")
#                 continue

#             if event == "start":
#                 start_info = data.get("start", {})
#                 stream_sid = start_info.get("streamSid", "")
#                 call_sid = start_info.get("callSid", "")
#                 custom_params = start_info.get("customParameters", {})
#                 phone_number = custom_params.get("caller", "")
#                 logger.info(
#                     f"[Twilio WS] Stream started | "
#                     f"streamSid={stream_sid} callSid={call_sid} caller={phone_number}"
#                 )
#                 break
#     except Exception as e:
#         logger.error(f"[Twilio WS] Error during handshake: {e}", exc_info=True)
#         return

#     try:
#         await run_bot_twilio(websocket, stream_sid=stream_sid, call_sid=call_sid, phone_number=phone_number)
#     except Exception as e:
#         logger.error(f"Exception in run_bot_twilio: {e}", exc_info=True)


# async def main():
#     config = uvicorn.Config(
#         app,
#         host=HOST,
#         port=PORT,
#         log_level="info",
#     )
#     server = uvicorn.Server(config)
#     await server.serve()


# if __name__ == "__main__":
#     asyncio.run(main())

# # ngrok http --domain=pseudoorganic-skylar-hedgehoggy.ngrok-free.dev 7860

 

##########

##### CHANGES FOR K8S HEALTH AND METRICS MONITORING ########


# import asyncio
# import json
# import logging
# import os
# from contextlib import asynccontextmanager
# from typing import Any, Dict

# import uvicorn
# from dotenv import load_dotenv
# from fastapi import FastAPI, Request, WebSocket, status, Response
# from fastapi.middleware.cors import CORSMiddleware
# from fastapi.responses import PlainTextResponse
# from prometheus_client import Gauge, Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

# from bot_fast_api import run_bot, run_bot_rtvi, run_bot_twilio

# load_dotenv(override=True)
# logger = logging.getLogger(__name__)

# HOST = os.getenv("SERVER_HOST", "0.0.0.0")
# PORT = int(os.getenv("SERVER_PORT", "7860"))
# POD_NAME = os.getenv("POD_NAME", "unknown")
# MAX_CONCURRENT_BOTS = int(os.getenv("MAX_CONCURRENT_BOTS", "10"))


# # ─── Metrics ───
# active_bots = Gauge(
#     "voice_active_bot_sessions",
#     "Number of active bot sessions",
#     ["pod"]
# )

# active_bots.labels(pod=os.getenv("POD_NAME", "unknown")).set(0)

# total_sessions = Counter(
#     "voice_total_bot_sessions",
#     "Total bot sessions handled",
#     ["pod"]
# )
# session_duration = Histogram(
#     "voice_bot_session_duration_seconds",
#     "Duration of bot sessions",
#     ["pod"],
#     buckets=[30, 60, 120, 300, 600, 1200, 1800, 3600]
# )
# rejected_sessions = Counter(
#     "voice_rejected_sessions",
#     "Sessions rejected due to capacity",
#     ["pod"]
# )

# class SessionTracker:
#     def __init__(self):
#         self.active_sessions: dict[str, dict] = {}
#         self._lock = asyncio.Lock()

#     @property
#     def count(self):
#         return len(self.active_sessions)

#     @property
#     def at_capacity(self):
#         return self.count >= MAX_CONCURRENT_BOTS

#     async def add(self, session_id: str, session_type: str, identifier: str):
#         async with self._lock:
#             self.active_sessions[session_id] = {
#                 "type": session_type,  # "genesys", "twilio", "webui"
#                 "identifier": identifier,  # phone_number, mobile_number, call_sid
#                 "started_at": asyncio.get_event_loop().time(),
#                 "pod": POD_NAME,
#             }
#             active_bots.labels(pod=POD_NAME).set(self.count)
#             total_sessions.labels(pod=POD_NAME).inc()

#     async def remove(self, session_id: str):
#         async with self._lock:
#             session = self.active_sessions.pop(session_id, None)
#             active_bots.labels(pod=POD_NAME).set(self.count)
#             if session:
#                 duration = asyncio.get_event_loop().time() - session["started_at"]
#                 session_duration.labels(pod=POD_NAME).observe(duration)

# tracker = SessionTracker()


# @asynccontextmanager
# async def lifespan(app: FastAPI):
#     logger.info(f"Starting Genesys-Pipecat bridge on {HOST}:{PORT}...")
#     logger.info(f"Pod {POD_NAME} starting. Max concurrent bots: {MAX_CONCURRENT_BOTS}")
#     yield
#     # Graceful shutdown — wait for active sessions to finish
#     logger.info("Shutting down server...")
#     if tracker.count > 0:
#         logger.info(f"Shutting down with {tracker.count} active sessions. "
#                     "Waiting for completion...")
#         # Give sessions time to wrap up
#         for _ in range(30):  # wait up to 30 seconds
#             if tracker.count == 0:
#                 break
#             await asyncio.sleep(1)
#         logger.info(f"Shutdown complete. Remaining sessions: {tracker.count}")


# app = FastAPI(
#     title="Genesys-Pipecat Bridge",
#     version="1.0.0",
#     lifespan=lifespan,
# )

# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=["*"],
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
# )


# @app.get("/health")
# async def health_check() -> Dict[str, Any]:
#     return {
#         "status": "healthy", 
#         "host": HOST, 
#         "port": PORT,
#         "pod": POD_NAME,
#         "active_sessions": tracker.count,
#         "max_sessions": MAX_CONCURRENT_BOTS,
#         "at_capacity": tracker.at_capacity,
#     }

# @app.get("/metrics")
# async def metrics():
#     return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

# @app.get("/ready")
# async def readiness():
#     """Returns 503 when at capacity so k8s stops sending new connections."""
#     if tracker.at_capacity:
#         return Response(status_code=503, content="at capacity")
#     return {"status": "ready", "available_slots": MAX_CONCURRENT_BOTS - tracker.count}


# @app.post("/connect")
# async def bot_connect(request: Request) -> Dict[Any, Any]:
#     """Returns WebSocket URL for the web UI (RTVI client)"""
#     # Use forwarded host (ngrok) if available, otherwise fallback to local
#     host = request.headers.get("x-forwarded-host") or request.headers.get("host", f"{HOST}:{PORT}")
#     proto = "wss" if request.headers.get("x-forwarded-proto") == "https" else "ws"
    
#     # Extract mobileNumber from request body if provided
#     try:
#         body = await request.json()
#         mobile_number = body.get("mobileNumber", "")
#         organization_id = body.get("organizationId", "")
#         email = body.get("email", "")
#     except Exception:
#         print("No JSON body in /connect request, defaulting mobileNumber to empty string")
#         mobile_number = ""
#         organization_id = ""
#         email = ""
#     # Build WebSocket URL with mobileNumber and organizationId as query parameters if provided
#     ws_url = f"{proto}://{host}/ws"
#     if mobile_number:
#         ws_url += f"?mobileNumber={mobile_number}"
#     if organization_id:
#         ws_url += f"&organizationId={organization_id}"
#     if email:
#         ws_url += f"&email={email}"    
    
#     logger.info(f"Connect request - mobileNumber: {mobile_number}, organizationId: {organization_id}")
#     return {"ws_url": ws_url}


# # ✅ WEB UI connects here — RTVI + ProtobufSerializer (same as old working setup)
# @app.websocket("/ws")
# async def websocket_endpoint(websocket: WebSocket):
#     # Check capacity before accepting
#     if tracker.at_capacity:
#         logger.warning(f"Pod {POD_NAME} at capacity ({tracker.count}/{MAX_CONCURRENT_BOTS}). "
#                        "Rejecting Web UI connection.")
#         rejected_sessions.labels(pod=POD_NAME).inc()
#         await websocket.close(code=1013)
#         return

#     await websocket.accept()
#     # Extract mobileNumber from query parameters if provided
#     mobile_number = websocket.query_params.get("mobileNumber", "")
#     organization_id = websocket.query_params.get("organizationId", os.getenv("ORGANIZATION_ID", "unknown"))
#     email = websocket.query_params.get("email", os.getenv("REDIS_EMAIL_KEY", "unknown"))
#     session_id = f"{POD_NAME}:webui:{mobile_number or 'unknown'}"
    
#     logger.info(f"Web UI connected via /ws - mobileNumber: {mobile_number}, organizationId: {organization_id}, email: {email}, session_id: {session_id}")
    
#     await tracker.add(session_id, "webui", mobile_number or "unknown")
#     try:
#         await run_bot_rtvi(websocket, mobile_number=mobile_number, organization_id=organization_id, session_id=session_id, email=email)
#     except Exception as e:
#         logger.error(f"Exception in run_bot_rtvi: {e}", exc_info=True)
#     finally:
#         await tracker.remove(session_id)
#         logger.info(f"Web UI session ended: {session_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")


# # ✅ GENESYS also connects here (old URL kept for compatibility)
# @app.websocket("/intelliconverse/tel:{phone_number}")
# async def genesys_audiohook_endpoint(websocket: WebSocket, phone_number: str):
#     # Check capacity before accepting
#     if tracker.at_capacity:
#         logger.warning(f"Pod {POD_NAME} at capacity ({tracker.count}/{MAX_CONCURRENT_BOTS}). "
#                        "Rejecting Genesys audiohook connection.")
#         rejected_sessions.labels(pod=POD_NAME).inc()
#         await websocket.close(code=1013)
#         return

#     api_key = websocket.headers.get("X-Api-Key")
#     # organization_id = websocket.headers.get("Audiohook-Organization-Id", os.getenv("ORGANIZATION_ID", "unknown"))
#     organization_id =os.getenv("ORGANIZATION_ID", "unknown")
#     email = websocket.headers.get("Audiohook-Email", os.getenv("REDIS_EMAIL_KEY", "unknown"))

#     session_id = websocket.headers.get("Audiohook-Session-Id", "unknown-session")
#     print(f"Received WebSocket connection with headers: {websocket.headers}")
#     logger.info(f"Genesys WebSocket connection attempt for phone number: {phone_number} with API Key: {api_key}")
#     require_api_key = os.getenv("REQUIRE_API_KEY", "false").lower() == "true"
#     if require_api_key and api_key != os.getenv("GENESYS_API_KEY"):
#         logger.error("Unauthorized connection attempt: Invalid API Key")
#         await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
#         return

#     logger.info(f"[{session_id}] WebSocket connection attempt.")
#     await websocket.accept()
#     logger.info(f"Genesys connected via /intelliconverse/tel - phone_number: {phone_number} and session_id: {session_id}")
    
#     # Use a composite session ID for tracking
#     track_id = f"{POD_NAME}:genesys_audiohook:{session_id}"
#     await tracker.add(track_id, "genesys_audiohook", phone_number)
    
#     try:
#         await run_bot(websocket, phone_number=phone_number, session_id=session_id, organization_id=organization_id,email=email)
#     except Exception as e:
#         logger.error(f"Exception in run_bot: {e}", exc_info=True)
#     finally:
#         await tracker.remove(track_id)
#         logger.info(f"Genesys audiohook session ended: {track_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")


# # ─────────────────────────────────────────────────────────────
# # ✅ TWILIO — Incoming call webhook + Media Stream WebSocket
# # ─────────────────────────────────────────────────────────────

# @app.post("/twilio/incoming", response_class=PlainTextResponse)
# async def twilio_incoming_call(request: Request):
#     """Twilio hits this when a call comes in. Returns TwiML to start a Media Stream."""
#     form_data = await request.form()
#     caller = form_data.get("From", "unknown")
#     call_sid = form_data.get("CallSid", "")

#     logger.info(f"[Twilio] Incoming call from {caller}, CallSid={call_sid}")

#     # Build the WebSocket URL for the <Stream>
#     host = request.headers.get("x-forwarded-host") or request.headers.get("host", f"{HOST}:{PORT}")
#     scheme = "wss" if request.headers.get("x-forwarded-proto") == "https" else "ws"
#     ws_url = f"{scheme}://{host}/twilio/ws"

#     twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
# <Response>
#     <Connect>
#         <Stream url="{ws_url}">
#             <Parameter name="caller" value="{caller}" />
#             <Parameter name="callSid" value="{call_sid}" />
#         </Stream>
#     </Connect>
# </Response>"""

#     return PlainTextResponse(content=twiml, media_type="application/xml")


# @app.websocket("/twilio/ws")
# async def twilio_media_stream(websocket: WebSocket):
#     # Check capacity before accepting
#     if tracker.at_capacity:
#         logger.warning(f"Pod {POD_NAME} at capacity ({tracker.count}/{MAX_CONCURRENT_BOTS}). "
#                        "Rejecting Twilio connection.")
#         rejected_sessions.labels(pod=POD_NAME).inc()
#         await websocket.close(code=1013)
#         return

#     await websocket.accept()
#     email = os.getenv("REDIS_EMAIL_KEY", "unknown")

#     stream_sid = ""
#     phone_number = ""
#     call_sid = ""
#     session_id = ""

#     # Wait for Twilio's 'start' event which carries streamSid + custom params
#     try:
#         while True:
#             raw = await websocket.receive_text()
#             data = json.loads(raw)
#             event = data.get("event", "")

#             if event == "connected":
#                 logger.info("[Twilio WS] Connected event received")
#                 continue

#             if event == "start":
#                 start_info = data.get("start", {})
#                 stream_sid = start_info.get("streamSid", "")
#                 call_sid = start_info.get("callSid", "")
#                 custom_params = start_info.get("customParameters", {})
#                 phone_number = custom_params.get("caller", "")
#                 session_id = f"{POD_NAME}:twilio:{stream_sid}"
#                 logger.info(
#                     f"[Twilio WS] Stream started | "
#                     f"streamSid={stream_sid} callSid={call_sid} caller={phone_number}"
#                 )
#                 break
#     except Exception as e:
#         logger.error(f"[Twilio WS] Error during handshake: {e}", exc_info=True)
#         return

#     await tracker.add(session_id, "twilio", f"{phone_number}:{call_sid}")
#     try:
#         await run_bot_twilio(websocket, stream_sid=stream_sid, call_sid=call_sid, phone_number=phone_number, email=email)
#     except Exception as e:
#         logger.error(f"Exception in run_bot_twilio: {e}", exc_info=True)
#     finally:
#         await tracker.remove(session_id)
#         logger.info(f"Twilio session ended: {session_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")


# async def main():
#     config = uvicorn.Config(
#         app,
#         host=HOST,
#         port=PORT,
#         log_level="info",
#     )
#     server = uvicorn.Server(config)
#     await server.serve()
 

# if __name__ == "__main__":
#     asyncio.run(main())

# # ngrok http --domain=pseudoorganic-skylar-hedgehoggy.ngrok-free.dev 7860

# #### curl http://localhost:7860/metrics
# #### curl http://localhost:7860/health
# #### curl http://localhost:7860/ready


#######################


#######################

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Dict

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request, WebSocket, status, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from prometheus_client import Gauge, Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

from bot_fast_api import run_bot, run_bot_rtvi, run_bot_twilio

# ──────────────────────────────────────────────────────────────
# [CHANGE] Import WebSocket broadcaster
# ──────────────────────────────────────────────────────────────
from transcription_broadcaster import broadcaster

# ──────────────────────────────────────────────────────────────
# [CHANGE] Import Kafka producer
# ──────────────────────────────────────────────────────────────
from transcription_kafka_producer import kafka_producer

load_dotenv(override=True)
logger = logging.getLogger(__name__)

HOST = os.getenv("SERVER_HOST", "0.0.0.0")
PORT = int(os.getenv("SERVER_PORT", "7860"))
POD_NAME = os.getenv("POD_NAME", "unknown")
MAX_CONCURRENT_BOTS = int(os.getenv("MAX_CONCURRENT_BOTS", "10"))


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
    logger.info(f"Starting Genesys-Pipecat bridge on {HOST}:{PORT}...")
    logger.info(f"Pod {POD_NAME} starting. Max concurrent bots: {MAX_CONCURRENT_BOTS}")
    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Start Kafka producer at server startup
    # ──────────────────────────────────────────────────────────────
    await kafka_producer.start()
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
    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Stop Kafka producer at server shutdown
    # ──────────────────────────────────────────────────────────────
    await kafka_producer.stop()


app = FastAPI(
    title="Genesys-Pipecat Bridge",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check() -> Dict[str, Any]:
    return {
        "status": "healthy", 
        "host": HOST, 
        "port": PORT,
        "pod": POD_NAME,
        "active_sessions": tracker.count,
        "max_sessions": MAX_CONCURRENT_BOTS,
        "at_capacity": tracker.at_capacity,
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
# [CHANGE] NEW ENDPOINT — Real-time transcription observer feed
#          (WebSocket). Frontend can also consume from Kafka instead.
# ──────────────────────────────────────────────────────────────
@app.websocket("/transcription/{session_id}")
async def transcription_feed(websocket: WebSocket, session_id: str):
    """Observer connects here to receive real-time transcription for a specific session."""
    if session_id not in tracker.active_sessions:
        await websocket.accept()
        await websocket.send_json({
            "event": "error",
            "message": f"Session '{session_id}' not found. Use GET /sessions to list active sessions."
        })
        await websocket.close(code=1008)
        return

    await broadcaster.handle_observer(session_id, websocket)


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
    if mobile_number:
        ws_url += f"?mobileNumber={mobile_number}"
    if organization_id:
        ws_url += f"&organizationId={organization_id}"
    if email:
        ws_url += f"&email={email}"    
    
    logger.info(f"Connect request - mobileNumber: {mobile_number}, organizationId: {organization_id}")
    return {"ws_url": ws_url}


# ✅ WEB UI connects here — RTVI + ProtobufSerializer (same as old working setup)
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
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
        await run_bot(websocket, phone_number=phone_number, session_id=session_id, organization_id=organization_id, email=email, track_id=track_id)
    except Exception as e:
        logger.error(f"Exception in run_bot: {e}", exc_info=True)
    finally:
        await tracker.remove(track_id)
        logger.info(f"Genesys audiohook session ended: {track_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")


# ─────────────────────────────────────────────────────────────
# ✅ TWILIO — Incoming call webhook + Media Stream WebSocket
# ─────────────────────────────────────────────────────────────

@app.post("/twilio/incoming", response_class=PlainTextResponse)
async def twilio_incoming_call(request: Request):
    """Twilio hits this when a call comes in. Returns TwiML to start a Media Stream."""
    form_data = await request.form()
    caller = form_data.get("From", "unknown")
    call_sid = form_data.get("CallSid", "")

    logger.info(f"[Twilio] Incoming call from {caller}, CallSid={call_sid}")

    # Build the WebSocket URL for the <Stream>
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", f"{HOST}:{PORT}")
    scheme = "wss" if request.headers.get("x-forwarded-proto") == "https" else "ws"
    ws_url = f"{scheme}://{host}/twilio/ws"

    twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Connect>
        <Stream url="{ws_url}">
            <Parameter name="caller" value="{caller}" />
            <Parameter name="callSid" value="{call_sid}" />
        </Stream>
    </Connect>
</Response>"""

    return PlainTextResponse(content=twiml, media_type="application/xml")


@app.websocket("/twilio/ws")
async def twilio_media_stream(websocket: WebSocket):
    # Check capacity before accepting
    if tracker.at_capacity:
        logger.warning(f"Pod {POD_NAME} at capacity ({tracker.count}/{MAX_CONCURRENT_BOTS}). "
                       "Rejecting Twilio connection.")
        rejected_sessions.labels(pod=POD_NAME).inc()
        await websocket.close(code=1013)
        return

    await websocket.accept()
    email = os.getenv("REDIS_EMAIL_KEY", "unknown")

    stream_sid = ""
    phone_number = ""
    call_sid = ""
    session_id = ""

    # Wait for Twilio's 'start' event which carries streamSid + custom params
    try:
        while True:
            raw = await websocket.receive_text()
            data = json.loads(raw)
            event = data.get("event", "")

            if event == "connected":
                logger.info("[Twilio WS] Connected event received")
                continue

            if event == "start":
                start_info = data.get("start", {})
                stream_sid = start_info.get("streamSid", "")
                call_sid = start_info.get("callSid", "")
                custom_params = start_info.get("customParameters", {})
                phone_number = custom_params.get("caller", "")
                session_id = f"twilio-{stream_sid}"
                logger.info(
                    f"[Twilio WS] Stream started | "
                    f"streamSid={stream_sid} callSid={call_sid} caller={phone_number}"
                )
                break
    except Exception as e:
        logger.error(f"[Twilio WS] Error during handshake: {e}", exc_info=True)
        return

    await tracker.add(session_id, "twilio", f"{phone_number}:{call_sid}")
    # ──────────────────────────────────────────────────────────────
    # [CHANGE] Publish session_started to Kafka
    # ──────────────────────────────────────────────────────────────
    await kafka_producer.publish_session_event(session_id, "session_started", {
        "type": "twilio",
        "identifier": f"{phone_number}:{call_sid}",
    })
    try:
        # [CHANGE] Pass session_id as track_id for broadcaster/Kafka
        await run_bot_twilio(websocket, stream_sid=stream_sid, call_sid=call_sid, phone_number=phone_number, email=email, track_id=session_id)
    except Exception as e:
        logger.error(f"Exception in run_bot_twilio: {e}", exc_info=True)
    finally:
        await tracker.remove(session_id)
        logger.info(f"Twilio session ended: {session_id}. Active: {tracker.count}/{MAX_CONCURRENT_BOTS}")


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
