"""
routing_enums.py
================
Genesys queue and skill routing configuration for IndiGo voice agent.

Defines:
  - Queue   — all valid Genesys queue names
  - Skill   — all valid Genesys skill names
  - INTENT_SKILL_MAP — maps transfer intent → (Queue, Skill)

Usage:
    from routing_enums import Queue, Skill, INTENT_SKILL_MAP

    routing = INTENT_SKILL_MAP.get("Booking_Status")
    # → {"Queue": Queue.CPD_DESK, "Skill": Skill.BOOKING_STATUS}
"""

from enum import Enum


# ─────────────────────────────────────────────
# QUEUES
# ─────────────────────────────────────────────

class Queue(str, Enum):
    EU_DESK               = "EU_Desk"
    STRECH_DESK           = "Strech_Desk"
    CODESHARE_DESK        = "Codeshare_Desk"
    INBOUND_DESK          = "Inbound_Desk"
    CPD_DESK              = "CPD_Desk"
    IROP_DESK             = "IROP_Desk"
    MHB_DESK              = "MHB_Desk"
    NAME_CHANGE_DESK      = "Name_Change_Desk"
    BLUCHIP_DESK          = "BluChip_Desk"
    SPECIAL_ASSISTANCE_DESK = "Special_Assistance_Desk"
    ERM_DESK              = "ERM_Desk"


# ─────────────────────────────────────────────
# SKILLS
# ─────────────────────────────────────────────

class Skill(str, Enum):
    # EU_Desk
    EU                    = "EU"
    EU_DISRUPTION         = "EU_Disruption"

    # Strech_Desk
    STRECH                = "Strech"
    STRETCH_DISRUPTION    = "Stretch_Disruption"
    VIP                   = "VIP"

    # Codeshare_Desk
    CODESHARE             = "Codeshare"
    CODESHARE_DISRUPTION  = "Codeshare_Disruption"

    # Inbound_Desk
    OTHER_GEO             = "Other_Geo"
    NEW_BOOKINGS_CHANGES  = "New_Bookings/Changes"
    BOOKING_STATUS        = "Booking_Status"
    FLIGHT_STATUS         = "Flight_Status"
    REFUND_STATUS         = "Refund_Status"
    CANCEL_BOOKING        = "Cancel_Booking"
    OTHER_QUERY           = "Other_Query"
    BAGGAGE_ASSISTANCE    = "Baggage_Assistance"
    ERROR_HANDLING        = "Error_Handling"
    DEFAULT               = "Default"

    # IROP_Desk
    OTHER_DISRUPTION      = "Other_Disruption"
    FLIGHT_CANCELLED      = "Flight_Cancelled/Changed"

    # Name_Change_Desk
    NAME_CHANGE           = "Name_Change"

    # BluChip_Desk
    TIER_BENEFITS         = "Tier_Benefits"
    ACC_RP                = "Acc_RP"
    RED_RP                = "Red_RP"
    PROGRAM_PARTNERS      = "Program_Partners"
    ENROLLMENT_LOGIN      = "Enrollment/Login"
    ACCOUNT_MGMT          = "Account_Mgmt"

    # Special_Assistance_Desk
    MOBILITY_SERVICES     = "Mobility_Services"

    # ERM_Desk
    ERM                   = "ERM"

    # CPD_Desk (overlaps with Inbound)
    CPD_BOOKING_STATUS    = "Booking_Status"   # same value as BOOKING_STATUS, routed via CPD_Desk

    # MHB_Desk (overlaps with Inbound)
    MHB_BAGGAGE           = "Baggage_Assistance"  # same value, routed via MHB_Desk


# ─────────────────────────────────────────────
# QUEUE → SKILL MEMBERSHIP
# Full reference of which skills belong to which queue
# ─────────────────────────────────────────────

