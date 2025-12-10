import json
import logging
from typing import Dict, Any, Optional, List
from uuid import uuid4

from fastapi import WebSocket

from ..protocol.core import JsonStringMap, MediaParameter
from ..protocol.message import (
    ClientMessage, DisconnectParameters, DisconnectReason, 
    EventParameters, ServerMessage, ServerMessageType, 
    SelectParametersForType
)
from ..protocol.voice_bots import (
    BotTurnDisposition, EventEntityBargeIn, 
    EventEntityBotTurnResponse
)
from ..websocket.message_handlers.message_handler_registry import MessageHandlerRegistry
from ..services.pipecat_service import PipecatService

class Session:
    def __init__(self, ws: WebSocket, session_id: str, url: str):
        # ✅ MATCHING TYPESCRIPT: 64000 bytes max per message
        self.MAXIMUM_BINARY_MESSAGE_SIZE = 64000
        self.disconnecting = False
        self.closed = False
        self.ws = ws

        self.message_handler_registry = MessageHandlerRegistry()
        self.pipecat_service: Optional[PipecatService] = None
        self.url = url
        self.client_session_id = session_id
        self.conversation_id: Optional[str] = None
        self.last_server_sequence_number = 0
        self.last_client_sequence_number = 0
        self.input_variables: JsonStringMap = {}
        self.selected_media: Optional[MediaParameter] = None
        self.is_capturing_dtmf = False
        self.is_audio_playing = False
        self.is_bot_speaking = False
        self.logger = logging.getLogger(__name__)
        
        # ✅ MATCHING TYPESCRIPT: Message rate limiting
        self.message_queue: List[ServerMessage] = []
        self.is_processing_queue = False
        self.message_interval = 0.020  # 20ms between messages
        
        # ✅ MATCHING TYPESCRIPT: Transcript rate limiting  
        self.last_transcript_sent = 0
        self.transcript_min_interval = 0.050  # 50ms minimum
        self.transcript_buffer: Optional[Dict[str, Any]] = None
        self.transcript_timer = None

    async def close(self):
        """Close the WebSocket connection"""
        if self.closed:
            return

        # Cancel timers
        if self.transcript_timer:
            self.transcript_timer.cancel()

        if self.pipecat_service:
            await self.pipecat_service.stop()

        try:
            await self.ws.close()
        except Exception:
            pass

        self.closed = True

    def set_conversation_id(self, conversation_id: str):
        """Set the conversation ID"""
        self.conversation_id = conversation_id

    def set_input_variables(self, input_variables: JsonStringMap):
        """Set input variables"""
        self.input_variables = input_variables

    def set_selected_media(self, selected_media: MediaParameter):
        """Set selected media"""
        self.selected_media = selected_media

    def set_is_audio_playing(self, is_audio_playing: bool):
        """Set audio playing status"""
        self.is_audio_playing = is_audio_playing

    def set_is_bot_speaking(self, is_speaking: bool):
        """Set bot speaking status"""
        self.is_bot_speaking = is_speaking

    async def process_text_message(self, data: str):
        """Process incoming text message"""
        if self.closed:
            return

        try:
            message = json.loads(data)
        except json.JSONDecodeError:
            self.logger.error("Invalid JSON message")
            await self.send_disconnect('error', 'Invalid message format', {})
            return

        # Validate sequence numbers and session ID
        if message.get('seq') != self.last_client_sequence_number + 1:
            self.logger.error(f"Invalid client sequence number: {message.get('seq')}")
            await self.send_disconnect('error', 'Invalid client sequence number', {})
            return

        self.last_client_sequence_number = message.get('seq', 0)

        if message.get('serverseq', 0) > self.last_server_sequence_number:
            self.logger.error(f"Invalid server sequence number: {message.get('serverseq')}")
            await self.send_disconnect('error', 'Invalid server sequence number', {})
            return

        if message.get('id') != self.client_session_id:
            self.logger.error(f"Invalid Client Session ID: {message.get('id')}")
            await self.send_disconnect('error', 'Invalid ID specified', {})
            return

        # Find and execute message handler
        handler = self.message_handler_registry.get_handler(message.get('type'))
        if not handler:
            self.logger.error(f"Cannot find a message handler for '{message.get('type')}'")
            return

        await handler.handle_message(message, self)

    def create_message(self, type: ServerMessageType, parameters: Any) -> ServerMessage:
        """Create a server message"""
        self.last_server_sequence_number += 1
        
        message = {
            'id': self.client_session_id,
            'version': '2',
            'seq': self.last_server_sequence_number,
            'clientseq': self.last_client_sequence_number,
            'type': type,
            'parameters': parameters
        }
        return message

    # ✅ MATCHING TYPESCRIPT: Queue messages for rate limiting
    def queue_message(self, message: ServerMessage):
        """Queue a message for rate-limited sending"""
        self.message_queue.append(message)
        # Start processing if not already running
        if not self.is_processing_queue:
            import asyncio
            asyncio.create_task(self._process_message_queue())

    async def _process_message_queue(self):
        """✅ MATCHING TYPESCRIPT processMessageQueue()"""
        if self.is_processing_queue or len(self.message_queue) == 0:
            return

        self.is_processing_queue = True

        while len(self.message_queue) > 0:
            message = self.message_queue.pop(0)
            await self._send_immediate(message)
            
            # Wait 20ms before sending next message
            if len(self.message_queue) > 0:
                await asyncio.sleep(self.message_interval)

        self.is_processing_queue = False

    async def send(self, message: ServerMessage):
        """Send a message (rate-limited via queue)"""
        self.queue_message(message)

    async def _send_immediate(self, message: ServerMessage):
        """✅ MATCHING TYPESCRIPT sendImmediate() - Send without rate limiting"""
        if self.closed:
            return

        if message['type'] == 'event':
            self.logger.info(f"Sending event: {message['parameters']['entities'][0]['type']}")
        else:
            self.logger.info(f"Sending {message['type']} message")
        
        await self.ws.send_text(json.dumps(message))

    async def send_audio(self, bytes_data: bytes):
        """
        ✅ MATCHING TYPESCRIPT sendAudio() / sendAudioChunked()
        Send audio data, potentially chunked
        """
        if len(bytes_data) <= self.MAXIMUM_BINARY_MESSAGE_SIZE:
            self.logger.debug(f"Sending {len(bytes_data)} binary bytes")
            await self.ws.send_bytes(bytes_data)
        else:
            # Send in chunks with 10ms pacing
            current_position = 0
            while current_position < len(bytes_data):
                send_bytes = bytes_data[current_position:current_position + self.MAXIMUM_BINARY_MESSAGE_SIZE]
                self.logger.debug(f"Sending {len(send_bytes)} binary bytes (chunked)")
                await self.ws.send_bytes(send_bytes)
                current_position += self.MAXIMUM_BINARY_MESSAGE_SIZE
                
                # 10ms delay between chunks
                if current_position < len(bytes_data):
                    await asyncio.sleep(0.010)

    async def send_transcript(self, text: str, is_final: bool, role: str = "user", confidence: float = 0.9):
        """
        ✅ MATCHING TYPESCRIPT sendTranscription() with rate limiting
        Send transcript event to Genesys
        """
        import time
        import asyncio
        
        now = time.time()
        
        # Store latest transcript
        self.transcript_buffer = {
            'text': text,
            'is_final': is_final,
            'role': role,
            'confidence': confidence
        }
        
        # If final, send immediately
        if is_final:
            await self._send_transcript_immediate(text, confidence, is_final, role)
            return
        
        # For non-final, use debouncing
        if self.transcript_timer:
            self.transcript_timer.cancel()
        
        # Send if enough time passed
        if now - self.last_transcript_sent >= self.transcript_min_interval:
            await self._send_transcript_immediate(text, confidence, is_final, role)
        else:
            # Schedule delayed send
            delay = self.transcript_min_interval - (now - self.last_transcript_sent)
            self.transcript_timer = asyncio.create_task(self._delayed_transcript_send(delay))

    async def _delayed_transcript_send(self, delay: float):
        """Send transcript after delay"""
        await asyncio.sleep(delay)
        if self.transcript_buffer:
            await self._send_transcript_immediate(
                self.transcript_buffer['text'],
                self.transcript_buffer['confidence'],
                self.transcript_buffer['is_final'],
                self.transcript_buffer['role']
            )

    async def _send_transcript_immediate(self, text: str, confidence: float, is_final: bool, role: str = "user"):
        """✅ MATCHING TYPESCRIPT sendTranscriptionImmediate()"""
        import time
        
        if not self.selected_media or not self.selected_media.get('channels'):
            self.logger.warning("Cannot send transcript: no media channel selected")
            return

        # Genesys: channelId 0 = customer, 1 = agent
        channel_id = 0 if role == "user" else 1
        
        transcript_data = {
            'id': str(uuid4()),
            'channelId': channel_id,
            'isFinal': is_final,
            'alternatives': [
                {
                    'confidence': confidence,
                    'interpretations': [
                        {
                            'type': 'normalized',
                            'transcript': text
                        }
                    ]
                }
            ]
        }
        
        transcript_event = {
            'type': 'transcript',
            'data': transcript_data
        }
        
        message = self.create_message('event', {
            'entities': [transcript_event]
        })
        
        # Queue the message
        self.queue_message(message)
        self.last_transcript_sent = time.time()
        
        self.logger.info(f"Transcript: '{text}' (final={is_final}, role={role})")

    async def send_barge_in(self):
        """
        ✅ MATCHING TYPESCRIPT sendBargeIn()
        Send barge-in event when user interrupts bot (send immediately - time sensitive)
        """
        barge_in_event: EventEntityBargeIn = {
            'type': 'barge_in',
            'data': {}
        }
        message = self.create_message('event', {
            'entities': [barge_in_event]
        })
        
        # Barge-in is time-sensitive, send immediately
        await self._send_immediate(message)
        self.logger.info("Sent barge-in event")
        
        self.set_is_bot_speaking(False)
        self.set_is_audio_playing(False)

    async def send_turn_response(self, disposition: BotTurnDisposition, text: Optional[str], confidence: Optional[float]):
        """✅ MATCHING TYPESCRIPT sendTurnResponse()"""
        bot_turn_response_event: EventEntityBotTurnResponse = {
            'type': 'bot_turn_response',
            'data': {
                'disposition': disposition,
                'text': text,
                'confidence': confidence
            }
        }
        message = self.create_message('event', {
            'entities': [bot_turn_response_event]
        })
        self.queue_message(message)

    async def send_disconnect(self, reason: DisconnectReason, info: str, output_variables: JsonStringMap):
        """✅ MATCHING TYPESCRIPT sendDisconnect() - Send immediately"""
        self.disconnecting = True
        
        disconnect_parameters: DisconnectParameters = {
            'reason': reason,
            'info': info,
            'outputVariables': output_variables
        }
        message = self.create_message('disconnect', disconnect_parameters)
        await self._send_immediate(message)

    async def send_closed(self):
        """✅ MATCHING TYPESCRIPT sendClosed() - Send immediately"""
        message = self.create_message('closed', {})
        await self._send_immediate(message)

    async def check_if_bot_exists(self) -> bool:
        """Check if bot exists"""
        return True

    async def process_bot_start(self):
        """Process bot start"""
        if not self.pipecat_service:
            self.pipecat_service = PipecatService(self)
        await self.pipecat_service.start()

    async def process_binary_message(self, data: bytes):
        """
        ✅ MATCHING TYPESCRIPT processBinaryMessage()
        Process incoming binary message (audio from user)
        """
        if self.disconnecting or self.closed:
            return

        # If bot is speaking and user starts speaking, send barge-in
        if self.is_bot_speaking or self.is_audio_playing:
            self.logger.info("User interrupted bot - sending barge-in")
            await self.send_barge_in()

        # Ignore input while capturing DTMF
        if self.is_capturing_dtmf:
            return

        if self.pipecat_service:
            await self.pipecat_service.send_user_audio(data)
        else:
            self.logger.warning("Pipecat not started; ignoring audio.")

    def process_dtmf(self, digit: str):
        """Process DTMF digit"""
        self.logger.info(f"Ignoring DTMF digit: {digit}")

    # Pipecat event handlers
    async def on_pipecat_transcript(self, text: str, is_final: bool, role: str):
        """Handle transcript from Pipecat"""
        confidence = 0.98 if is_final else 0.85
        await self.send_transcript(text, is_final, role, confidence)

    async def on_pipecat_bot_started_speaking(self):
        """Handle bot started speaking event"""
        self.set_is_bot_speaking(True)
        self.logger.info("Bot started speaking")

    async def on_pipecat_bot_stopped_speaking(self):
        """Handle bot stopped speaking event"""
        self.set_is_bot_speaking(False)
        self.logger.info("Bot stopped speaking")

    async def on_pipecat_bot_response(self, text: str):
        """Handle bot response"""
        await self.send_turn_response('match', text, 1.0)