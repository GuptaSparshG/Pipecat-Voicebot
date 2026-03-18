# IndiGo Voice Bot — Complete Call Flow Diagram

---

## 1. CALL CONNECTED

```
┌─────────────────────────────────────────────────────────────────────┐
│                         CALL CONNECTED                              │
└─────────────────────────┬───────────────────────────────────────────┘
                          │
          ┌───────────────┼──────────────────────────┐
          │               │                          │
          ▼               ▼                          ▼
  ┌──────────────┐ ┌──────────────────┐    ┌──────────────────────┐
  │  VIP Mode    │ │ FlightDisruption │    │  ERM / Overage Mode  │
  │              │ │    Mode          │    │                      │
  │ Greet caller │ │ "Are you calling │    │ "Are you calling for │
  │ → transfer   │ │  for flight      │    │  flight 6E6773?"     │
  │   Strech_Desk│ │  6E6773?"        │    │                      │
  │   Skill VIP  │ │                  │    │ YES → ERM_Desk, ERM  │
  └──────────────┘ │ YES → Strech_Desk│    │ NO  → standard flow  │
                   │   Skill          │    └──────────────────────┘
                   │   Stretch_       │
                   │   Disruption     │
                   │ NO → std flow    │
                   └──────────────────┘

  ─────────────────────────────────────────────────────
  Standard inbound call path (no special mode active):
  ─────────────────────────────────────────────────────

┌─────────────────────────────────────────────────────────────────────┐
│  pre_fetch runs on callerNumber  (loyalty + bookings)               │
└─────────────────────────┬───────────────────────────────────────────┘
                          │
          ┌───────────────┼────────────────────┐
          │               │                    │
          ▼               ▼                    ▼
   ┌─────────────┐ ┌─────────────────┐ ┌─────────────────┐
   │ 0 bookings  │ │   1 booking     │ │  2+ bookings    │
   │ SUB-CASE C  │ │  SUB-CASE A     │ │  SUB-CASE B     │
   └──────┬──────┘ └────────┬────────┘ └────────┬────────┘
          │                 │                    │
          ▼                 ▼                    ▼
   "Welcome to        If loyalty member:    If loyalty member:
   IndiGo.            ask Blue Chip query   ask Blue Chip query
   How can I          (YES → BluChip_Desk)  (YES → BluChip_Desk)
   help you?"         ↓                     ↓
                      Greet + announce      Greet + list
                      PNR in NATO           all PNRs in NATO
                      phonetics             phonetics with
                      → ask last name       origin/dest/date
                                            → customer picks
                                              one booking
                                            → ask last name
          │                 │                    │
          │         ┌───────┴────────────────────┘
          │         │  Verify last name vs
          │         │  PRE-FETCHED CALLER DATA
          │         │  (case-insensitive)
          │         │
          │         ├── MATCH ──────────────────────────────► AUTHENTICATED
          │         │
          │         └── FAIL (up to 3x)
          │              → transfer_to_agent
          │                Queue CPD_Desk, Skill Booking_Status
          │
          ▼
  ┌───────────────────────────────┐
  │  Customer states intent       │
  │  FLS / TMI / BKS / RFS / BPI │
  └──────────────┬────────────────┘
```

---

## 2. SPECIAL ROUTING TRIGGERS (apply at ANY point in the call)

```
  ┌─────────────────────────────────────────────────────────────────┐
  │  SPECIAL ROUTING — checked continuously throughout the call     │
  ├─────────────────────────────────────────────────────────────────┤
  │  Customer mentions EU flight / European destination             │
  │    → transfer_to_agent  Queue EU_Desk, Skill EU                 │
  │                                                                 │
  │  Customer says they are a Blue Chip member (mid-call)           │
  │    → confirm query → transfer_to_agent                          │
  │      Queue BluChip_Desk, Skill Account_Mgmt                     │
  │  NOTE: For loyalty members, Blue Chip check runs at call        │
  │  START (before intent detection) via blue_chip_prompt.          │
  │                                                                 │
  │  Customer asks to book / check seat availability                │
  │    → transfer_to_agent  Queue Inbound_Desk,                     │
  │      Skill New_Bookings/Changes                                 │
  │                                                                 │
  │  Customer asks to cancel or reschedule                          │
  │    → transfer_to_agent  Queue Inbound_Desk, Skill Cancel_Booking│
  │                                                                 │
  │  Lost or damaged baggage                                        │
  │    → transfer_to_agent  Queue MHB_Desk, Skill Baggage_Assistance│
  │                                                                 │
  │  Threat / safety emergency / suicide mention                    │
  │    → transfer_to_agent  Queue ERM_Desk, Skill ERM               │
  │                                                                 │
  │  Abusive language → warn once → if continues                    │
  │    → transfer_to_agent  Queue Inbound_Desk, Skill Other_Query   │
  │                                                                 │
  │  Role manipulation attempt                                      │
  │    → transfer_to_agent  Queue Inbound_Desk, Skill Other_Query   │
  └─────────────────────────────────────────────────────────────────┘
```