QUEUE_SKILLS: dict = {
    Queue.EU_DESK: [
        Skill.EU,
        Skill.EU_DISRUPTION,
    ],
    Queue.STRECH_DESK: [
        Skill.STRECH,
        Skill.STRETCH_DISRUPTION,
        Skill.VIP,
    ],
    Queue.CODESHARE_DESK: [
        Skill.CODESHARE,
        Skill.CODESHARE_DISRUPTION,
    ],
    Queue.INBOUND_DESK: [
        Skill.OTHER_GEO,
        Skill.NEW_BOOKINGS_CHANGES,
        Skill.BOOKING_STATUS,
        Skill.FLIGHT_STATUS,
        Skill.REFUND_STATUS,
        Skill.CANCEL_BOOKING,
        Skill.OTHER_QUERY,
        Skill.BAGGAGE_ASSISTANCE,
        Skill.ERROR_HANDLING,
        Skill.DEFAULT,
    ],
    Queue.CPD_DESK: [
        Skill.BOOKING_STATUS,
    ],
    Queue.IROP_DESK: [
        Skill.OTHER_DISRUPTION,
        Skill.FLIGHT_STATUS,
        Skill.FLIGHT_CANCELLED,
    ],
    Queue.MHB_DESK: [
        Skill.BAGGAGE_ASSISTANCE,
    ],
    Queue.NAME_CHANGE_DESK: [
        Skill.NAME_CHANGE,
    ],
    Queue.BLUCHIP_DESK: [
        Skill.TIER_BENEFITS,
        Skill.ACC_RP,
        Skill.RED_RP,
        Skill.PROGRAM_PARTNERS,
        Skill.ENROLLMENT_LOGIN,
        Skill.ACCOUNT_MGMT,
    ],
    Queue.SPECIAL_ASSISTANCE_DESK: [
        Skill.MOBILITY_SERVICES,
    ],
    Queue.ERM_DESK: [
        Skill.ERM,
    ],
}


# ─────────────────────────────────────────────
# QUEUE DISPLAY NAMES (Genesys queue display names)
# ─────────────────────────────────────────────

QUEUE_DISPLAY_NAME: dict = {
    Queue.EU_DESK:                "EU Desk Aionos",
    Queue.STRECH_DESK:            "Stretch Desk Aionos",
    Queue.CODESHARE_DESK:         "Codeshare Desk Aionos",
    Queue.INBOUND_DESK:           "Inbound Desk Aionos",
    Queue.CPD_DESK:               "CPD Desk Aionos",
    Queue.IROP_DESK:              "IROP Desk Aionos",
    Queue.MHB_DESK:               "MHB Desk Aionos",
    Queue.NAME_CHANGE_DESK:       "Name Change Desk Aionos",
    Queue.BLUCHIP_DESK:           "BluChip Desk Aionos",
    Queue.SPECIAL_ASSISTANCE_DESK: "Special Assistance Desk Aionos",
    Queue.ERM_DESK:               "ERM Desk Aionos",
}


# ─────────────────────────────────────────────
# INTENT → ROUTING MAP
# Used by transfer_to_agent handler in bot_fast_api.py
# Key = intent string passed by LLM
# Value = {"Queue": Queue, "QueueName": str, "Skill": Skill}
# ─────────────────────────────────────────────

