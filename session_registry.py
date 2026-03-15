"""
Session registry for active calls.
Stores references needed to trigger external actions (e.g. human transfer)
on any active session from an HTTP endpoint.
"""

import asyncio
from dataclasses import dataclass, field
from typing import Optional

from loguru import logger


@dataclass
class SessionInfo:
    session_id: str
    session_type: str  # "genesys", "twilio", "webui"
    websocket: object = None
    serializer: object = None
    task: object = None
    extra: dict = field(default_factory=dict)


class SessionRegistry:
    """Thread-safe registry of active bot sessions."""

    def __init__(self):
        self._sessions: dict[str, SessionInfo] = {}
        self._lock = asyncio.Lock()

    async def register(self, session_id: str, session_type: str, **kwargs):
        async with self._lock:
            self._sessions[session_id] = SessionInfo(
                session_id=session_id,
                session_type=session_type,
                **kwargs,
            )
            logger.info(f"[SessionRegistry] Registered {session_type} session: {session_id}")

    async def unregister(self, session_id: str):
        async with self._lock:
            removed = self._sessions.pop(session_id, None)
            if removed:
                logger.info(f"[SessionRegistry] Unregistered session: {session_id}")

    def get(self, session_id: str) -> Optional[SessionInfo]:
        """Exact match first, then partial match."""
        if session_id in self._sessions:
            return self._sessions[session_id]
        for sid, info in self._sessions.items():
            if session_id in sid or sid in session_id:
                return info
        return None


######## Some changes for input text from whatsapp
    # def list_sessions(self) -> dict:
    #     return {
    #         sid: {
    #             "type": info.session_type,
    #             "extra": info.extra,
    #         }
    #         for sid, info in self._sessions.items()
    #     }

    def list_sessions(self) -> dict:
            return {
                sid: {
                    "type": info.session_type,
                }
                for sid, info in self._sessions.items()
            }

# Singleton
session_registry = SessionRegistry()