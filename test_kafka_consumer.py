# """
# Test consumer — reads real-time transcriptions from AWS MSK Kafka.

# All config loaded from .env — no hardcoded credentials.

# Usage:
#     pip install aiokafka python-dotenv
#     python test_kafka_consumer.py
# """

# import asyncio
# import json
# import os
# import ssl

# from aiokafka import AIOKafkaConsumer
# from dotenv import load_dotenv

# load_dotenv(override=True)

# # ── All config from .env ──
# KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "")
# KAFKA_TOPIC = os.getenv("KAFKA_TRANSCRIPTION_TOPIC", "call-transcriptions")
# KAFKA_USERNAME = os.getenv("KAFKA_USERNAME", "")
# KAFKA_PASSWORD = os.getenv("KAFKA_PASSWORD", "")
# KAFKA_SECURITY_PROTOCOL = os.getenv("KAFKA_SECURITY_PROTOCOL", "SASL_SSL")
# KAFKA_SASL_MECHANISM = os.getenv("KAFKA_SASL_MECHANISM", "SCRAM-SHA-512")
# KAFKA_SSL_CA_FILE = os.getenv("KAFKA_SSL_CA_FILE", "")


# async def main():
#     if not KAFKA_BOOTSTRAP_SERVERS:
#         print("❌ KAFKA_BOOTSTRAP_SERVERS not set in .env")
#         return
#     if not KAFKA_USERNAME or not KAFKA_PASSWORD:
#         print("❌ KAFKA_USERNAME or KAFKA_PASSWORD not set in .env")
#         return

#     ssl_context = ssl.create_default_context()
#     if KAFKA_SSL_CA_FILE:
#         ssl_context.load_verify_locations(KAFKA_SSL_CA_FILE)

#     consumer = AIOKafkaConsumer(
#         KAFKA_TOPIC,
#         bootstrap_servers=KAFKA_BOOTSTRAP_SERVERS,
#         # ── SASL_SSL Auth ──
#         security_protocol=KAFKA_SECURITY_PROTOCOL,
#         sasl_mechanism=KAFKA_SASL_MECHANISM,
#         sasl_plain_username=KAFKA_USERNAME,
#         sasl_plain_password=KAFKA_PASSWORD,
#         ssl_context=ssl_context,
#         # ── Deserialization ──
#         value_deserializer=lambda v: json.loads(v.decode("utf-8")),
#         group_id="transcription-test-consumer",
#         auto_offset_reset="latest",
#     )

#     await consumer.start()
#     print(f"✅ Connected to Kafka — listening on topic: {KAFKA_TOPIC}")
#     print("─" * 60)

#     try:
#         async for msg in consumer:
#             data = msg.value
#             event = data.get("event")
#             session_id = data.get("session_id", "")
#             ts = data.get("timestamp", "")[11:19]

#             if event == "session_started":
#                 print(f"\n🟢 [{ts}] Session started: {session_id} ({data.get('type')} — {data.get('identifier')})")

#             elif event == "transcription":
#                 role = data["role"].upper()
#                 text = data["text"]
#                 interim = " (interim)" if data.get("is_interim") else ""
#                 if role == "USER":
#                     print(f"  🎤 [{ts}] USER{interim}: {text}")
#                 else:
#                     print(f"  🤖 [{ts}] ASSISTANT: {text}")

#             elif event == "session_ended":
#                 print(f"🔴 [{ts}] Session ended: {session_id}\n")

#     except KeyboardInterrupt:
#         pass
#     finally:
#         await consumer.stop()
#         print("\nConsumer stopped.")


# if __name__ == "__main__":
#     asyncio.run(main())



########

# """
# Test consumer — reads real-time transcriptions from AWS MSK Kafka.

# All config loaded from .env — no hardcoded credentials.

# Usage:
#     pip install aiokafka python-dotenv
#     python test_kafka_consumer.py
# """

# import asyncio
# import json
# import os
# import ssl

# from aiokafka import AIOKafkaConsumer
# from dotenv import load_dotenv

# load_dotenv(override=True)

