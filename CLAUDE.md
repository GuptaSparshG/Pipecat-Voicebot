# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the server

```bash
# Activate virtualenv (created at repo root or ~/indigo)
source indigo/bin/activate

# Run locally
python3 server.py

# Expose via ngrok (static domain — pre-configured)
ngrok http --domain=pseudoorganic-skylar-hedgehoggy.ngrok-free.dev 7860
```

Call `01206954506` and press `0` to route to your local bot during testing.

## Docker

```bash
docker build -t pipecat-server .
docker run -p 7860:7860 --env-file .env pipecat-server
```

## Kafka (local dev)

```bash
docker compose -f kafka.yaml up -d
```

## Health / debug endpoints

```bash
curl http://localhost:7860/health
curl http://localhost:7860/metrics
curl http://localhost:7860/ready
curl http://localhost:7860/sessions          # list active sessions
curl http://localhost:7860/transfer/sessions # Genesys-transferable sessions

# Human transfer
curl -X POST "http://localhost:7860/transfer/<session_id>" \
  -H "Content-Type: application/json" \
  -d '{"reason": "Supervisor transfer", "intent": "FlightStatus"}'

# Inject WhatsApp text into active call
curl -X POST "http://localhost:7860/message/<session_id>" \
  -H "Content-Type: application/json" \
  -d '{"text": "B4WBSR"}'
```

## Architecture overview

This is a **real-time voice AI agent** for IndiGo Airlines, deployed as a FastAPI + WebSocket server bridging Genesys (telephony), a web UI (RTVI), and WhatsApp calls to Azure Voice Live (the primary LLM+TTS+STT service).

### Entry points (`server.py`)

Three transport paths converge on `server.py`:

| Transport | WebSocket path | Bot function |
|-----------|---------------|--------------|
| Genesys AudioHook | `/intelliconverse/tel:{phone_number}` | `run_bot()` |
| Web UI (RTVI + Protobuf) | `/ws` | `run_bot_rtvi()` |
| WhatsApp WebRTC | POST `/whatsapp` → WebRTC | `run_bot_whatsapp()` |

`server.py` also owns the Prometheus metrics (`/metrics`), OpenTelemetry tracing setup, and the `SessionTracker` that enforces `MAX_CONCURRENT_BOTS`.

### Pipeline construction (`pipeline_factory.py`)

`build_pipeline_from_config()` reads `config.model_config.stt` to select one of three providers:
- `"azure-voicelive"` → `AzureVoiceLiveLLMService` (primary — used in production)
- `"gemini"` → `GeminiLiveLLMService`
- anything else → `AzureRealtimeBetaLLMService` (fallback)

The returned `Pipeline` object is:
```
ws_transport.input → [AudioInputGate] → ctx.user() → LLM
  → [MetricsCollector, transcript.user()] → ws_transport.output
  → [AudioStreamProcessor, AudioBufferProcessor, transcript.assistant()] → ctx.assistant()
```

`AudioInputGate` is a frame processor that blocks `InputAudioRawFrame` until `BotSpeakingObserver` opens it ~8 seconds after the greeting starts — this prevents the caller from interrupting the uninterruptible greeting.

### Configuration loading (`pipecat_config.py`)

Config source is controlled by the `CONFIG_SOURCE` env var:

- **`file`** (dev/Hero mode): reads `system_prompt.md`, `tool_schema.txt`, `tool_definitions.txt`, `voice.txt` from the working directory.
- **Redis** (default): loads from Redis using the `email` key; falls back to `indigo_default.json`.

`tool_schema.txt` is the OpenAI-format tool list seen by the LLM. `tool_definitions.txt` is the matching HTTP endpoint config. `pipecat_config.py` merges them into a Redis-style dict that `bot_fast_api.py`'s auto-registration loop understands.

The `{{TODAY_DATE}}` placeholder in system prompts is substituted at load time.

### Tool registration (`bot_fast_api.py`)

After `build_pipeline_from_config()` returns the `(pipeline, llm)` pair, `bot_fast_api.py` calls `llm.register_function()` for each tool:
- HTTP tools come from `build_redis_tool_handler()` (reads `tool_definitions.txt`)
- Hardcoded tools: `transfer_to_agent`, `disconnect_call`, `update_call_data`, `play_audio`

