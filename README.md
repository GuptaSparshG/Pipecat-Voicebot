# pipecat-websocket-bot
> nudge review line 1231
## Top issues

1. Language switching - greeting -> english/hindi (high)
2. Filler music - tool call it take time
3. Whatsapp tool call not get triggered (high)
4. Last name phonetic authentication
5. Blue chip - I am transfering, 20 sec. Normal is working fine (high)
6. PNR identification
7. Intent identification

## Run Locally

### Run bot

```bash
source indigo/bin/activate
python3 server.py
```

### Run ngrok

```bash
source indigo/bin/activate
ngrok --version
ngrok config add-authtoken 3A9UUj7ruScyPMzzA5tfKLfh8JW_3Q4tYGXaZu9j7P6bpr31E
ngrok http --domain=pseudoorganic-skylar-hedgehoggy.ngrok-free.dev 7860
```

Call 01206954506 and press 0 for your local bot

### RAG

indigo_baggane_policy.txt (hard coded in system prompt - line 345-374)
iata_codes.txt (routing_check_prompt.md hard coded - line 15)

### Test Data

Prompt enruchment : bot_fast_api.py
run_bot
on_open

Blue chip : Pankaj 9818418298 (line 832)

Vip : VIP_CIP = true (line 885)

Bookings data : Gaurav 7719422457 (three cases single pnr found, multiple pnr (Gauran) and no pnr (Rajan)) - see below
Line 295
_pnr_capture_prompt : take pnr from user
_no_pnr_path_prompt : flight number
_routing_check_prompt : international code share or stretch (3-4 checks)
_authentication_prompt : last name authentication from pnr data


Emergency response : ERM = true (line 889)
Flight_Disruption : (line 893)
Overage : overload do not play greeting message (line 897)

Line 911
sub_case_a : Phone needed!!!
sub_case_b : Gaurav 7719422457
sub_case_c : Rajan 97177443932

PNR identification

## Intents
ERM - intent identification
VIP - speak and transfer
Flight_Disruption - Yes (call transfer) - No main flow
Overage - Call volume (NOT POSSIBLE)
Bluechip - Identified at source (API), In case you want to transfer about blue chip account - transfer, No - normal flow
sub_case_a (0 pnr) : Phone needed!!!
sub_case_b (multiple PNR): Gaurav 7719422457
sub_case_c : Rajan 97177443932
## Important code files

1. Pipline and llm config - pipeline_factory.py line 305-350
2. Tools - tools_schema.txt loaded in pipecat_config.py - line 581

## Code flow

### System Prompt loading

1. bot_fast_api.py - run_bot (line 676) > load_config_from_redis (line 701) 
2. pipecat_config.py - load_config_from_redis (line 788) > _load_file_config (line 805) > system_prompt.md load (line 670)
3. 

### Tool definition loading

1. bot_fast_api.py - run_bot (line 676) > load_config_from_redis (line 701) 
2. pipecat_config.py - load_config_from_redis (line 788) > _load_file_config (line 805) > tool_schema.txt load (line 690) > tool_definitions.txt load (line 700)

## Development Mode
```bash
uvicorn src.audioconnector.main:app --reload
```

### Production Mode
```bash
uvicorn src.audioconnector.main:app --host 0.0.0.0 --port 8080
## Docker

To build and run with Docker:

1. Build the image:
   ```bash
   docker build -t pipecat-server .
   ```

2. Run the container:
   ```bash
   docker run -p 7860:7860 --env-file .env pipecat-server
   ```

Make sure to provide the necessary environment variables via `--env-file` or `-e` flags.

And the full mapping at a glance:

Intent	Category	Detail
New_Bookings, Name_Change, Codeshare, EU	OUT_OF_SCOPE	COMPLEX_BOOKING
Cancel_Booking, FlightDisruption	OUT_OF_SCOPE	CANCEL_OR_RESCHEDULE_EXCEPTION
Refund_Status	OUT_OF_SCOPE	REFUND_DISPUTE
Baggage_Assistance	OUT_OF_SCOPE	LOST_BAGGAGE
Mobility_Services	OUT_OF_SCOPE	SPECIAL_ASSISTANCE
VIP, BluChip intents	OUT_OF_SCOPE	VIP_CUSTOMER
ERM	OUT_OF_SCOPE	FRAUD_SUSPECTED
Error_Handling	COMMUNICATION_FAILURE	TECHNICAL_ERROR
Booking_Status	COMMUNICATION_FAILURE	PNR_NOT_FOUND
Flight_Status	COMMUNICATION_FAILURE	FLIGHT_NOT_FOUND
Other_Query	COMMUNICATION_FAILURE	FAQ_NOT_ANSWERED
Default	COMMUNICATION_FAILURE	OTHER