INTENT_SKILL_MAP: dict = {
    # ── New booking / availability query ──
    "New_Bookings":         {"Queue": Queue.INBOUND_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.INBOUND_DESK],            "Skill": Skill.NEW_BOOKINGS_CHANGES},

    # ── Booking status / PNR info ──
    "Booking_Status":       {"Queue": Queue.CPD_DESK,                "QueueName": QUEUE_DISPLAY_NAME[Queue.CPD_DESK],                "Skill": Skill.BOOKING_STATUS},

    # ── Flight status ──
    "Flight_Status":        {"Queue": Queue.IROP_DESK,               "QueueName": QUEUE_DISPLAY_NAME[Queue.IROP_DESK],               "Skill": Skill.FLIGHT_STATUS},

    # ── Refund ──
    "Refund_Status":        {"Queue": Queue.INBOUND_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.INBOUND_DESK],            "Skill": Skill.REFUND_STATUS},

    # ── Cancel / reschedule ──
    "Cancel_Booking":       {"Queue": Queue.INBOUND_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.INBOUND_DESK],            "Skill": Skill.CANCEL_BOOKING},

    # ── Lost / damaged baggage ──
    "Baggage_Assistance":   {"Queue": Queue.MHB_DESK,                "QueueName": QUEUE_DISPLAY_NAME[Queue.MHB_DESK],                "Skill": Skill.BAGGAGE_ASSISTANCE},

    # ── PNR errors / capture failures ──
    "Error_Handling":       {"Queue": Queue.INBOUND_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.INBOUND_DESK],            "Skill": Skill.ERROR_HANDLING},

    # ── Off-topic / abusive / sensitive / manipulation ──
    "Other_Query":          {"Queue": Queue.INBOUND_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.INBOUND_DESK],            "Skill": Skill.OTHER_QUERY},

    # ── Safety / security threats ──
    "ERM":                  {"Queue": Queue.ERM_DESK,                "QueueName": QUEUE_DISPLAY_NAME[Queue.ERM_DESK],                "Skill": Skill.ERM},

    # ── VIP customers ──
    "VIP":                  {"Queue": Queue.STRECH_DESK,             "QueueName": QUEUE_DISPLAY_NAME[Queue.STRECH_DESK],             "Skill": Skill.VIP},

    # ── Flight disruption ──
    "FlightDisruption":     {"Queue": Queue.IROP_DESK,             "QueueName": QUEUE_DISPLAY_NAME[Queue.IROP_DESK],             "Skill": Skill.FLIGHT_CANCELLED},

    # ── Codeshare queries ──
    "Codeshare":            {"Queue": Queue.STRECH_DESK,             "QueueName": QUEUE_DISPLAY_NAME[Queue.STRECH_DESK],             "Skill": Skill.STRECH},

    # ── Name change requests ──
    "Name_Change":          {"Queue": Queue.NAME_CHANGE_DESK,        "QueueName": QUEUE_DISPLAY_NAME[Queue.NAME_CHANGE_DESK],        "Skill": Skill.NAME_CHANGE},

    # ── BluChip loyalty ──
    "Tier_Benefits":        {"Queue": Queue.BLUCHIP_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.BLUCHIP_DESK],            "Skill": Skill.TIER_BENEFITS},
    "Acc_RP":               {"Queue": Queue.BLUCHIP_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.BLUCHIP_DESK],            "Skill": Skill.ACC_RP},
    "Red_RP":               {"Queue": Queue.BLUCHIP_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.BLUCHIP_DESK],            "Skill": Skill.RED_RP},
    "Program_Partners":     {"Queue": Queue.BLUCHIP_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.BLUCHIP_DESK],            "Skill": Skill.PROGRAM_PARTNERS},
    "Enrollment_Login":     {"Queue": Queue.BLUCHIP_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.BLUCHIP_DESK],            "Skill": Skill.ENROLLMENT_LOGIN},
    "Account_Mgmt":         {"Queue": Queue.BLUCHIP_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.BLUCHIP_DESK],            "Skill": Skill.ACCOUNT_MGMT},

    # ── Special assistance / mobility ──
    "Mobility_Services":    {"Queue": Queue.SPECIAL_ASSISTANCE_DESK, "QueueName": QUEUE_DISPLAY_NAME[Queue.SPECIAL_ASSISTANCE_DESK], "Skill": Skill.MOBILITY_SERVICES},

    # ── EU queries ──
    "EU":                   {"Queue": Queue.EU_DESK,                 "QueueName": QUEUE_DISPLAY_NAME[Queue.EU_DESK],                 "Skill": Skill.EU},

    # ── Fallback ──
    "Default":              {"Queue": Queue.INBOUND_DESK,            "QueueName": QUEUE_DISPLAY_NAME[Queue.INBOUND_DESK],            "Skill": Skill.DEFAULT},
}