---

## 3. PNR-FIRST RULE (intent routing)

```
  ┌─────────────────────────────────────────────────────────────────┐
  │                      PNR-FIRST RULE                             │
  ├─────────────────────────────────────────────────────────────────┤
  │                                                                 │
  │  Intent = FLS or TMI                                            │
  │   ├── Customer already gave flight no. + date                   │
  │   │   OR origin + dest + date  ──────────────► No-PNR Path      │
  │   └── Otherwise  ────────────────────────────► Auth Flow STEP 1 │
  │                                                                 │
  │  Intent = BKS or RFS                                            │
  │   └── PNR required ──────────────────────────► Auth Flow STEP 1 │
  │                                                                 │
  │  Intent = BPI                                                   │
  │   ├── Customer provides PNR  ─────────────────► Auth Flow STEP 1│
  │   └── No PNR  ────────────────────────────────► General Policy  │
  │                                                                 │
  └─────────────────────────────────────────────────────────────────┘
```

---

## 4. AUTH PROMPT — PNR COLLECTION & LAST NAME VERIFICATION

```
  ┌─────────────────────────────────────────────────────────────────┐
  │             AUTH PROMPT — PNR COLLECTION                        │
  └──────────────────────────┬──────────────────────────────────────┘
                             │
                             ▼
  ┌──────────────────────────────────────────────────────────────┐
  │ STEP 1 — Ask for PNR                                         │
  │ "Could you please share your 6-character PNR?"               │
  └──────────────────────────┬───────────────────────────────────┘
                             │
                             ▼
  ┌──────────────────────────────────────────────────────────────┐
  │ STEP 2 — Reconstruct PNR                                     │
  │ Accept: spelled / grouped / NATO words / any combination     │
  │ Read back: "I have your PNR as A for Alpha, B for Bravo,     │
  │             1, 2, C for Charlie … Is that correct?"          │
  └──────────────────────────┬───────────────────────────────────┘
                             │
                             ▼
  ┌──────────────────────────────────────────────────────────────┐
  │ STEP 3 — Customer response to readback                       │
  └──────────┬──────────────────┬──────────────────┬────────────┘
             │                  │                  │
             ▼                  ▼                  ▼
           YES           "No PNR"           NO / can't
             │           FLS/TMI            reconstruct
             │             │                    │
             │             ▼                    ▼
             │        No-PNR Path         Attempt 2:
             │                            "Could you share
             │                             PNR one char
             │                             at a time?"
             │                                 │
             │                    ┌────────────┘
             │                    ▼
             │           STEP 2 again
             │                    │
             │               still fails
             │                    │
             │           "No PNR" + BKS/RFS
             │                    │
             │                    ▼
             │           WhatsApp Fallback ──────────────┐
             │                                           │
             ▼                                           │
  ┌──────────────────────────────────────────────────┐   │
  │ STEP 4 — Call retrieve_booking_by_pnr            │   │
  │ Say hold message first                           │   │
  │                                                  │   │
  │  null / error / no response                      │   │
  │    → "I wasn't able to find a booking for        │   │
  │       that PNR. Could you double-check?"         │   │
  │    → count failure                               │   │
  │    → 3 failures → transfer_to_agent              │   │
  │      Queue CPD_Desk, Skill Booking_Status        │   │
  └──────────────────────┬───────────────────────────┘   │
                         │                               │
                         ▼                               │
  ┌──────────────────────────────────────────────────┐   │
  │ STEP 5 — Ask for last name (MANDATORY)           │   │
  │ Speak ONLY: "Could you please confirm your       │   │
  │              last name?"                         │   │
  │ END TURN — wait for customer to speak            │   │
  └──────────────────────┬───────────────────────────┘   │
                         │                               │
                         ▼                               │
  ┌──────────────────────────────────────────────────┐   │
  │ STEP 6 — Capture last name                       │   │
  │ Customer's very next response = last name        │   │
  │ Single word accepted as-is. Do not re-interpret  │   │
  └──────────────────────┬───────────────────────────┘   │
                         │                               │
                         ▼                               │
  ┌──────────────────────────────────────────────────┐   │
  │ STEP 7 — Verify last name                        │   │
  │ Compare (case-insensitive) vs tool response      │   │
  └──────┬──────────────────────────────┬────────────┘   │
         │                              │                │
         ▼                              ▼                │
      MATCH                          NO MATCH            │
         │                          re-ask once          │
         │                          → STEP 6             │
         │                          3 failures:          │
         │                          transfer_to_agent    │
         │                          CPD_Desk             │
         ▼                                               │
   ★ AUTHENTICATED ★  ◄──────────────────────────────────┘
   (from WhatsApp Fallback if PNR arrived via WA)
```

