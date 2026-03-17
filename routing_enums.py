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
    # → {"Queue": Queue.CPD_DESK, "SKill": Skill.BOOKING_STATUS}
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
# INTENT → ROUTING MAP
# Used by transfer_to_agent handler in bot_fast_api.py
# Key = intent string passed by LLM
# Value = {"Queue": Queue, "SKill": Skill}
# ─────────────────────────────────────────────

INTENT_SKILL_MAP: dict = {
    # ── New booking / availability query ──
    "New_Bookings":         {"Queue": Queue.INBOUND_DESK,   "SKill": Skill.NEW_BOOKINGS_CHANGES},

    # ── Booking status / PNR info ──
    "Booking_Status":       {"Queue": Queue.CPD_DESK,        "SKill": Skill.BOOKING_STATUS},

    # ── Flight status ──
    "Flight_Status":        {"Queue": Queue.IROP_DESK,       "SKill": Skill.FLIGHT_STATUS},

    # ── Refund ──
    "Refund_Status":        {"Queue": Queue.INBOUND_DESK,    "SKill": Skill.REFUND_STATUS},

    # ── Cancel / reschedule ──
    "Cancel_Booking":       {"Queue": Queue.INBOUND_DESK,    "SKill": Skill.CANCEL_BOOKING},

    # ── Lost / damaged baggage ──
    "Baggage_Assistance":   {"Queue": Queue.MHB_DESK,        "SKill": Skill.BAGGAGE_ASSISTANCE},

    # ── PNR errors / capture failures ──
    "Error_Handling":       {"Queue": Queue.INBOUND_DESK,    "SKill": Skill.ERROR_HANDLING},

    # ── Off-topic / abusive / sensitive / manipulation ──
    "Other_Query":          {"Queue": Queue.INBOUND_DESK,    "SKill": Skill.OTHER_QUERY},

    # ── Safety / security threats ──
    "ERM":                  {"Queue": Queue.ERM_DESK,         "SKill": Skill.ERM},

    # ── VIP customers ──
    "VIP":                  {"Queue": Queue.STRECH_DESK,     "SKill": Skill.VIP},

    # ── Flight disruption ──
    "FlightDisruption":     {"Queue": Queue.STRECH_DESK,     "SKill": Skill.STRETCH_DISRUPTION},

    # ── Codeshare queries ──
    "Codeshare":            {"Queue": Queue.CODESHARE_DESK,  "SKill": Skill.CODESHARE},

    # ── Name change requests ──
    "Name_Change":          {"Queue": Queue.NAME_CHANGE_DESK, "SKill": Skill.NAME_CHANGE},

    # ── BluChip loyalty ──
    "Tier_Benefits":        {"Queue": Queue.BLUCHIP_DESK,    "SKill": Skill.TIER_BENEFITS},
    "Acc_RP":               {"Queue": Queue.BLUCHIP_DESK,    "SKill": Skill.ACC_RP},
    "Red_RP":               {"Queue": Queue.BLUCHIP_DESK,    "SKill": Skill.RED_RP},
    "Program_Partners":     {"Queue": Queue.BLUCHIP_DESK,    "SKill": Skill.PROGRAM_PARTNERS},
    "Enrollment_Login":     {"Queue": Queue.BLUCHIP_DESK,    "SKill": Skill.ENROLLMENT_LOGIN},
    "Account_Mgmt":         {"Queue": Queue.BLUCHIP_DESK,    "SKill": Skill.ACCOUNT_MGMT},

    # ── Special assistance / mobility ──
    "Mobility_Services":    {"Queue": Queue.SPECIAL_ASSISTANCE_DESK, "SKill": Skill.MOBILITY_SERVICES},

    # ── EU queries ──
    "EU":                   {"Queue": Queue.ERM_DESK,         "SKill": Skill.EU},

    # ── Fallback ──
    "Default":              {"Queue": Queue.INBOUND_DESK,    "SKill": Skill.DEFAULT},
}
