import json
import logging
import asyncio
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
        # ✅ MATCHING TYPESCRIPT EXACTLY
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
        
        # ✅ MATCHING TYPESCRIPT: Audio buffering
        self.audio_buffer: List[bytes] = []
        self.audio_buffer_size = 0
        self.audio_send_interval: Optional[asyncio.Task] = None
        
        # ✅ TypeScript constants
        self.max_audio_buffer_size = 16000  # 2 seconds
        self.audio_send_rate = 0.100  # 100ms
        self.audio_chunk_size = 1600  # 200ms
        
        # ✅ Message rate limiting
        self.message_queue: List[ServerMessage] = []
        self.is_processing_queue = False
        self.message_interval = 0.020  # 20ms
        
        # ✅ Transcript rate limiting  
        self.last_transcript_sent = 0
        self.transcript_min_interval = 0.050  # 50ms
        self.transcript_buffer: Optional[Dict[str, Any]] = None
        self.transcript_timer = None

    async def close(self):
        """Close the WebSocket connection"""
        if self.closed:
            return

        # Cancel timers
        if self.transcript_timer:
            self.transcript_timer.cancel()
        
        if self.audio_send_interval:
            self.audio_send_interval.cancel()

        if self.pipecat_service:
            await self.pipecat_service.stop()

        try:
            await self.ws.close()
        except Exception:
            pass

        self.closed = True

    def set_conversation_id(self, conversation_id: str):
        self.conversation_id = conversation_id

    def set_input_variables(self, input_variables: JsonStringMap):
        self.input_variables = input_variables

    def set_selected_media(self, selected_media: MediaParameter):
        self.selected_media = selected_media

    def set_is_audio_playing(self, is_audio_playing: bool):
        self.is_audio_playing = is_audio_playing

    def set_is_bot_speaking(self, is_speaking: bool):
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

    def queue_message(self, message: ServerMessage):
        """Queue a message for rate-limited sending"""
        self.message_queue.append(message)
        if not self.is_processing_queue:
            asyncio.create_task(self._process_message_queue())

    async def _process_message_queue(self):
        """Process message queue with rate limiting"""
        if self.is_processing_queue or len(self.message_queue) == 0:
            return

        self.is_processing_queue = True

        while len(self.message_queue) > 0:
            message = self.message_queue.pop(0)
            await self._send_immediate(message)
            
            if len(self.message_queue) > 0:
                await asyncio.sleep(self.message_interval)

        self.is_processing_queue = False

    async def send(self, message: ServerMessage):
        """Send a message (rate-limited via queue)"""
        self.queue_message(message)

    async def _send_immediate(self, message: ServerMessage):
        """Send immediately without rate limiting"""
        if self.closed:
            return

        if message['type'] == 'event':
            self.logger.debug(f"Sending event: {message['parameters']['entities'][0]['type']}")
        else:
            self.logger.debug(f"Sending {message['type']} message")
        
        await self.ws.send_text(json.dumps(message))


    async def send_audio(self, bytes_data: bytes):
        """
        ASYNC version – runs inside active event loop.
        Fixes: RuntimeError 'no running event loop'
        """
        if self.closed:
            self.logger.warning("[SESSION] Cannot send audio: session closed")
            return

        # Buffer audio safely
        self.audio_buffer.append(bytes_data)
        self.audio_buffer_size += len(bytes_data)

        # Start flush loop only once
        if not self.audio_send_interval:
            loop = asyncio.get_running_loop()
            self.audio_send_interval = loop.create_task(self._audio_flush_loop())

        # Emergency flush if buffer is too large
        if self.audio_buffer_size >= self.max_audio_buffer_size:
            asyncio.create_task(self._flush_audio_buffer())