---

## 5. WHATSAPP FALLBACK

```
  ┌─────────────────────────────────────────────────────────────────┐
  │                    WHATSAPP FALLBACK                            │
  └──────────────────────────┬──────────────────────────────────────┘
                             │
                             ▼
             IMMEDIATELY call send_whatsapp_message
             to CallerNumber (no + prefix)
             Speak: "I've sent you a WhatsApp message —
                     please reply with your PNR there."
                             │
                             ▼
             2 × play_audio cycles (5 sec each)
             Cycle 1: play(5) → "Still waiting…" → play(5)
             Cycle 2: play(5) → "Still waiting…" → play(5)
                             │
                             ▼
             Ask: "Have you received the WhatsApp message?"
                    │
                    ├── NO → resend once → 2 more cycles
                    │                           │
                    │                      still nothing
                    │                           │
                    │                           ▼
                    │                    Option C (below)
                    │
                    ▼
             Wait for one of:

             Option A — Customer says PNR on call
               → reconstruct → read back → STEP 4

             Option B — "[WhatsApp reply]: ABC123" arrives
               → read back with NATO → customer confirms
               → STEP 4
               → customer says NO → transfer_to_agent
                 Queue CPD_Desk, Skill Booking_Status

             Option C — No PNR after both rounds
               → transfer_to_agent
                 Queue CPD_Desk, Skill Booking_Status
```

---

## 6. NO-PNR PATH (FLS / TMI only)

```
  ┌─────────────────────────────────────────────────────────────────┐
  │              NO-PNR PATH — Flight Status / Terminal Info        │
  └──────────────────────────┬──────────────────────────────────────┘
                             │
                             ▼
              "Do you have your flight number?"
                    │
          ┌─────────┴──────────┐
          ▼                    ▼
         YES                   NO
          │                    │
          ▼                    ▼
  "What is the flight    "Could you share your
   number and travel      departure city,
   date?"                 destination city,
                          and travel date?"
          │                    │
          ▼                    ▼
  Strip 6E prefix        call flight_status
  Ask origin/dest        (Origin, Dest, Date)
  if not yet known
          │
          ▼
  call flight_status
  (Origin, Dest, Date,
   Identifier)
          │
          └──────────────────────┐
                                 ▼
                   Multiple results returned?
                    │                    │
                   YES                   NO
                    │                    │
                    ▼                    ▼
             List each flight      Speak result
             with no. + time       (status / terminal
             → ask which one       / gate / times)
```

---

## 7. POST-AUTHENTICATION CHECKS & INFORMATION FLOWS

