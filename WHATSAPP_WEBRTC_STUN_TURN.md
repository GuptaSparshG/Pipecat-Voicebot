# WebRTC, STUN & TURN — WhatsApp Transport

## What is WebRTC here?

When a user calls your WhatsApp Business number, Meta does not send audio over a webhook. Instead it establishes a **WebRTC peer-to-peer connection** directly between Meta's servers and your bot server. Audio flows over this connection in real time.

`SmallWebRTCTransport` (used inside `run_bot_whatsapp`) is what manages this WebRTC connection on your side.

---

## What is STUN?

STUN (Session Traversal Utilities for NAT) is a lightweight protocol that lets both sides of a WebRTC call discover their **public IP and port** before attempting to connect. Without it, servers behind NAT (Network Address Translation) cannot tell each other where to send UDP packets.

### Already configured — no setup needed

`WhatsAppClient` automatically uses Google's free public STUN server when you do not pass `ice_servers`:

```python
# pipecat does this internally
IceServer(urls="stun:stun.l.google.com:19302")
```

You do not need to configure or host anything for STUN.

---

## What is TURN?

TURN (Traversal Using Relays around NAT) is a **relay server**. When two peers cannot connect directly (e.g. symmetric NAT, strict firewalls), all audio is relayed through the TURN server instead of flowing peer-to-peer.

TURN is only used as a fallback — WebRTC always tries direct connection (via STUN) first.

---

## Do You Need TURN?

| Where your server runs | Need TURN? | Why |
|------------------------|-----------|-----|
| Cloud / Kubernetes with public IP (AWS, GCP, Azure) | **No** | Public IP — Meta connects directly. STUN is enough. |
| Local machine (dev) behind home or office router | **Possibly** | Symmetric NAT can block incoming WebRTC UDP even if ngrok is running |
| ngrok tunnel | **Not applicable** | ngrok only tunnels HTTP/WebSocket — WebRTC UDP media flows directly, not through ngrok |

**For production on any cloud server — STUN is enough. Do nothing.**

---

## Adding a TURN Server (Local Dev Only)

If calls connect but you hear no audio, or the WebRTC handshake times out on your local machine, add a TURN server.

Edit the `WhatsAppClient` initialization in `server.py`:

```python
from pipecat.transports.smallwebrtc.connection import IceServer

whatsapp_client = WhatsAppClient(
    whatsapp_token=WHATSAPP_TOKEN,
    phone_number_id=WHATSAPP_PHONE_NUMBER_ID,
    session=_aiohttp_session,
    whatsapp_secret=WHATSAPP_APP_SECRET,
    ice_servers=[
        IceServer(urls="stun:stun.l.google.com:19302"),
        IceServer(
            urls="turn:your-turn-server.com:3478",
            username="your_username",
            credential="your_password",
        ),
    ],
)
```

### Free TURN options for development

| Provider | Free tier |
|----------|-----------|
| [Metered](https://metered.ca) | 50 GB/month free |
| [Xirsys](https://xirsys.com) | Free tier available |
| [Twilio Network Traversal](https://www.twilio.com/stun-turn) | Free with Twilio account |

---

## How the Full Connection Flow Works

```
1. User calls WhatsApp Business number
        ↓
2. Meta sends POST /whatsapp webhook to your server
        ↓
3. WhatsAppClient reads the SDP offer from the webhook body
        ↓
4. WhatsAppClient creates a SmallWebRTCConnection
   — ICE candidates gathered using STUN (Google's server)
        ↓
5. WhatsAppClient sends SDP answer back to Meta via WhatsApp Cloud API
        ↓
6. ICE negotiation completes — direct UDP media stream established
   (or relayed via TURN if direct fails)
        ↓
7. SmallWebRTCTransport receives audio frames → pipeline → Azure Voice Live
        ↓
8. Azure Voice Live responds → pipeline → SmallWebRTCTransport sends audio back
        ↓
9. User hears the bot
```

---

## Summary

| Item | Status |
|------|--------|
| STUN | Automatic — Google's STUN server used by default |
| TURN (cloud production) | Not needed |
| TURN (local dev) | Optional — only if direct WebRTC fails |
| WebRTC audio resampling | Handled — 48kHz Opus → 16kHz PCM for Azure |
| Concurrent calls | Each call gets its own WebRTC connection — fully isolated |
