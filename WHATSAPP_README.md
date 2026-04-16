# WhatsApp Voice Call Integration

This bot now supports incoming WhatsApp voice calls via Meta's WhatsApp Business Calling API + WebRTC. When a user calls your WhatsApp Business number the bot picks up, speaks the IndiGo greeting, and handles the full conversation — same pipeline as the web and Genesys flows.

## How it works

```
User calls WhatsApp Business number
        ↓
Meta sends webhook POST → /whatsapp
        ↓
WhatsAppClient does WebRTC handshake with Meta
        ↓
SmallWebRTCTransport carries audio to/from bot
        ↓
Same Azure Voice Live pipeline (tools, prompts, metrics)
```

---

## Step 1 — Meta Developer Setup

1. Go to [developers.facebook.com/apps](https://developers.facebook.com/apps) and open your WhatsApp app.
2. Under **WhatsApp → API Setup**, copy your **Phone Number ID** and generate a **permanent access token** (temporary tokens expire in 2 hours).
3. Under **WhatsApp → Configuration → Voice calls**, toggle **Allow voice calls** ON for your business number.
4. Under **WhatsApp → Configuration → Webhooks**, you will set the webhook URL in Step 3 below.

---

## Step 2 — Environment Variables

Add these to your `.env` file:

```env
# WhatsApp Business API
WHATSAPP_TOKEN=your_permanent_access_token
WHATSAPP_PHONE_NUMBER_ID=your_phone_number_id
WHATSAPP_WEBHOOK_VERIFICATION_TOKEN=any_secret_string_you_choose
WHATSAPP_APP_SECRET=your_app_secret   # optional but recommended for signature validation
```

`WHATSAPP_WEBHOOK_VERIFICATION_TOKEN` — pick any string (e.g. `indigo-whatsapp-2024`). You paste the same string into the Meta webhook form in Step 3.

If `WHATSAPP_TOKEN` or `WHATSAPP_PHONE_NUMBER_ID` are not set the server starts normally but WhatsApp is disabled — other transports (Genesys, web UI) are unaffected.

---

## Step 3 — Expose the Server Publicly

Meta must be able to reach your server over HTTPS. Use ngrok for local dev:

```bash
ngrok http --domain=pseudoorganic-skylar-hedgehoggy.ngrok-free.dev 7860
```

Your public webhook URL will be:

```
https://pseudoorganic-skylar-hedgehoggy.ngrok-free.dev/whatsapp
```

For production, use your actual domain with a valid TLS certificate.

---

## Step 4 — Register the Webhook in Meta

1. In the Meta Developer Console → **WhatsApp → Configuration → Webhooks**, click **Edit**.
2. Set:
   - **Callback URL**: `https://<your-domain>/whatsapp`
   - **Verify Token**: the same value as `WHATSAPP_WEBHOOK_VERIFICATION_TOKEN` in your `.env`
3. Click **Verify and Save** — Meta will call `GET /whatsapp` and your server will respond with the challenge.
4. Under **Webhook Fields**, subscribe to **`messages`** and **`calls`**.

---

## Step 5 — Install Dependencies

The `webrtc` extra is now included in `requirements.txt`. Re-install:

```bash
pip install -r requirements.txt
```

Or with uv:

```bash
uv pip install -r requirements.txt
```

---

## Step 6 — Run the Server

```bash
source indigo/bin/activate
python3 server.py
```

Now call your WhatsApp Business number — the bot will answer.

---

## Endpoints Added

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/whatsapp` | Webhook verification (Meta calls this once during setup) |
| `POST` | `/whatsapp` | Incoming call events (connect / terminate) |

---

## Session Tracking

WhatsApp sessions appear in `/sessions` and `/health` like all other session types:

```bash
curl http://localhost:7860/sessions
```

```json
{
  "active_sessions": {
    "pod1:whatsapp:whatsapp-+917007998199-abc12345": {
      "type": "whatsapp",
      "identifier": "+917007998199",
      "pod": "pod1"
    }
  }
}
```

---

## Concurrent Parallel Calls

Yes — multiple callers can call simultaneously. Each call is fully isolated:

```
WhatsApp Call 1 → SmallWebRTCConnection #1 → PipelineTask #1 → Azure VoiceLive session #1
WhatsApp Call 2 → SmallWebRTCConnection #2 → PipelineTask #2 → Azure VoiceLive session #2
WhatsApp Call 3 → SmallWebRTCConnection #3 → PipelineTask #3 → Azure VoiceLive session #3
```

Every call gets its own independent:
- WebRTC connection
- Pipeline runner (asyncio task)
- Azure Voice Live session
- Transcription, audio recording, metrics, session logs

### Shared resources (all concurrency-safe)

| Resource | Why it is safe |
|----------|---------------|
| `WhatsAppClient` | Tracks calls in a dict keyed by call ID — each entry is independent |
| `aiohttp.ClientSession` | Designed for concurrent HTTP requests |
| Kafka producer | Concurrent publish supported |
| Session tracker | Protected by `asyncio.Lock()` |
| Redis config | Read-only — each call loads independently |

### Capacity limit

The number of simultaneous WhatsApp calls (plus all other active sessions) is capped by `MAX_CONCURRENT_BOTS` (default 10, set in `.env`):

```env
MAX_CONCURRENT_BOTS=20
```

When the pod is full, new WhatsApp calls receive a `503` response and are not connected. Check `/ready` to see available slots:

```bash
curl http://localhost:7860/ready
# {"status": "ready", "available_slots": 7}
```

### Azure quota

Each concurrent WhatsApp call opens one Azure Voice Live WebSocket session. Make sure your Azure quota covers the total number of simultaneous realtime sessions across all transport types (WhatsApp + Genesys + web UI combined).

---

## Audio — Why It Works with WhatsApp

WhatsApp WebRTC sends audio at **48kHz Opus**. Azure Voice Live expects **16kHz PCM**.

The transport is configured to resample automatically:

```python
# in run_bot_whatsapp()
TransportParams(
    audio_in_sample_rate=16000,   # resample 48kHz WebRTC → 16kHz for Azure
    audio_out_sample_rate=24000,  # Azure outputs 24kHz → encoded back to Opus
)
```

No manual resampling code needed — pipecat handles it inside `SmallWebRTCTransport`.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Meta webhook verification fails (403) | Check `WHATSAPP_WEBHOOK_VERIFICATION_TOKEN` matches exactly in `.env` and Meta console |
| No incoming calls reach the bot | Make sure **Allow voice calls** is enabled for your number in Meta console |
| `ModuleNotFoundError: pipecat.transports.whatsapp` | Run `pip install -r requirements.txt` — the `webrtc` extra was added |
| Token expired errors | Use a permanent token — temporary tokens expire in 2 hours |
| Bot not answering | Check `/health` to confirm the server is running and not at capacity |
| All calls rejected (503) | Increase `MAX_CONCURRENT_BOTS` in `.env` or scale pods |
| Audio sounds wrong speed/pitch | `audio_in_sample_rate=16000` must be set in `TransportParams` — already done |