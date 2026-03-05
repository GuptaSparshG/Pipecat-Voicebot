import websockets
import json
from datetime import datetime


class SupervisorClient:
    def __init__(self, session_id, username, url):
        self.session_id = session_id
        self.username = username
        self.url = f"{url}/ws/agent/{session_id}"
        self.ws = None

    async def connect(self):
        try:
            self.ws = await websockets.connect(self.url)
            print("✅ Connected to Supervisor:", self.url)

            await self.send({
                "type": "call_started",
                "session_id": self.session_id,
                "username": self.username,
                "started_at": datetime.utcnow().isoformat()
            })

        except Exception as e:
            print("❌ Failed to connect:", e)
            self.ws = None

    async def send(self, payload):
        if not self.ws:
            return

        try:
            await self.ws.send(json.dumps(payload))
        except Exception as e:
            print("⚠️ Send failed:", e)

    async def close(self):
        if self.ws:
            await self.ws.close()
            print("🔌 Supervisor socket closed")