import datetime
import json
import os

import aiohttp
from loguru import logger


async def call_salesforce_case_update(call_data: dict, turn_tracker, extra: dict = None) -> None:
    """POST call_data to the Salesforce case+account update endpoint after call ends."""
    base_url = os.getenv("TOOL_BASE_URL", "").rstrip("/")
    if not base_url:
        logger.warning("[sf_update] TOOL_BASE_URL not set — skipping Salesforce update")
        return

    iv = call_data.get("_input_vars", {})

    # Resolve FirstName/LastName: SF vars (if present) > Loyalty > prompt (tool call)
    first_name = (
        iv["SF_FirstName"] if "SF_FirstName" in iv
        else (call_data.get("Loyalty_First_Name__c") or call_data.get("FirstName", ""))
    )
    last_name = (
        iv["SF_LastName"] if "SF_LastName" in iv
        else (call_data.get("Loyalty_Last_Name__c") or call_data.get("LastName", ""))
    )
    logger.info(f"[sf_update] resolved FirstName={first_name!r} LastName={last_name!r}")

    # Build transcript string from turn tracker
    try:
        turns = turn_tracker.get_transcript()
        transcript_text = "\n".join(
            f"User: {t['user']}\nAgent: {t['assistant']}" for t in turns if t.get("user") or t.get("assistant")
        )
    except Exception:
        transcript_text = ""

    payload = {
        "AccountId": iv.get("SF_Account", ""),
        "CaseId": iv.get("SF_Case", ""),
        # "PersonBirthdate": call_data.get("PersonBirthdate", None),
        "Gender__c": call_data.get("Gender__c", ""),
        "Preferred_Language__c": call_data.get("Language") or iv.get("SF_Language", ""),
        "LOB_Queue__c": call_data.get("LOB_Queue__c", "Inbound Desk Aionos"),
        "PNR_No__c": call_data.get("PNR", ""),
        "Category__c": call_data.get("Category", "") or "INBOUND_DESK",
        "Sub_Category__c": call_data.get("Sub_Category", "") or "Other",
        "Reasons__c": call_data.get("Reasons", "") or "Relevant disposition not available",
        "Transcript__c": transcript_text,
        "Loyalty_First_Name__c": call_data.get("Loyalty_First_Name__c"),
        "Loyalty_Last_Name__c": call_data.get("Loyalty_Last_Name__c"),
        "Loyalty_Tier__c": call_data.get("Loyalty_Tier__c", ""),
        "Loyalty_Number__c": call_data.get("Loyalty_Number__c", ""),
        "Loyalty_Email_Id__c": call_data.get("Loyalty_Email_Id__c", ""),
        "Loyalty_Mobile__c": call_data.get("Loyalty_Mobile__c", ""),
        "Loyalty_Identifier__c": call_data.get("Loyalty_Identifier__c", False),
    }
    if (call_data.get("Status") != "" and call_data.get("Status") is not None):
        payload["Status"]= call_data.get("Status")
        
    if ( iv.get("SF_FirstName") == "" or iv.get("SF_FirstName") is None ):
        payload["FirstName"]= call_data.get("booking_first_name") or call_data.get("Loyalty_First_Name__c") or call_data.get("FirstName", "")

    if ( iv.get("SF_LastName") == "" or iv.get("SF_LastName") is None ):
        payload["LastName"]= call_data.get("booking_last_name") or call_data.get("Loyalty_Last_Name__c") or call_data.get("LastName", "")    

    url = f"{base_url}/api/tool-service/salesforce/update/case_and_account"
    logger.info(f"[sf_update] POST {url}")
    logger.info(f"[sf_update] payload={json.dumps(payload, indent=2)}")
    start_time = datetime.datetime.utcnow()
    result_summary = "error"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                body = await resp.text()
                logger.info(f"[sf_update] status={resp.status}")
                logger.info(f"[sf_update] response={body}")
                result_summary = f"status={resp.status} body={body[:200]}"
    except Exception:
        logger.exception("[sf_update] Failed to call Salesforce case update")
        result_summary = "exception"
    finally:
        try:
            turn_tracker.record_tool_call(
                "salesforce_case_update",
                payload,
                result_summary,
                start_time,
                extra=extra,
            )
        except Exception:
            pass