Tool handlers are wrapped with `wrap_tool()` (metrics capture) and `_wrap_handler_with_mixer()` (plays hold music while the HTTP call is in flight).

### Session registry and human transfer

`session_registry` (singleton in `session_registry.py`) stores live session references so the `POST /transfer/{session_id}` endpoint can inject frames or send a Genesys disconnect message into any active call. Sessions are registered in `on_open` and unregistered in `on_client_disconnected` / the `finally` block of each `run_bot*` function.

### Nudge / silence detection

Each `run_bot*` function wires up an `on_idle_timeout` handler on the `PipelineTask` (fires every `NUDGE_INTERVAL=6s`). State is tracked via single-element lists (`_bot_busy_ref`, `_nudge_count_ref`, etc.) so closures can mutate across the `BotSpeakingObserver` boundary. `BotSpeakingObserver` resets nudge state on `UserStartedSpeakingFrame` (VAD, no transcript lag).

### Routing (`routing_enums.py`)

`INTENT_SKILL_MAP` maps LLM-returned intent strings (e.g. `"FlightStatus"`, `"ERM"`, `"VIP"`) to Genesys `Queue` + `Skill` enum values. `INTENT_TRANSFER_REASON_MAP` maps the same intents to `(CallCategory, TransferReason)` for Salesforce case logging. Always add new intents to both maps together.

### Observability

- **Kafka** (`transcription_kafka_producer.py`): publishes STT transcriptions and session events. Controlled by `KAFKA_ENABLED`. `KAFKA_LOCAL=true` for Docker dev, `false` for MSK prod.
- **WebSocket transcription feed**: `GET /transcription/{session_id}` (WSS, requires `x-api-key`).
- **Prometheus metrics**: `/metrics` endpoint exposes `voice_active_bot_sessions`, `voice_total_bot_sessions`, etc.
- **OpenTelemetry**: traces + logs exported via OTLP. Disable with `OTEL_SDK_DISABLED=true`.
- **S3 audio recording**: `AudioUploader` uploads full-call WAV to S3 on session end.

## Key configuration files

| File | Purpose |
|------|---------|
| `system_prompt.md` | Active system prompt (file-config mode / Hero brand override) |
| `tool_schema.txt` | OpenAI-format tool definitions seen by the LLM |
| `tool_definitions.txt` | HTTP endpoint configs for each tool |
| `voice.txt` | Azure Voice Live voice name |
| `indigo_default.json` | Fallback config used when Redis is unavailable |
| `Hero_Moto_Prompt.md` | Hero MotoCorp brand prompt (currently overrides Redis prompt in all bot paths) |
| `routing_enums.py` | Genesys queue/skill routing + Salesforce disposition mapping |

## Test data

| Scenario | Input |
|----------|-------|
| BluChip customer | Pankaj — `9818418298` |
| Multiple PNRs | Gaurav — `7719422457` |
| No PNR | Rajan — `97177443932` |
| VIP/CIP | Set `VIP_CIP=true` in call data |
| ERM (fraud) | Set `ERM=true` in call data |
| Flight disruption | Set `Flight_Disruption=true` |
| Overage | Set `overage=true` (skips greeting) |

## Required environment variables

```env
# Azure Realtime (required)
AZURE_REALTIME_API_KEY=
AZURE_REALTIME_BASE_URL=

# Azure Voice Live (required for voicelive pipeline)
AZURE_VOICELIVE_ENDPOINT=
AZURE_VOICELIVE_API_KEY=
AZURE_VOICELIVE_MODEL=gpt-4o
AZURE_VOICELIVE_VOICE=hi-IN-Meera:DragonHDV2.3NeuralAashiNeural

# Auth / routing
GENESYS_API_KEY=
ORGANIZATION_ID=
REDIS_EMAIL_KEY=

# WhatsApp (optional — omit to disable)
WHATSAPP_TOKEN=
WHATSAPP_PHONE_NUMBER_ID=
WHATSAPP_WEBHOOK_VERIFICATION_TOKEN=
WHATSAPP_APP_SECRET=

# Capacity
MAX_CONCURRENT_BOTS=10

# Kafka (optional)
KAFKA_ENABLED=false
KAFKA_LOCAL=true

# Observability
OTEL_SDK_DISABLED=false
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318

# S3 audio recording
S3_KEY_PREFIX=conversations
```