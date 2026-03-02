
# #
# # Copyright (c) 2025, Daily
# #
# # SPDX-License-Identifier: BSD 2-Clause License
# #
# import asyncio
# import logging
# import os
# from contextlib import asynccontextmanager
# from typing import Any, Dict

# import uvicorn
# from dotenv import load_dotenv
# from fastapi import FastAPI, Request, WebSocket
# from fastapi.middleware.cors import CORSMiddleware
# from fastapi.responses import JSONResponse

# # from audioconnector.websocket.server import WebSocketServer
# # from audioconnector.config import get_config

# # Load environment variables
# load_dotenv(override=True)

# # Initialize logger
# logger = logging.getLogger(__name__)

# from bot_fast_api import run_bot
# # from bot_websocket_server import run_bot_websocket_server


# @asynccontextmanager
# async def lifespan(app: FastAPI):
#     """Handles FastAPI startup and shutdown."""
#     logger.info("Starting Genesys-Pipecat bridge server...")
#     config = get_config()
#     logger.info(f"Environment: {config.environment}")
#     logger.info(f"Server: {config.server.host}:{config.server.port}")
    
#     yield  # Run app
    
#     logger.info("Shutting down server...")


# # Initialize FastAPI app with lifespan manager
# app = FastAPI(
#     title="Genesys-Pipecat Bridge",
#     description="WebSocket bridge between Genesys AudioHook and Pipecat",
#     version="1.0.0",
#     lifespan=lifespan
# )

# # Configure CORS to allow requests from any origin
# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=["*"],
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
# )


# @app.get("/health")
# async def health_check() -> Dict[str, Any]:
#     """Health check endpoint"""
#     config = get_config()
#     return {
#         "status": "healthy",
#         "environment": config.environment,
#         "server": {
#             "host": config.server.host,
#             "port": config.server.port
#         }
#     }


# @app.post("/connect")
# async def bot_connect(request: Request) -> Dict[Any, Any]:
#     """Get WebSocket connection URL"""
#     config = get_config()
#     server_mode = os.getenv("WEBSOCKET_SERVER", "fast_api")
    
#     if server_mode == "websocket_server":
#         ws_url = "ws://localhost:8765"
#     else:
#         ws_url = f"ws://{config.server.host}:{config.server.port}/ws"
    
#     return {"ws_url": ws_url}


# @app.websocket("/ws")
# async def websocket_endpoint(websocket: WebSocket):
#     """
#     WebSocket endpoint for Pipecat client connections
    
#     Args:
#         websocket: Incoming WebSocket connection
#     """
#     await websocket.accept()
#     logger.info("WebSocket connection accepted")
#     try:
#         await run_bot(websocket)
#         # await run_bot(websocket, audio_in_sample_rate=16000, audio_out_sample_rate=16000)
#     except Exception as e:
#         logger.error(f"Exception in run_bot: {e}", exc_info=True)

# @app.websocket("/genesys")
# async def genesys_pipecat_websocket_endpoint(websocket: WebSocket):
#     """
#     WebSocket endpoint for Pipecat client connections
    
#     Args:
#         websocket: Incoming WebSocket connection
#     """
#     await websocket.accept()
#     logger.info("WebSocket connection accepted")
#     try:
#         await run_bot(websocket)
#         # await run_bot(websocket, audio_in_sample_rate=8000, audio_out_sample_rate=8000)
#     except Exception as e:
#         logger.error(f"Exception in run_bot: {e}", exc_info=True)        


# # @app.websocket("/intelliconverse/tel:{phone_number}")
# @app.websocket("/intelliconverse/Call.Ani")
# # async def genesys_websocket_endpoint(websocket: WebSocket, phone_number: str):
# async def genesys_websocket_endpoint(websocket: WebSocket):
#     """
#     WebSocket endpoint for Genesys AudioHook connections
    
#     Args:
#         websocket: Incoming WebSocket connection
#         phone_number: Phone number from URL path
#     """
#     # logger.info(f"Genesys WebSocket connection initiated for phone number: {phone_number}")
#     logger.info(f"Genesys WebSocket connection initiated for phone number")
#     ws_server = WebSocketServer()
#     await ws_server.handle_websocket(websocket)


# async def main():
#     """Main entry point"""
#     config = get_config()
#     server_mode = os.getenv("WEBSOCKET_SERVER", "fast_api")
#     tasks = []
    
#     try:
#         # Uncomment if using separate WebSocket server mode
#         # if server_mode == "websocket_server":
#         #     tasks.append(run_bot_websocket_server())

#         uvicorn_config = uvicorn.Config(
#             app,
#             host=config.server.host,
#             port=config.server.port,
#             log_level=config.logging.level.lower()
#         )
#         server = uvicorn.Server(uvicorn_config)
#         tasks.append(server.serve())

#         await asyncio.gather(*tasks)
#     except asyncio.CancelledError:
#         logger.info("Tasks cancelled (probably due to shutdown).")
#     except Exception as e:
#         logger.error(f"Server error: {e}", exc_info=True)


# if __name__ == "__main__":
#     asyncio.run(main())


# # #######ngrok http --domain=pseudoorganic-skylar-hedgehoggy.ngrok-free.dev 7860



# import asyncio
# import logging
# import os
# from contextlib import asynccontextmanager
# from typing import Any, Dict

# import uvicorn
# from dotenv import load_dotenv
# from fastapi import FastAPI, Request, WebSocket
# from fastapi.middleware.cors import CORSMiddleware

# from bot_fast_api import run_bot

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
#     description="WebSocket bridge between Genesys AudioHook and Pipecat",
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
#     return {"ws_url": f"ws://{HOST}:{PORT}/genesys"}


# # Genesys connects directly here — no audioconnector needed
# @app.websocket("/genesys")
# async def genesys_endpoint(websocket: WebSocket):
#     await websocket.accept()
#     logger.info("Genesys WebSocket connected")
#     try:
#         await run_bot(websocket)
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


###### Working

# import asyncio
# import logging
# import os
# from contextlib import asynccontextmanager
# from typing import Any, Dict

# import uvicorn
# from dotenv import load_dotenv
# from fastapi import FastAPI, Request, WebSocket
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
#     description="WebSocket bridge between Genesys AudioHook and Pipecat",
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
#     return {"ws_url": f"ws://{HOST}:{PORT}/genesys"}


# # Genesys connects directly here — no audioconnector needed
# @app.websocket("/genesys")
# async def genesys_endpoint(websocket: WebSocket):
#     await websocket.accept()
#     logger.info("Genesys WebSocket connected via /genesys")
#     try:
#         await run_bot(websocket)
#     except Exception as e:
#         logger.error(f"Exception in run_bot: {e}", exc_info=True)


# # Genesys AudioHook connects here (same bot, different URL)
# @app.websocket("/intelliconverse/Call.Ani")
# async def genesys_audiohook_endpoint(websocket: WebSocket):
#     await websocket.accept()
#     logger.info("Genesys AudioHook connected via /intelliconverse/Call.Ani")
#     try:
#         await run_bot(websocket)  # ← same run_bot, no audioconnector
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


######

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Dict

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request, WebSocket, status
from fastapi.middleware.cors import CORSMiddleware

from bot_fast_api import run_bot, run_bot_rtvi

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