# ─────────────────────────────────────────────
# INTENT → SALESFORCE DISPOSITION MAP
# Maps intent → (Category, Sub_Category, Reasons) for Salesforce case logging.
# Used as a fallback when the LLM omits these fields in disconnect_call / transfer_to_agent.
# ─────────────────────────────────────────────

INTENT_DISPOSITION_MAP: dict[str, tuple[str, str, str]] = {
    "Baggage_Assistance":  ("Query", "Baggage",                          "Contents/ Carriage Restrictions"),
    "Booking_Status":      ("Query", "Booking related",                  "PNR / Booking status"),
    "Flight_Status":       ("Query", "Booking related",                  "Terminal/Flight information"),
    "Refund_Status":       ("Query", "Refund",                           "Refund Status/ETA"),
    "Cancel_Booking":      ("Query", "Booking related",                  "PNR / Booking status"),
    "New_Bookings":        ("Query", "Booking related",                  "PNR / Booking status"),
    "FlightDisruption":    ("Query", "Booking related",                  "Terminal/Flight information"),
    "Name_Change":         ("Query", "Booking related",                  "PNR / Booking status"),
    "Codeshare":           ("Query", "Booking related",                  "Terminal/Flight information"),
    "ERM":                 ("Other", "Other",                            "Relevant disposition not available"),
    "VIP":                 ("Other", "Other",                            "Relevant disposition not available"),
    "Error_Handling":      ("Other", "Relevant disposition not available", "Relevant disposition not available"),
    "Other_Query":         ("Other", "Other",                            "Relevant disposition not available"),
    "Default":             ("Other", "Other",                            "Relevant disposition not available"),
}


# ─────────────────────────────────────────────
# CALL OUTCOME ENUMS
# ─────────────────────────────────────────────

class CallOutcome(str, Enum):
    CONTAINED            = "CONTAINED"             # Agent resolved the call — disconnect_call fired
    HUMAN_TRANSFER       = "HUMAN_TRANSFER"         # Agent escalated to a human agent
    ERROR                = "ERROR"                  # Neither disconnect_call nor transfer_to_agent fired


class TransferReasonCategory(str, Enum):
    """Top-level grouping — was the transfer natural or a bot failure?"""
    OUT_OF_SCOPE          = "OUT_OF_SCOPE"           # Task is structurally outside the agent's capability
    COMMUNICATION_FAILURE = "COMMUNICATION_FAILURE"  # Agent / user couldn't understand each other


class TransferReason(str, Enum):
    """Detailed sub-reason for the transfer."""
    # ── OUT_OF_SCOPE sub-reasons ──
    COMPLEX_BOOKING                = "COMPLEX_BOOKING"                # Multi-step booking needing human
    CANCEL_OR_RESCHEDULE_EXCEPTION = "CANCEL_OR_RESCHEDULE_EXCEPTION" # Complex cancel / reschedule
    REFUND_DISPUTE                 = "REFUND_DISPUTE"                 # Disputed refund requiring human review
    LOST_BAGGAGE                   = "LOST_BAGGAGE"                   # Physical baggage claim
    SPECIAL_ASSISTANCE             = "SPECIAL_ASSISTANCE"             # Mobility / medical needs
    DOCUMENT_VERIFICATION          = "DOCUMENT_VERIFICATION"          # ID / visa / document check
    VIP_CUSTOMER                   = "VIP_CUSTOMER"                   # VIP / BluChip escalation
    FRAUD_SUSPECTED                = "FRAUD_SUSPECTED"                # ERM / security threat
    INACCESSIBLE_INFORMATION       = "INACCESSIBLE_INFORMATION"       # Info exists but agent can't retrieve it
    PAYMENT_ISSUE                  = "PAYMENT_ISSUE"                  # Payment / transaction failure
    # ── COMMUNICATION_FAILURE sub-reasons ──
    ANGRY_OR_UPSET_CUSTOMER        = "ANGRY_OR_UPSET_CUSTOMER"        # Customer is emotional / abusive
    LANGUAGE_BARRIER               = "LANGUAGE_BARRIER"               # Language mismatch
    FAQ_NOT_ANSWERED               = "FAQ_NOT_ANSWERED"               # Agent couldn't answer the query
    PNR_NOT_FOUND                  = "PNR_NOT_FOUND"                  # PNR lookup repeatedly failed
    FLIGHT_NOT_FOUND               = "FLIGHT_NOT_FOUND"               # Flight lookup failed
    SYSTEM_TIMEOUT_OR_NO_RESPONSE  = "SYSTEM_TIMEOUT_OR_NO_RESPONSE"  # API / tool timeout
    TECHNICAL_ERROR                = "TECHNICAL_ERROR"                # Unexpected system error
    COMPLAINT_OR_FEEDBACK          = "COMPLAINT_OR_FEEDBACK"          # Customer wants to log a complaint
    # ── Fallback ──
    OTHER                          = "OTHER"