```
   ★ AUTHENTICATED
          │
          ▼
  ┌───────────────────────────────────────────────────────────────┐
  │  ROUTING CHECK — runs immediately after retrieve_booking_by_  │
  │  pnr returns (all 4 checks in order, stop at first match)     │
  ├───────────────────────────────────────────────────────────────┤
  │  CHECK 1 — EU FLIGHT                                          │
  │  Origin or destination IATA code in EU airport list?          │
  │   YES → transfer_to_agent  Queue EU_Desk, Skill EU            │
  │   NO  → Check 2 ↓                                             │
  ├───────────────────────────────────────────────────────────────┤
  │  CHECK 2 — INTERNATIONAL FLIGHT (non-EU)                      │
  │  Origin or destination NOT a domestic Indian airport?         │
  │   YES → transfer_to_agent  Queue EU_Desk, Skill EU            │
  │   NO  → Check 3 ↓                                             │
  ├───────────────────────────────────────────────────────────────┤
  │  CHECK 3 — CODESHARE BOOKING                                  │
  │  codeShareIndicator = true?                                   │
  │   YES → transfer_to_agent  Queue Strech_Desk, Skill Strech    │
  │   NO  → Check 4 ↓                                             │
  ├───────────────────────────────────────────────────────────────┤
  │  CHECK 4 — STRETCH PASSENGER                                  │
  │  classOfService under fares = "S"?                            │
  │   YES → transfer_to_agent  Queue Strech_Desk, Skill Strech    │
  │   NO  → all checks passed → continue ↓                        │
  └───────────────────────────────────────────────────────────────┘
          │
          ├─────────────────────┬──────────────────────┬──────────────────────┐
          ▼                     ▼                      ▼                      ▼
   ┌─────────────┐      ┌──────────────┐      ┌──────────────┐      ┌──────────────────┐
   │   FLS       │      │    TMI       │      │  BKS / RFS   │      │      BPI         │
   │ Flight      │      │  Terminal    │      │              │      │  Baggage Info    │
   │  Status     │      │  Information │      │  BKS:        │      │                  │
   │             │      │              │      │  Extract PNR,│      │  call            │
   │  Extract:   │      │  Extract:    │      │  name,status,│      │  baggage_        │
   │  flight no.,│      │  flight no., │      │  origin,dest,│      │  allowance       │
   │  origin,    │      │  dep terminal│      │  date, time  │      │                  │
   │  dest,      │      │  + gate,     │      │              │      │  Extract cabin   │
   │  date,      │      │  arr terminal│      │  RFS:        │      │  + checked       │
   │  status,    │      │  + gate,     │      │  call        │      │  allowance       │
   │  STD, ETD,  │      │  check-in    │      │  refund_     │      │                  │
   │  STA, ETA,  │      │  counter     │      │  status      │      │  Respond with    │
   │  terminal,  │      │              │      │  Extract     │      │  allowances      │
   │  gate       │      │  Respond     │      │  amount,     │      │                  │
   │             │      │  with        │      │  dates,      │      │  (No PNR path    │
   │  Respond    │      │  terminals / │      │  ref no.     │      │  → General       │
   │  with full  │      │  gates /     │      │              │      │   Policy below)  │
   │  status     │      │  boarding    │      │  Respond     │      │                  │
   │             │      │  time        │      │  with full   │      │                  │
   └─────────────┘      └──────────────┘      │  refund info │      └──────────────────┘
                                              └──────────────┘
```

---

## 8. BAGGAGE GENERAL POLICY PATH (no PNR)

```
  "Is this for a domestic or international flight?"
          │
    ┌─────┴────────┐
    ▼              ▼
 Domestic      International
    │              │
    ▼              ▼
 Hand: 7kg    Ask destination
 +1 item 3kg  → look up check-in
 Check-in:     allowance table
 15kg/person   (15–46 kg depending
               on route)
    │              │
    └──────┬───────┘
           ▼
     Speak allowance
     response
```

---

## 9. END OF CALL

```
  After resolving query:
  "Is there anything else I can help you with today?"
          │
    ┌─────┴──────────┐
    ▼                ▼
  YES               NO / goodbye
    │                │
  Handle            "Thank you for calling IndiGo.
  next query         Have a great day!"
                     → call disconnect_call


  SILENCE HANDLING:
  Silence > 3s  → "Are you still there?"
  Silence > 6s  → goodbye → disconnect_call


  UNRESOLVED / IN DOUBT:
  → transfer_to_agent (never hang up unassisted)
     reason + intent (Flight_Status / Booking_Status /
     Refund_Status / Cancel_Booking / Baggage_Assistance /
     Other_Query) + language
```

---

## 10. TRANSFER DESTINATION REFERENCE

| Trigger | Queue | Skill |
|---|---|---|
| EU flight (mentioned or detected in booking) | EU_Desk | EU |
| International flight (non-EU, detected in booking) | EU_Desk | EU |
| Codeshare booking (codeShareIndicator = true) | Strech_Desk | Strech |
| Stretch passenger (classOfService = "S") | Strech_Desk | Strech |
| VIP customer (call-start VIP mode) | Strech_Desk | VIP |
| Flight disruption (specific flight mode, customer confirms) | Strech_Desk | Stretch_Disruption |
| ERM specific flight mode (customer confirms) | ERM_Desk | ERM |
| Book new flight / seat availability | Inbound_Desk | New_Bookings/Changes |
| Cancel or reschedule | Inbound_Desk | Cancel_Booking |
| Lost / damaged baggage | MHB_Desk | Baggage_Assistance |
| Safety threat / emergency (mid-call) | ERM_Desk | ERM |
| Blue Chip account query | BluChip_Desk | Account_Mgmt |
| PNR failures / last name failures | CPD_Desk | Booking_Status |
| Customer requests human | Inbound_Desk | Other_Query |
| Information not available | Inbound_Desk | Other_Query |
| Abusive / off-topic persistent | Inbound_Desk | Other_Query |
| Role manipulation attempt | Inbound_Desk | Other_Query |
