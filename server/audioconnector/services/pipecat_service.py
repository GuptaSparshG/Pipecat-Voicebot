"""
FIXED Audio Pipeline - Matches TypeScript Implementation Exactly

Key fixes:
1. Strict 20ms frame boundary enforcement
2. Proper buffer synchronization with locks
3. Backpressure-aware sending
4. Consistent timing matching TypeScript
5. DEBUG LOGGING to trace audio flow
"""

import asyncio
import audioop
import base64
import websockets
import time
import struct
from enum import Enum
from typing import Optional, List
from pipecat.frames.frames import (
    OutputAudioRawFrame, EndFrame, TransportMessageFrame, 
    TTSAudioRawFrame, InputAudioRawFrame, Frame, AudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    TransportMessageUrgentFrame,
)
from pipecat.serializers.protobuf import ProtobufFrameSerializer


class ConnectionState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    FAILED = "failed"


class PipecatService:
    """
    Pipecat audio service with EXACT TypeScript-matching frame handling
    """
    
    # Audio constants matching TypeScript EXACTLY
    GENESYS_SAMPLE_RATE = 8000
    GENESYS_FRAME_MS = 20
    GENESYS_SAMPLES_PER_FRAME = 160  # (8000 * 20) / 1000
    GENESYS_BYTES_PER_FRAME_PCMU = 160  # PCMU: 1 byte per sample
    GENESYS_BYTES_PER_FRAME_PCM16 = 320  # PCM16: 2 bytes per sample
    
    # Pipecat side
    PIPECAT_SAMPLE_RATE = 24000  # Sarvam TTS outputs 24kHz based on config
    
    # TypeScript timing: send every 100ms in 1600-byte (200ms) chunks
    AUDIO_SEND_RATE_SEC = 0.100  # 100ms
    AUDIO_CHUNK_SIZE = 1600  # 200ms = 10 frames of 160 bytes
    MAX_AUDIO_BUFFER_SIZE = 16000  # 2 seconds max buffer
    
    def __init__(self, session):
        self.session = session
        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.serializer = ProtobufFrameSerializer()
        self.receive_task: Optional[asyncio.Task] = None
        self.logger = session.logger
        
        # Connection management
        self.connection_state = ConnectionState.DISCONNECTED
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5
        self.reconnect_delay_base = 1.0
        self.reconnect_delay_max = 30.0
        self.connection_timeout = 10.0
        
        # PCM16 accumulator buffer (like TS agentResampleBuffer)
        self._pcm16_buffer = bytearray()
        
        # PCMU output buffer (list of 160-byte frames)
        self._pcmu_frames: List[bytes] = []
        self._pcmu_total_bytes = 0
        
        # Single lock for all buffer operations
        self._buffer_lock = asyncio.Lock()
        
        # Audio sender task
        self._audio_send_task: Optional[asyncio.Task] = None
        
        # Stats
        self._frames_generated = 0
        self._bytes_sent = 0
        self._audio_frames_received = 0
        self._messages_received = 0
        self._send_start_time: Optional[float] = None
        
        # URL config
        self._pipecat_url = "ws://localhost:7860/ws"

    async def start(self):
        """Start the Pipecat service"""
        await self._connect_with_retry()

    async def _connect_with_retry(self):
        """Connect with exponential backoff"""
        self.reconnect_attempts = 0
        
        while self.reconnect_attempts < self.max_reconnect_attempts:
            try:
                self.connection_state = ConnectionState.CONNECTING
                self.logger.info(f"Connecting to Pipecat at {self._pipecat_url}")
                
                self.ws = await asyncio.wait_for(
                    websockets.connect(self._pipecat_url),
                    timeout=self.connection_timeout
                )
                
                self.connection_state = ConnectionState.CONNECTED
                self.reconnect_attempts = 0
                self.logger.info("Connected to Pipecat successfully")
                
                # Start receive loop and audio sender
                self.receive_task = asyncio.create_task(self._receive_loop())
                self._start_audio_sender()
                return
                
            except (asyncio.TimeoutError, Exception) as e:
                self.reconnect_attempts += 1
                self.logger.error(f"Connection failed (attempt {self.reconnect_attempts}): {e}")
                
                if self.reconnect_attempts < self.max_reconnect_attempts:
                    delay = min(self.reconnect_delay_base * (2 ** self.reconnect_attempts), self.reconnect_delay_max)
                    await asyncio.sleep(delay)
        
        self.connection_state = ConnectionState.FAILED
        await self.session.send_disconnect('error', 'Failed to connect to bot service', {})

    def _start_audio_sender(self):
        """Start the periodic audio sender (matches TS audioSendInterval)"""
        if self._audio_send_task is None or self._audio_send_task.done():
            self._audio_send_task = asyncio.create_task(self._audio_send_loop())
            self._send_start_time = time.time()
            self.logger.info("[AUDIO] Audio sender task started")

    async def _audio_send_loop(self):
        """
        Matches TypeScript's setInterval for audio sending
        Sends buffered audio every 100ms
        """
        self.logger.info("[AUDIO] Audio send loop running")
        try:
            while True:
                await asyncio.sleep(self.AUDIO_SEND_RATE_SEC)
                
                if self.session.disconnecting or self.session.closed:
                    self.logger.info("[AUDIO] Session closing, stopping audio sender")
                    break
                
                await self._flush_audio_buffer()
                
        except asyncio.CancelledError:
            self.logger.info("[AUDIO] Audio sender cancelled")
        except Exception as e:
            self.logger.error(f"[AUDIO] Audio send loop error: {e}")

    async def _flush_audio_buffer(self):
        """
        Matches TypeScript flushAudioBuffer exactly
        Combines buffered frames and sends in chunks
        """
        async with self._buffer_lock:
            if len(self._pcmu_frames) == 0:
                return
            
            frame_count = len(self._pcmu_frames)
            total_bytes = self._pcmu_total_bytes
            
            # Combine all frames
            combined = b''.join(self._pcmu_frames)
            self._pcmu_frames = []
            self._pcmu_total_bytes = 0
        
        self.logger.info(f"[AUDIO] Flushing {frame_count} frames ({total_bytes} bytes)")
        
        # Send chunked (matches TS sendAudioChunked)
        await self._send_audio_chunked(combined)

    async def _send_audio_chunked(self, audio_bytes: bytes):
        """
        Matches TypeScript sendAudioChunked exactly
        Sends in 1600-byte (200ms) chunks with 10ms pacing
        """
        if len(audio_bytes) == 0:
            return
        
        if len(audio_bytes) <= self.AUDIO_CHUNK_SIZE:
            self.logger.info(f"[AUDIO] Sending {len(audio_bytes)} bytes to Genesys")
            await self.session.send_audio(audio_bytes)
            self._bytes_sent += len(audio_bytes)
            return
        
        # Send in chunks with pacing
        pos = 0
        chunk_num = 0
        while pos < len(audio_bytes):
            if self.session.closed:
                break
            
            end = min(pos + self.AUDIO_CHUNK_SIZE, len(audio_bytes))
            chunk = audio_bytes[pos:end]
            
            self.logger.debug(f"[AUDIO] Sending chunk {chunk_num}: {len(chunk)} bytes")
            await self.session.send_audio(chunk)
            self._bytes_sent += len(chunk)
            
            pos = end
            chunk_num += 1
            if pos < len(audio_bytes):
                await asyncio.sleep(0.010)  # 10ms pacing between chunks

    async def _receive_loop(self):
        """Receive and process frames from Pipecat"""
        self.logger.info("[RECV] Receive loop started")
        try:
            while True:
                if self.session.disconnecting or self.session.closed:
                    return
                
                message = await self.ws.recv()
                self._messages_received += 1
                
                msg_type = type(message).__name__
                is_binary = isinstance(message, bytes)
                msg_len = len(message) if isinstance(message, (bytes, str)) else 0
                
                if self._messages_received <= 50 or self._messages_received % 50 == 0:
                    if is_binary:
                        self.logger.info(f"[RECV] Raw #{self._messages_received}: BINARY {msg_len} bytes, first 20: {message[:20].hex() if msg_len > 0 else 'empty'}")
                    else:
                        self.logger.info(f"[RECV] Raw #{self._messages_received}: TEXT {msg_len} chars")
                
                frame = await self.serializer.deserialize(message)
                
                frame_type = type(frame).__name__
                frame_attrs = [a for a in dir(frame) if not a.startswith('_')]
                has_audio_attr = hasattr(frame, 'audio')
                audio_val = getattr(frame, 'audio', None)
                audio_len = len(audio_val) if audio_val else 0
                
                if self._messages_received <= 50 or self._messages_received % 50 == 0:
                    self.logger.info(f"[RECV] Frame #{self._messages_received}: {frame_type}, has_audio={has_audio_attr}, audio_len={audio_len}")
                    if has_audio_attr and audio_len > 0:
                        self.logger.info(f"[RECV] AUDIO FOUND! {audio_len} bytes in {frame_type}")
                
                if isinstance(frame, EndFrame):
                    self.logger.info("[RECV] Received EndFrame, disconnecting")
                    await self._flush_remaining_audio()
                    await self.session.send_disconnect('completed', '', {})
                    return
                
                elif isinstance(frame, TransportMessageFrame):
                    await self._handle_transport_message(frame)
                
                elif has_audio_attr and audio_val and audio_len > 0:
                    self._audio_frames_received += 1
                    sr = getattr(frame, 'sample_rate', self.PIPECAT_SAMPLE_RATE)
                    nc = getattr(frame, 'num_channels', 1)
                    self.logger.info(f"[AUDIO-IN] Generic frame #{self._audio_frames_received}: {frame_type}, {audio_len} bytes, {sr}Hz, {nc}ch")
                    if not self.session.disconnecting and not self.session.closed:
                        await self._process_audio_frame(frame)
                
                elif isinstance(frame, (TTSAudioRawFrame, OutputAudioRawFrame, AudioRawFrame)):
                    self._audio_frames_received += 1
                    audio_data = getattr(frame, 'audio', b'')
                    audio_len = len(audio_data) if audio_data else 0
                    sr = getattr(frame, 'sample_rate', self.PIPECAT_SAMPLE_RATE)
                    self.logger.info(f"[AUDIO-IN] Typed frame #{self._audio_frames_received}: {frame_type}, {audio_len} bytes, {sr}Hz")
                    if audio_len > 0 and not self.session.disconnecting and not self.session.closed:
                        await self._process_audio_frame(frame)

        except websockets.exceptions.ConnectionClosed:
            self.logger.info("[RECV] Pipecat WebSocket closed")
        except Exception as e:
            self.logger.error(f"[RECV] Receive loop error: {e}", exc_info=True)
            await self.session.send_disconnect('error', 'Bot service error', {})

    async def _handle_transport_message(self, frame: TransportMessageFrame):
        """Handle transport messages (transcripts, etc.)"""
        msg_type = frame.message.get('type')
        msg_data = frame.message.get('data', {})
        
        # Log all message types for debugging
        self.logger.debug(f"[MSG] Transport message: {msg_type}")
        
        if msg_type == 'user-transcription':
            text = msg_data.get('text', '')
            is_final = msg_data.get('final', False)
            if text:
                await self.session.on_pipecat_transcript(text, is_final, 'user')
        
        elif msg_type == 'bot-transcription':
            text = msg_data.get('text', '')
            if text:
                await self.session.on_pipecat_transcript(text, True, 'agent')
        
        elif msg_type == 'bot-started-speaking':
            await self.session.on_pipecat_bot_started_speaking()
        
        elif msg_type == 'bot-stopped-speaking':
            await self.session.on_pipecat_bot_stopped_speaking()
        
        elif msg_type == 'bot-tts-audio':
            audio_b64 = msg_data.get('audio')
            if audio_b64 and not self.session.disconnecting:
                try:
                    pcm_data = base64.b64decode(audio_b64)
                    sample_rate = msg_data.get('sample_rate', self.PIPECAT_SAMPLE_RATE)
                    num_channels = msg_data.get('num_channels', 1)
                    self.logger.info(f"[AUDIO-IN] bot-tts-audio: {len(pcm_data)} bytes, {sample_rate}Hz, {num_channels}ch")
                    await self._process_and_buffer_audio(pcm_data, sample_rate, num_channels)
                except Exception as e:
                    self.logger.error(f"[AUDIO-IN] Error processing bot-tts-audio: {e}")

    async def _process_audio_frame(self, frame):
        """Process audio frames from Pipecat"""
        pcm_data = frame.audio
        sample_rate = getattr(frame, 'sample_rate', self.PIPECAT_SAMPLE_RATE)
        num_channels = getattr(frame, 'num_channels', 1)
        
        await self._process_and_buffer_audio(pcm_data, sample_rate, num_channels)

    async def _process_and_buffer_audio(self, pcm_data: bytes, sample_rate: int, num_channels: int):
        """
        Process audio with EXACT 20ms frame boundaries
        
        This matches TypeScript's TrackSubscribed handler:
        1. Mix to mono if needed
        2. Resample to 8kHz
        3. Append to buffer
        4. Extract EXACT 160-sample frames
        5. Convert each to PCMU
        6. Buffer for sending
        """
        try:
            input_len = len(pcm_data)
            
            # Step 1: Mix to mono if needed
            if num_channels > 1:
                pcm_data = self._mix_to_mono(pcm_data, num_channels)
            
            # Step 2: Resample to 8kHz
            if sample_rate != self.GENESYS_SAMPLE_RATE:
                pcm_data = self._resample(pcm_data, sample_rate, self.GENESYS_SAMPLE_RATE)
            
            resampled_len = len(pcm_data)
            
            async with self._buffer_lock:
                # Step 3: Append to PCM16 buffer
                self._pcm16_buffer.extend(pcm_data)
                
                frames_created = 0
                
                # Step 4: Extract complete 20ms frames (160 samples = 320 bytes PCM16)
                while len(self._pcm16_buffer) >= self.GENESYS_BYTES_PER_FRAME_PCM16:
                    # Extract exactly one 20ms frame
                    frame_pcm16 = bytes(self._pcm16_buffer[:self.GENESYS_BYTES_PER_FRAME_PCM16])
                    del self._pcm16_buffer[:self.GENESYS_BYTES_PER_FRAME_PCM16]
                    
                    # Step 5: Convert to PCMU (160 bytes)
                    frame_pcmu = audioop.lin2ulaw(frame_pcm16, 2)  # 2 = sample width
                    
                    # Verify frame size (CRITICAL!)
                    if len(frame_pcmu) != self.GENESYS_BYTES_PER_FRAME_PCMU:
                        self.logger.warning(f"[AUDIO] Bad frame size: {len(frame_pcmu)} (expected 160)")
                        continue
                    
                    # Step 6: Add to output buffer
                    self._pcmu_frames.append(frame_pcmu)
                    self._pcmu_total_bytes += len(frame_pcmu)
                    self._frames_generated += 1
                    frames_created += 1
                
                buffer_size = self._pcmu_total_bytes
                should_emergency_flush = buffer_size >= self.MAX_AUDIO_BUFFER_SIZE
            
            # Log processing stats periodically
            if frames_created > 0:
                self.logger.info(
                    f"[AUDIO] Processed: {input_len}b @ {sample_rate}Hz -> {resampled_len}b @ 8kHz -> "
                    f"{frames_created} frames, total={self._frames_generated}, buffer={buffer_size}b"
                )
            
            # Emergency flush outside lock
            if should_emergency_flush:
                self.logger.warning("[AUDIO] Buffer full, emergency flush")
                await self._flush_audio_buffer()
            
        except Exception as e:
            self.logger.error(f"[AUDIO] Processing error: {e}", exc_info=True)

    async def _flush_remaining_audio(self):
        """Flush remaining audio on disconnect"""
        async with self._buffer_lock:
            # Process remaining complete frames
            while len(self._pcm16_buffer) >= self.GENESYS_BYTES_PER_FRAME_PCM16:
                frame_pcm16 = bytes(self._pcm16_buffer[:self.GENESYS_BYTES_PER_FRAME_PCM16])
                del self._pcm16_buffer[:self.GENESYS_BYTES_PER_FRAME_PCM16]
                frame_pcmu = audioop.lin2ulaw(frame_pcm16, 2)
                if len(frame_pcmu) == self.GENESYS_BYTES_PER_FRAME_PCMU:
                    self._pcmu_frames.append(frame_pcmu)
                    self._pcmu_total_bytes += len(frame_pcmu)
        
        # Final flush
        await self._flush_audio_buffer()

    def _mix_to_mono(self, pcm_data: bytes, num_channels: int) -> bytes:
        """Mix multi-channel audio to mono"""
        try:
            return audioop.tomono(pcm_data, 2, 1.0 / num_channels, 1.0 / num_channels)
        except Exception:
            # Manual fallback
            samples_per_channel = len(pcm_data) // (num_channels * 2)
            mono = bytearray()
            for i in range(samples_per_channel):
                offset = i * num_channels * 2
                total = 0
                for ch in range(num_channels):
                    sample = struct.unpack_from('<h', pcm_data, offset + ch * 2)[0]
                    total += sample
                avg = total // num_channels
                avg = max(-32768, min(32767, avg))
                mono.extend(struct.pack('<h', avg))
            return bytes(mono)

    def _resample(self, pcm_data: bytes, from_rate: int, to_rate: int) -> bytes:
        """Resample audio using audioop"""
        if from_rate == to_rate:
            return pcm_data
        try:
            resampled, _ = audioop.ratecv(pcm_data, 2, 1, from_rate, to_rate, None)
            return resampled
        except Exception as e:
            self.logger.error(f"[AUDIO] Resample error: {e}")
            return pcm_data

    async def send_user_audio(self, g711_bytes: bytes):
        """
        Send user audio (from Genesys) to Pipecat
        Matches TypeScript sendUserAudio
        """
        if not self.ws or self.ws.closed:
            self.logger.warning("[AUDIO-IN] Cannot send user audio: WebSocket not connected")
            return
        
        try:
            # Convert PCMU to PCM16
            pcm16_8k = audioop.ulaw2lin(g711_bytes, 2)
            
            # Resample 8kHz -> 16kHz for Pipecat
            pcm16_16k, _ = audioop.ratecv(pcm16_8k, 2, 1, self.GENESYS_SAMPLE_RATE, 16000, None)
            
            # Pipecat's ProtobufFrameSerializer only serializes OutputAudioRawFrame for audio
            # (InputAudioRawFrame is for deserialization/receiving only)
            frame = OutputAudioRawFrame(
                audio=pcm16_16k,
                sample_rate=16000,
                num_channels=1
            )
            serialized = await self.serializer.serialize(frame)
            
            if serialized:
                await self.ws.send(serialized)
                self.logger.debug(f"[AUDIO-IN] Sent {len(pcm16_16k)} bytes to Pipecat")
            else:
                self.logger.warning("[AUDIO-IN] Failed to serialize audio frame")
                
        except Exception as e:
            self.logger.error(f"[AUDIO-IN] Error sending user audio: {e}")

    async def stop(self):
        """Stop the service"""
        self.logger.info("Stopping Pipecat service...")
        
        if self._audio_send_task:
            self._audio_send_task.cancel()
            try:
                await self._audio_send_task
            except asyncio.CancelledError:
                pass
        
        if self.receive_task:
            self.receive_task.cancel()
            try:
                await self.receive_task
            except asyncio.CancelledError:
                pass
        
        if self.ws:
            await self.ws.close()
        
        self.connection_state = ConnectionState.DISCONNECTED
        self.logger.info(f"[STATS] Final: {self._frames_generated} frames, {self._bytes_sent} bytes sent, {self._audio_frames_received} audio frames received")

    def is_healthy(self) -> bool:
        return self.connection_state == ConnectionState.CONNECTED and self.ws and not self.ws.closed

    def get_stats(self) -> dict:
        elapsed = time.time() - self._send_start_time if self._send_start_time else 0
        return {
            "connection_state": self.connection_state.value,
            "frames_generated": self._frames_generated,
            "audio_frames_received": self._audio_frames_received,
            "messages_received": self._messages_received,
            "bytes_sent": self._bytes_sent,
            "pcm16_buffer_bytes": len(self._pcm16_buffer),
            "pcmu_buffer_bytes": self._pcmu_total_bytes,
            "rate_bytes_per_sec": self._bytes_sent / elapsed if elapsed > 0 else 0,
        }
