import os
import json
import httpx
import traceback
from dotenv import load_dotenv
from loguru import logger as log

load_dotenv()

# IndiGo Navitaire API base URL and credentials
INDIGO_BASE_URL = os.getenv("INDIGO_BASE_URL", "")
INDIGO_USER_KEY = os.getenv("INDIGO_USER_KEY", "")
INDIGO_USERNAME = os.getenv("INDIGO_USERNAME", "")
INDIGO_PASSWORD = os.getenv("INDIGO_PASSWORD", "")
INDIGO_DOMAIN = os.getenv("INDIGO_DOMAIN", "")


def _indigo_base_headers() -> dict:
    return {
        "Content-Type": "application/json",
        "user_key": INDIGO_USER_KEY,
    }


async def _fetch_indigo_token(client: httpx.AsyncClient) -> str:
    """Fetch a short-lived bearer token from the IndiGo token endpoint."""
    payload = {
        "credentials": {
            "username": INDIGO_USERNAME,
            "alternateIdentifier": "",
            "password": INDIGO_PASSWORD,
            "domain": INDIGO_DOMAIN,
            "channelType": "default",
        },
        "applicationName": "",
    }
    resp = await client.post(
        f"{INDIGO_BASE_URL}/v2/token",
        headers=_indigo_base_headers(),
        json=payload,
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    token = (
        (data.get("data") or {}).get("token")
        or data.get("access_token")
        or data.get("token")
        or ""
    )
    if not token:
        log.warning("_fetch_indigo_token: unexpected token response shape: %s", json.dumps(data)[:300])
    return token


def build_retrieve_booking_handler():
    """
    Returns a Pipecat FunctionCallParams-compatible async handler for retrieve_booking_by_pnr.
    Fetches a fresh IndiGo auth token, then retrieves the booking by record locator.
    """
    async def handler(params):
        try:
            args = params.arguments
            record_locator = (args.get("recordLocator") or args.get("record_locator") or "").strip().upper()

            if not record_locator:
                await params.result_callback({"error": "recordLocator is required"})
                return

            log.info("retrieve_booking_by_pnr: record_locator=%s", record_locator)

            async with httpx.AsyncClient() as client:
                try:
                    token = await _fetch_indigo_token(client)
                except Exception:
                    log.exception("retrieve_booking_by_pnr: failed to fetch IndiGo token")
                    await params.result_callback({"error": "Authentication failed — could not obtain IndiGo token"})
                    return

                if not token:
                    await params.result_callback({"error": "Authentication failed — empty token received"})
                    return

                headers = {
                    **_indigo_base_headers(),
                    "Authorization": token,
                }
                try:
                    resp = await client.get(
                        f"{INDIGO_BASE_URL}/v1/booking/retrieve/byRecordLocator/{record_locator}",
                        headers=headers,
                        timeout=30,
                    )
                    log.info("retrieve_booking_by_pnr: HTTP %s for record_locator=%s", resp.status_code, record_locator)
                    if resp.status_code == 404:
                        log.warning("retrieve_booking_by_pnr: 404 not found for record_locator=%s body=%s", record_locator, resp.text[:300])
                        await params.result_callback({"error": f"Booking not found for PNR {record_locator}"})
                        return
                    resp.raise_for_status()
                    data = resp.json()
                except Exception:
                    log.exception("retrieve_booking_by_pnr: HTTP error for record_locator=%s", record_locator)
                    await params.result_callback({"error": "Failed to retrieve booking from IndiGo"})
                    return

            log.info("retrieve_booking_by_pnr: response received for {}", record_locator)
            log.info("retrieve_booking_by_pnr: full response = {}", json.dumps(data, indent=2))
            await params.result_callback({
                "operation": "retrieve_booking_by_pnr",
                "request": {"record_locator": record_locator},
                "response": data,
            })

        except Exception as e:
            log.error(f"[tool:retrieve_booking_by_pnr] error: {e}\n{traceback.format_exc()}")
            await params.result_callback({"error": str(e)})

    return handler
