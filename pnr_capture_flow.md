# PNR Capture Flow

---

```
  ┌─────────────────────────────────────────────────────────────────┐
  │         PNR CAPTURE FLOW                                        │
  │  Activated: Sub-case C or any intent requiring PNR              │
  └──────────────────────────┬──────────────────────────────────────┘
                             │
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  PHASE 1 — ATTEMPT 1   (begins when {{MSG_PNR_ASK}} is spoken)
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
                             │
                             ▼
                   Speak {{MSG_PNR_ASK}}
                             │
                             ▼
              Customer gives input
                             │
                             ▼
        ┌────────────────────────────────────┐
        │  PNR PROCESSING (silent)           │
        │  Rule 1: strip spaces              │
        │  Rule 2: extract after trigger word│
        │  Reconstruct: NATO / letter / digit│
        └──────────────────┬─────────────────┘
                           │
              ┌────────────┴────────────┐
              ▼                         ▼
         ≠ 6 chars                  = 6 chars
              │                         │
         F1 → go to                Read back in NATO
         ATTEMPT 2                 ("A for Alpha…
                                    is that correct?")
                                         │
                         ┌───────────────┼─────────────────────┐
                         ▼               ▼                     ▼
                    Affirmative    Partial correction       F5 or F6
                         │         (max 2 per attempt)          │
                         │         slot in → read back          │
                         │         3rd rejection / no           │
                         │         specific fix → F5            │
                         │               │                      │
                         │               └──────────────────────┤
                         │                                      │
                         ▼                                      ▼
                   PNR CONFIRMED                           ATTEMPT 2

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  PHASE 1 — ATTEMPT 2   (begins when {{MSG_PNR_RETRY}} is spoken)
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
                             │
                             ▼
                  Speak {{MSG_PNR_RETRY}}
                  (partial correction count resets)
                             │
                             ▼
              Customer gives input → PNR Processing
                             │
              ┌──────────────┴──────────────┐
              ▼                              ▼
         ≠ 6 chars                       = 6 chars
              │                              │
         F1 → go to                   Read back NATO
         PHASE 2                             │
                          ┌──────────────────┼──────────────────┐
                          ▼                  ▼                  ▼
                     Affirmative       Partial correction   F5 or F6
                          │            (max 2, resets)          │
                          │            3rd rejection / no       │
                          │            specific fix → F5        │
                          │                  │                  │
                          │                  └──────────────────┤
                          │                                     │
                          ▼                                     ▼
                    PNR CONFIRMED                          PHASE 2

  HARD GATE: Phase 2 only if {{MSG_PNR_ASK}} AND {{MSG_PNR_RETRY}}
             have both been spoken and both attempts have failed.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  PNR CONFIRMED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  Say {{MSG_HOLD_SHORT}}
    → call retrieve_booking_by_pnr
    → play_audio (duration 11) while tool runs
    → ROUTING CHECK → AUTHENTICATION FLOW

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  PHASE 2 — WHATSAPP FALLBACK
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  STEP 1 — FIRST ACTION: call send_whatsapp_message (no speech before this)
    to: CallerNumber (digits only, with country code, no '+')
    msg: "Please reply with your 6-character PNR…"
    → then speak fallback message
             │
             ▼
  STEP 2 — WAIT CYCLES (watch for Option A or B throughout)
    Cycle 1: play_audio(11) → "I'm waiting for your PNR on WhatsApp…" → play_audio(11)
    Cycle 2: play_audio(11) → "Still waiting for your PNR on WhatsApp." → play_audio(11)
             │
             ▼
  STEP 3 — CHECK RECEIPT
    "Have you received the WhatsApp message I sent?"
             │
      ┌──────┴──────────┐
      ▼                  ▼
  YES / no response      NO
      │                  │
  continue           resend once (send_whatsapp_message)
  waiting            → speak "I've resent the message"
      │              → repeat Step 2 once more
      │              → still nothing → Option C
      │
      ▼
  STEP 4 — HANDLE OUTCOME

  Option A — Customer says PNR on the call
    → reconstruct → read back NATO → confirm
    ├── Confirmed  → PNR CONFIRMED
    └── F5 / fail  → Option C (no retry)

  Option B — "[WhatsApp reply from customer]: ABC123" arrives
    → read back NATO → confirm
    ├── Confirmed                        → PNR CONFIRMED
    ├── ROUTING CHECK fails after lookup → transfer_to_agent intent Booking_Status
    └── F5 / fail                        → Option C (no retry)

  Option C — PNR not received
    → speak transfer message
    → transfer_to_agent
      reason: "PNR not received after WhatsApp fallback exhausted"
      intent: Booking_Status, Queue CPD_Desk, Skill Booking_Status
```