# Intent → (TransferReasonCategory, TransferReason)
INTENT_TRANSFER_REASON_MAP: dict[str, tuple[TransferReasonCategory, TransferReason]] = {
    "New_Bookings":       (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.COMPLEX_BOOKING),
    "Name_Change":        (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.COMPLEX_BOOKING),
    "Codeshare":          (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.COMPLEX_BOOKING),
    "EU":                 (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.COMPLEX_BOOKING),
    "Cancel_Booking":     (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.CANCEL_OR_RESCHEDULE_EXCEPTION),
    "FlightDisruption":   (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.CANCEL_OR_RESCHEDULE_EXCEPTION),
    "Refund_Status":      (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.REFUND_DISPUTE),
    "Baggage_Assistance": (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.LOST_BAGGAGE),
    "Mobility_Services":  (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.SPECIAL_ASSISTANCE),
    "VIP":                (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.VIP_CUSTOMER),
    "Tier_Benefits":      (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.VIP_CUSTOMER),
    "Acc_RP":             (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.VIP_CUSTOMER),
    "Red_RP":             (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.VIP_CUSTOMER),
    "Program_Partners":   (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.VIP_CUSTOMER),
    "Enrollment_Login":   (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.VIP_CUSTOMER),
    "Account_Mgmt":       (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.VIP_CUSTOMER),
    "ERM":                (TransferReasonCategory.OUT_OF_SCOPE,          TransferReason.FRAUD_SUSPECTED),
    "Error_Handling":     (TransferReasonCategory.COMMUNICATION_FAILURE, TransferReason.TECHNICAL_ERROR),
    "Booking_Status":     (TransferReasonCategory.COMMUNICATION_FAILURE, TransferReason.PNR_NOT_FOUND),
    "Flight_Status":      (TransferReasonCategory.COMMUNICATION_FAILURE, TransferReason.FLIGHT_NOT_FOUND),
    "Other_Query":        (TransferReasonCategory.COMMUNICATION_FAILURE, TransferReason.FAQ_NOT_ANSWERED),
    "Default":            (TransferReasonCategory.COMMUNICATION_FAILURE, TransferReason.OTHER),
}


def resolve_disposition(intent: str, category: str, sub_category: str, reasons: str) -> tuple[str, str, str]:
    """Return (category, sub_category, reasons), filling any blanks from INTENT_DISPOSITION_MAP."""
    if category and sub_category and reasons:
        return category, sub_category, reasons
    fb_cat, fb_sub, fb_reasons = INTENT_DISPOSITION_MAP.get(
        intent, ("Other", "Other", "Relevant disposition not available")
    )
    return category or fb_cat, sub_category or fb_sub, reasons or fb_reasons
