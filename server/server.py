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


import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Dict

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request, WebSocket, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from bot_fast_api import run_bot, run_bot_rtvi, run_bot_twilio

load_dotenv(override=True)
logger = logging.getLogger(__name__)

HOST = os.getenv("SERVER_HOST", "0.0.0.0")
PORT = int(os.getenv("SERVER_PORT", "7860"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"Starting Genesys-Pipecat bridge on {HOST}:{PORT}...")
    yield
    logger.info("Shutting down server...")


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
    return {"status": "healthy", "host": HOST, "port": PORT}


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
    except Exception:
        print("No JSON body in /connect request, defaulting mobileNumber to empty string")
        mobile_number = ""
    
    # Build WebSocket URL with mobileNumber as query parameter if provided
    ws_url = f"{proto}://{host}/ws"
    if mobile_number:
        ws_url += f"?mobileNumber={mobile_number}"
    
    logger.info(f"Connect request - mobileNumber: {mobile_number}")
    return {"ws_url": ws_url}


# ✅ WEB UI connects here — RTVI + ProtobufSerializer (same as old working setup)
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    # Extract mobileNumber from query parameters if provided
    mobile_number = websocket.query_params.get("mobileNumber", "")
    logger.info(f"Web UI connected via /ws - mobileNumber: {mobile_number}")
    try:
        await run_bot_rtvi(websocket, mobile_number=mobile_number)
    except Exception as e:
        logger.error(f"Exception in run_bot_rtvi: {e}", exc_info=True)


@app.websocket("/genesys")
async def genesys_endpoint(websocket: WebSocket):
    await websocket.accept()
    # Extract phone_number from query parameters if provided
    phone_number = websocket.query_params.get("phone_number", "")
    logger.info(f"Genesys connected via /genesys - phone_number: {phone_number}")
    try:
        await run_bot(websocket, phone_number=phone_number)
    except Exception as e:
        logger.error(f"Exception in run_bot: {e}", exc_info=True)


# ✅ GENESYS also connects here (old URL kept for compatibility)
@app.websocket("/intelliconverse/tel:{phone_number}")
async def genesys_audiohook_endpoint(websocket: WebSocket, phone_number: str):
    
    api_key = websocket.headers.get("X-Api-Key")
    print(f"Received WebSocket connection with headers: {websocket.headers}")
    logger.info(f"Genesys WebSocket connection attempt for phone number: {phone_number} with API Key: {api_key}")
    require_api_key = os.getenv("REQUIRE_API_KEY", "false").lower() == "true"
    if require_api_key and api_key != os.getenv("GENESYS_API_KEY"):
        logger.error("Unauthorized connection attempt: Invalid API Key")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    session_id = websocket.headers.get("Audiohook-Session-Id", "unknown-session")
    logger.info(f"[{session_id}] WebSocket connection attempt.")
    await websocket.accept()
    logger.info(f"Genesys connected via /intelliconverse/tel - phone_number: {phone_number} and session_id: {session_id} ")
    try:
        await run_bot(websocket, phone_number=phone_number)
    except Exception as e:
        logger.error(f"Exception in run_bot: {e}", exc_info=True)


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
    """Twilio connects here with the audio stream after TwiML <Stream> is processed."""
    await websocket.accept()

    stream_sid = ""
    phone_number = ""

    call_sid = ""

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
                logger.info(
                    f"[Twilio WS] Stream started | "
                    f"streamSid={stream_sid} callSid={call_sid} caller={phone_number}"
                )
                break
    except Exception as e:
        logger.error(f"[Twilio WS] Error during handshake: {e}", exc_info=True)
        return

    try:
        await run_bot_twilio(websocket, stream_sid=stream_sid, call_sid=call_sid, phone_number=phone_number)
    except Exception as e:
        logger.error(f"Exception in run_bot_twilio: {e}", exc_info=True)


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

 