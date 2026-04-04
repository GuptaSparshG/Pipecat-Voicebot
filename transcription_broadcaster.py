"""
Real-time transcription broadcaster + pipeline observer.

Two broadcast channels (both work independently):
  - WebSocket: observers connect to /transcription/{session_id}
  - Kafka: messages published to MSK topic for frontend/analytics

Includes:
  - TranscriptionBroadcaster: pub/sub manager for observer WebSockets
  - TranscriptionBroadcastObserver: Pipecat pipeline observer that
    catches BOTH final and interim STT frames and broadcasts them
    immediately as they arrive.

Usage:
    from transcription_broadcaster import broadcaster, TranscriptionBroadcastObserver

    obs = TranscriptionBroadcastObserver(broadcast_id)

    task = PipelineTask(
        pipeline,
        params=PipelineParams(observers=[obs]),
    )
"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Dict, Set

from fastapi import WebSocket, WebSocketDisconnect

from pipecat.frames.frames import TranscriptionFrame, InterimTranscriptionFrame
from pipecat.observers.base_observer import BaseObserver

logger = logging.getLogger(__name__)


class TranscriptionBroadcaster:
    """Manages observer WebSocket connections per session and broadcasts transcription events."""

    def __init__(self):
        # session_id -> set of observer WebSocket connections
        self._observers: Dict[str, Set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def add_observer(self, session_id: str, ws: WebSocket):
        async with self._lock:
            if session_id not in self._observers:
                self._observers[session_id] = set()
            self._observers[session_id].add(ws)
        logger.info(
            f"[Broadcaster] Observer added for session {session_id}. "
            f"Total observers: {len(self._observers.get(session_id, set()))}"
        )

    async def remove_observer(self, session_id: str, ws: WebSocket):
        async with self._lock:
            if session_id in self._observers:
                self._observers[session_id].discard(ws)
                if not self._observers[session_id]:
                    del self._observers[session_id]
        logger.info(f"[Broadcaster] Observer removed for session {session_id}")

    async def cleanup_session(self, session_id: str):
        """Remove all observers for a session (call this when session ends)."""
        async with self._lock:
            observers = self._observers.pop(session_id, set())
        # Close all observer connections gracefully
        for ws in observers:
            try:
                await ws.send_json({
                    "event": "session_ended",
                    "session_id": session_id,
                    "timestamp": datetime.utcnow().isoformat(),
                })
                await ws.close(code=1000, reason="Session ended")
            except Exception:
                pass
        if observers:
            logger.info(f"[Broadcaster] Cleaned up {len(observers)} observers for session {session_id}")

    async def broadcast(self, session_id: str, role: str, text: str, is_interim: bool = False):
        """
        Broadcast a transcription message to all WebSocket observers of a session.

        Args:
            session_id: The call session ID
            role: "user" or "assistant"
            text: The transcription text
            is_interim: True if this is an interim (partial) transcription
        """
        async with self._lock:
            observers = set(self._observers.get(session_id, set()))

        if not observers:
            return

        payload = json.dumps({
            "event": "transcription",
            "session_id": session_id,
            "role": role,
            "text": text,
            "is_interim": is_interim,
            "timestamp": datetime.utcnow().isoformat(),
        })

        dead: list[WebSocket] = []
        for ws in observers:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)

        # Remove dead connections
        if dead:
            async with self._lock:
                if session_id in self._observers:
                    for ws in dead:
                        self._observers[session_id].discard(ws)
                    if not self._observers[session_id]:
                        del self._observers[session_id]

    async def handle_observer(self, session_id: str, websocket: WebSocket):
        """
        Full lifecycle handler for an observer WebSocket connection.
        Call this directly from your FastAPI websocket endpoint.
        """
        await websocket.accept()

        await websocket.send_json({
            "event": "connected",
            "session_id": session_id,
            "message": f"Subscribed to transcription feed for session: {session_id}",
            "timestamp": datetime.utcnow().isoformat(),
        })

        await self.add_observer(session_id, websocket)

        try:
            while True:
                data = await websocket.receive_text()
                if data == "ping":
                    await websocket.send_text("pong")
        except WebSocketDisconnect:
            logger.info(f"[Broadcaster] Observer disconnected from session {session_id}")
        except Exception as e:
            logger.error(f"[Broadcaster] Observer error for session {session_id}: {e}")
        finally:
            await self.remove_observer(session_id, websocket)


# ── Singleton instance ──
broadcaster = TranscriptionBroadcaster()


# ──────────────────────────────────────────────────────────────
# Pipeline Observer — catches STT frames the moment they arrive.
# Broadcasts to BOTH WebSocket and Kafka simultaneously.
# Deduplicates by frame ID (on_push_frame fires per processor hop).
# ──────────────────────────────────────────────────────────────
class TranscriptionBroadcastObserver(BaseObserver):
    """
    Pipecat pipeline observer that broadcasts transcription frames
    to WebSocket observers AND publishes to Kafka in real-time.

    Monitors:
      - TranscriptionFrame        → final STT result (is_interim=False)
      - InterimTranscriptionFrame → partial STT result (is_interim=True)

    Deduplication: on_push_frame fires once per processor hop, so the
    same frame triggers multiple times. We track frame IDs to ensure
    each frame is broadcast exactly once.
    """

    def __init__(self, broadcast_id: str):
        super().__init__()
        self._broadcast_id = broadcast_id
        # Track seen frame IDs to avoid duplicate broadcasts.
        self._seen_frame_ids: set = set()
        self._max_seen = 500

    def _is_new_frame(self, frame) -> bool:
        """Returns True if this frame hasn't been seen before."""
        frame_id = getattr(frame, "id", None)
        if frame_id is None:
            return True
        if frame_id in self._seen_frame_ids:
            return False
        self._seen_frame_ids.add(frame_id)
        # Prevent unbounded growth
        if len(self._seen_frame_ids) > self._max_seen:
            to_remove = list(self._seen_frame_ids)[:self._max_seen // 2]
            for fid in to_remove:
                self._seen_frame_ids.discard(fid)
        return True

    async def on_push_frame(self, src, dst, frame, direction, timestamp):
        """Called every time a frame moves between processors in the pipeline."""
        # ── Lazy import to avoid circular dependency ──
        from transcription_kafka_producer import kafka_producer

        if isinstance(frame, InterimTranscriptionFrame):
            if frame.text and frame.text.strip() and self._is_new_frame(frame):
                # [WebSocket] Broadcast to connected observers
                await broadcaster.broadcast(
                    self._broadcast_id,
                    "user",
                    frame.text,
                    is_interim=True,
                )
                logger.info(f"[Broadcaster][Observer] Broadcast interim frame for session {self._broadcast_id}: {frame.text}")
                # [Kafka] Publish to MSK topic
                await kafka_producer.publish(
                    self._broadcast_id,
                    "user",
                    frame.text,
                    is_interim=True,
                )

        elif isinstance(frame, TranscriptionFrame):
            if frame.text and frame.text.strip() and self._is_new_frame(frame):
                # [WebSocket] Broadcast to connected observers
                await broadcaster.broadcast(
                    self._broadcast_id,
                    "user",
                    frame.text,
                    is_interim=False,
                )
                logger.info(f"[Broadcaster][Observer] Broadcast final frame for session {self._broadcast_id}: {frame.text}")
                # [Kafka] Publish to MSK topic
                await kafka_producer.publish(
                    self._broadcast_id,
                    "user",
                    frame.text,
                    is_interim=False,
                )