# # ── All config from .env ──
# KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "")
# KAFKA_TOPIC = os.getenv("KAFKA_TRANSCRIPTION_TOPIC", "call-transcriptions")
# KAFKA_USERNAME = os.getenv("KAFKA_USERNAME", "")
# KAFKA_PASSWORD = os.getenv("KAFKA_PASSWORD", "")
# KAFKA_SECURITY_PROTOCOL = os.getenv("KAFKA_SECURITY_PROTOCOL", "SASL_SSL")
# KAFKA_SASL_MECHANISM = os.getenv("KAFKA_SASL_MECHANISM", "SCRAM-SHA-512")
# KAFKA_SSL_CA_FILE = os.getenv("KAFKA_SSL_CA_FILE", "")


# async def main():
#     if not KAFKA_BOOTSTRAP_SERVERS:
#         print("❌ KAFKA_BOOTSTRAP_SERVERS not set in .env")
#         return

#     # Base config — always needed
#     consumer_kwargs = {
#         "bootstrap_servers": KAFKA_BOOTSTRAP_SERVERS,
#         "value_deserializer": lambda v: json.loads(v.decode("utf-8")),
#         "group_id": "transcription-test-consumer",
#         "auto_offset_reset": "latest",
#     }

#     # Add SASL_SSL auth only if credentials are provided (MSK / production)
#     # If not provided, connects without auth (local Docker Kafka)
#     if KAFKA_USERNAME and KAFKA_PASSWORD and KAFKA_SECURITY_PROTOCOL:
#         ssl_context = ssl.create_default_context()
#         if KAFKA_SSL_CA_FILE:
#             ssl_context.load_verify_locations(KAFKA_SSL_CA_FILE)
#         consumer_kwargs.update({
#             "security_protocol": KAFKA_SECURITY_PROTOCOL,
#             "sasl_mechanism": KAFKA_SASL_MECHANISM,
#             "sasl_plain_username": KAFKA_USERNAME,
#             "sasl_plain_password": KAFKA_PASSWORD,
#             "ssl_context": ssl_context,
#         })
#         print(f"🔐 Auth: {KAFKA_SASL_MECHANISM}")
#     else:
#         print("🔓 Auth: PLAINTEXT (no auth — local mode)")

#     consumer = AIOKafkaConsumer(KAFKA_TOPIC, **consumer_kwargs)

#     await consumer.start()
#     print(f"✅ Connected to Kafka — listening on topic: {KAFKA_TOPIC}")
#     print("─" * 60)

#     try:
#         async for msg in consumer:
#             data = msg.value
#             event = data.get("event")
#             session_id = data.get("session_id", "")
#             ts = data.get("timestamp", "")[11:19]

#             if event == "session_started":
#                 print(f"\n🟢 [{ts}] Session started: {session_id} ({data.get('type')} — {data.get('identifier')})")

#             elif event == "transcription":
#                 role = data["role"].upper()
#                 text = data["text"]
#                 interim = " (interim)" if data.get("is_interim") else ""
#                 if role == "USER":
#                     print(f"  🎤 [{ts}] USER{interim}: {text}")
#                 else:
#                     print(f"  🤖 [{ts}] ASSISTANT: {text}")

#             elif event == "session_ended":
#                 print(f"🔴 [{ts}] Session ended: {session_id}\n")

#     except KeyboardInterrupt:
#         pass
#     finally:
#         await consumer.stop()
#         print("\nConsumer stopped.")


# if __name__ == "__main__":
#     asyncio.run(main())


########


"""
Test consumer — reads real-time transcriptions from Kafka.

Uses the same KAFKA_LOCAL flag as the producer:
  KAFKA_LOCAL=true  → connects to localhost:9092, no auth
  KAFKA_LOCAL=false → connects to MSK with SASL_SSL

Usage:
    pip install aiokafka python-dotenv
    python test_kafka_consumer.py
"""

import asyncio
import json
import os
import ssl

from aiokafka import AIOKafkaConsumer
from dotenv import load_dotenv