############PARMIN   ############ AUDIO SENDING METHODS ############
    # def send_audio(self, bytes_data: bytes):
    #     """
    #     ✅ EXACTLY MATCHING TYPESCRIPT sendAudio() - SYNCHRONOUS
    #     Buffer audio frames and flush periodically
    #     """
    #     if self.closed:
    #         self.logger.warning("[SESSION] Cannot send audio: session closed")
    #         return

    #     # ✅ Buffer audio (synchronous like TypeScript!)
    #     self.audio_buffer.append(bytes_data)
    #     self.audio_buffer_size += len(bytes_data)
        
    #     self.logger.debug(f"[SESSION] 📦 Buffered {len(bytes_data)} bytes, total buffer: {self.audio_buffer_size} bytes")

    #     # ✅ Start sender loop once
    #     if not self.audio_send_interval or self.audio_send_interval.done():
    #         self.logger.info("[SESSION] 🚀 Starting audio flush loop")
    #         self.audio_send_interval = asyncio.create_task(self._audio_flush_loop())

    #     # ✅ Emergency flush if buffer grows too large
    #     if self.audio_buffer_size >= self.max_audio_buffer_size:
    #         self.logger.warning(f"[SESSION] ⚠️ Buffer overflow: {self.audio_buffer_size} bytes, scheduling emergency flush")
    #         # Schedule flush but don't block
    #         asyncio.create_task(self._flush_audio_buffer())

    async def _audio_flush_loop(self):
        """
        ✅ EXACTLY MATCHING TYPESCRIPT audio flush interval
        Flush every 100ms
        """
        self.logger.info("[SESSION] 🔄 Audio flush loop started (100ms interval)")
        try:
            loop_count = 0
            while not self.closed:
                await asyncio.sleep(self.audio_send_rate)
                loop_count += 1
                
                if loop_count % 10 == 0:
                    self.logger.debug(f"[SESSION] Flush loop tick {loop_count}, buffer: {self.audio_buffer_size} bytes")
                
                await self._flush_audio_buffer()
        except asyncio.CancelledError:
            self.logger.info("[SESSION] Audio flush loop cancelled")
            pass

    async def _flush_audio_buffer(self):
        """
        ✅ EXACTLY MATCHING TYPESCRIPT flushAudioBuffer()
        """
        if len(self.audio_buffer) == 0 or self.closed:
            return
        
        frame_count = len(self.audio_buffer)
        total_size = self.audio_buffer_size
        
        self.logger.info(f"[SESSION] 📤 Flushing {frame_count} frames ({total_size} bytes)")
        
        # ✅ CRITICAL: Backpressure protection (from TypeScript!)
        # FastAPI WebSocket doesn't expose bufferedAmount, so we check state
        if self.ws.client_state.name != 'CONNECTED':
            self.logger.warning("[SESSION] ⚠️ WS not connected, dropping audio")
            self.audio_buffer = []
            self.audio_buffer_size = 0
            return

        # Combine all buffered frames
        combined = bytearray(total_size)
        offset = 0
        for buf in self.audio_buffer:
            combined[offset:offset + len(buf)] = buf
            offset += len(buf)

        self.audio_buffer = []
        self.audio_buffer_size = 0

        await self._send_audio_chunked(bytes(combined))

    async def _send_audio_chunked(self, bytes_data: bytes):
        """
        ✅ EXACTLY MATCHING TYPESCRIPT sendAudioChunked()
        """
        if len(bytes_data) == 0:
            return
            
        if len(bytes_data) <= self.audio_chunk_size:
            self.logger.info(f"[SESSION] ➡️ Sending {len(bytes_data)} bytes to Genesys")
            await self.ws.send_bytes(bytes_data)
            return

        # Send in chunks with pacing
        self.logger.info(f"[SESSION] ➡️ Sending {len(bytes_data)} bytes in {self.audio_chunk_size}-byte chunks")
        pos = 0
        chunk_num = 0
        while pos < len(bytes_data) and not self.closed:
            end = min(pos + self.audio_chunk_size, len(bytes_data))
            chunk = bytes_data[pos:end]

            self.logger.debug(f"[SESSION] Chunk {chunk_num}: {len(chunk)} bytes")
            await self.ws.send_bytes(chunk)

            pos = end
            chunk_num += 1
            if pos < len(bytes_data):
                await asyncio.sleep(0.010)  # 10ms smooth pacing
        
        self.logger.info(f"[SESSION] ✅ Sent {chunk_num} chunks to Genesys")

    async def send_transcript(self, text: str, is_final: bool, role: str = "user", confidence: float = 0.9):
        """Send transcript with rate limiting"""
        import time
        
        now = time.time()
        
        self.transcript_buffer = {
            'text': text,
            'is_final': is_final,
            'role': role,
            'confidence': confidence
        }
        
        if is_final:
            await self._send_transcript_immediate(text, confidence, is_final, role)
            return
        
        if self.transcript_timer:
            self.transcript_timer.cancel()
        
        if now - self.last_transcript_sent >= self.transcript_min_interval:
            await self._send_transcript_immediate(text, confidence, is_final, role)
        else:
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
        """Send transcript immediately"""
        import time
        
        if not self.selected_media or not self.selected_media.get('channels'):
            self.logger.warning("Cannot send transcript: no media channel selected")
            return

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
        
        self.queue_message(message)
        self.last_transcript_sent = time.time()
        
        self.logger.debug(f"Transcript: '{text}' (final={is_final}, role={role})")

    async def send_barge_in(self):
        """Send barge-in event (time-sensitive, immediate)"""
        barge_in_event: EventEntityBargeIn = {
            'type': 'barge_in',
            'data': {}
        }
        message = self.create_message('event', {
            'entities': [barge_in_event]
        })
        
        await self._send_immediate(message)
        self.logger.info("Sent barge-in event")
        
        self.set_is_bot_speaking(False)
        self.set_is_audio_playing(False)

    async def send_turn_response(self, disposition: BotTurnDisposition, text: Optional[str], confidence: Optional[float]):
        """Send bot turn response"""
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
        """Send disconnect (immediate)"""
        self.disconnecting = True
        
        disconnect_parameters: DisconnectParameters = {
            'reason': reason,
            'info': info,
            'outputVariables': output_variables
        }
        message = self.create_message('disconnect', disconnect_parameters)
        await self._send_immediate(message)

    async def send_closed(self):
        """Send closed (immediate)"""
        message = self.create_message('closed', {})
        await self._send_immediate(message)

    async def check_if_bot_exists(self) -> bool:
        return True

    async def process_bot_start(self):
        """Process bot start"""
        if not self.pipecat_service:
            self.pipecat_service = PipecatService(self)
        await self.pipecat_service.start()

    async def process_binary_message(self, data: bytes):
        """Process incoming binary audio from Genesys"""
        if self.disconnecting or self.closed:
            return

        if self.is_bot_speaking or self.is_audio_playing:
            self.logger.info("User interrupted bot - sending barge-in")
            await self.send_barge_in()

        if self.is_capturing_dtmf:
            return

        if self.pipecat_service:
            await self.pipecat_service.send_user_audio(data)
        else:
            self.logger.warning("Pipecat not started; ignoring audio.")

    def process_dtmf(self, digit: str):
        """Process DTMF digit"""
        self.logger.debug(f"DTMF digit: {digit}")

    # Pipecat event handlers
    async def on_pipecat_transcript(self, text: str, is_final: bool, role: str):
        """Handle transcript from Pipecat"""
        confidence = 0.98 if is_final else 0.85
        await self.send_transcript(text, is_final, role, confidence)

    async def on_pipecat_bot_started_speaking(self):
        """Handle bot started speaking"""
        self.set_is_bot_speaking(True)
        self.logger.debug("Bot started speaking")

    async def on_pipecat_bot_stopped_speaking(self):
        """Handle bot stopped speaking"""
        self.set_is_bot_speaking(False)
        self.logger.debug("Bot stopped speaking")

    async def on_pipecat_bot_response(self, text: str):
        """Handle bot response"""
        await self.send_turn_response('match', text, 1.0)