load_dotenv(override=True)

# ── Same flags as producer ──
KAFKA_LOCAL = os.getenv("KAFKA_LOCAL", "false").lower() == "true"
KAFKA_LOCAL_BOOTSTRAP = os.getenv("KAFKA_LOCAL_BOOTSTRAP_SERVERS", "localhost:9092")

KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "")
KAFKA_TOPIC = os.getenv("KAFKA_TRANSCRIPTION_TOPIC", "call-transcriptions")
KAFKA_USERNAME = os.getenv("KAFKA_USERNAME", "")
KAFKA_PASSWORD = os.getenv("KAFKA_PASSWORD", "")
KAFKA_SECURITY_PROTOCOL = os.getenv("KAFKA_SECURITY_PROTOCOL", "SASL_SSL")
KAFKA_SASL_MECHANISM = os.getenv("KAFKA_SASL_MECHANISM", "SCRAM-SHA-512")
KAFKA_SSL_CA_FILE = os.getenv("KAFKA_SSL_CA_FILE", "")


async def main():
    # ── Build config based on KAFKA_LOCAL flag ──
    consumer_kwargs = {
        "value_deserializer": lambda v: json.loads(v.decode("utf-8")),
        "group_id": "transcription-test-consumer",
        "auto_offset_reset": "latest",
    }

    if KAFKA_LOCAL:
        consumer_kwargs["bootstrap_servers"] = KAFKA_LOCAL_BOOTSTRAP
        print(f"🔓 Mode: LOCAL ({KAFKA_LOCAL_BOOTSTRAP}, no auth)")
    else:
        if not KAFKA_BOOTSTRAP_SERVERS:
            print("❌ KAFKA_LOCAL=false but KAFKA_BOOTSTRAP_SERVERS not set in .env")
            return
        if not KAFKA_USERNAME or not KAFKA_PASSWORD:
            print("❌ KAFKA_LOCAL=false but KAFKA_USERNAME/KAFKA_PASSWORD not set in .env")
            return

        ssl_context = ssl.create_default_context()
        if KAFKA_SSL_CA_FILE:
            ssl_context.load_verify_locations(KAFKA_SSL_CA_FILE)

        consumer_kwargs["bootstrap_servers"] = KAFKA_BOOTSTRAP_SERVERS
        consumer_kwargs["security_protocol"] = KAFKA_SECURITY_PROTOCOL
        consumer_kwargs["sasl_mechanism"] = KAFKA_SASL_MECHANISM
        consumer_kwargs["sasl_plain_username"] = KAFKA_USERNAME
        consumer_kwargs["sasl_plain_password"] = KAFKA_PASSWORD
        consumer_kwargs["ssl_context"] = ssl_context
        print(f"🔐 Mode: MSK ({KAFKA_BOOTSTRAP_SERVERS.split(',')[0]}..., {KAFKA_SASL_MECHANISM})")

    consumer = AIOKafkaConsumer(KAFKA_TOPIC, **consumer_kwargs)

    await consumer.start()
    print(f"✅ Connected to Kafka — listening on topic: {KAFKA_TOPIC}")
    print("─" * 60)

    try:
        async for msg in consumer:
            data = msg.value
            event = data.get("event")
            session_id = data.get("session_id", "")
            ts = data.get("timestamp", "")[11:19]

            if event == "session_started":
                print(f"\n🟢 [{ts}] Session started: {session_id} ({data.get('type')} — {data.get('identifier')})")

            elif event == "transcription":
                role = data["role"].upper()
                text = data["text"]
                interim = " (interim)" if data.get("is_interim") else ""
                if role == "USER":
                    print(f"  🎤 [{ts}] USER{interim}: {text}")
                else:
                    print(f"  🤖 [{ts}] ASSISTANT: {text}")

            elif event == "session_ended":
                print(f"🔴 [{ts}] Session ended: {session_id}\n")

    except KeyboardInterrupt:
        pass
    finally:
        await consumer.stop()
        print("\nConsumer stopped.")


if __name__ == "__main__":
    asyncio.run(main())