"""
Complete PipecatService with Full Audio Flow Debugging

This matches TypeScript exactly with comprehensive logging
to identify where audio is getting stuck.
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
    TTSAudioRawFrame, InputAudioRawFrame, AudioRawFrame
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
    Pipecat audio service for Genesys 8kHz G.711 µ-law
    """
    
    # Audio constants
    GENESYS_SAMPLE_RATE = 8000
    GENESYS_FRAME_MS = 20
    GENESYS_SAMPLES_PER_FRAME = 160
    GENESYS_BYTES_PER_FRAME_PCMU = 160
    GENESYS_BYTES_PER_FRAME_PCM16 = 320
    
    PIPECAT_SAMPLE_RATE = 8000
    
    # Timing
    AUDIO_SEND_RATE_SEC = 0.100  # 100ms
    MAX_AUDIO_BUFFER_SIZE = 16000
    
    def __init__(self, session):
        self.session = session
        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.serializer = ProtobufFrameSerializer()
        self.receive_task: Optional[asyncio.Task] = None
        self.logger = session.logger
        
        # Connection
        self.connection_state = ConnectionState.DISCONNECTED
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5
        self.reconnect_delay_base = 1.0
        self.reconnect_delay_max = 30.0
        self.connection_timeout = 10.0
        
        # Audio buffers
        self._pcm16_buffer = bytearray()
        self._buffer_lock = asyncio.Lock()
        
        # Audio sender
        self._audio_send_task: Optional[asyncio.Task] = None
        
        # Stats
        self._frames_generated = 0
        self._bytes_sent = 0
        self._audio_frames_received = 0
        self._messages_received = 0
        self._send_start_time: Optional[float] = None
        
        # URL
        self._pipecat_url = "ws://localhost:7860/genesys"
        
        self.logger.info("="*60)
        self.logger.info("[INIT] 🎵 PipecatService initialized (8kHz native)")
        self.logger.info("="*60)

    async def start(self):
        """Start the service"""
        self.logger.info("[START] Starting PipecatService...")
        await self._connect_with_retry()

    async def _connect_with_retry(self):
        """Connect with retry"""
        self.reconnect_attempts = 0
        
        while self.reconnect_attempts < self.max_reconnect_attempts:
            try:
                self.connection_state = ConnectionState.CONNECTING
                self.logger.info(f"[CONN] Connecting to {self._pipecat_url}...")
                
                self.ws = await asyncio.wait_for(
                    websockets.connect(self._pipecat_url),
                    timeout=self.connection_timeout
                )
                
                self.connection_state = ConnectionState.CONNECTED
                self.reconnect_attempts = 0
                self.logger.info("[CONN] ✅ Connected successfully!")
                
                # Start tasks
                self.receive_task = asyncio.create_task(self._receive_loop())
                self._start_audio_sender()
                return
                
            except (asyncio.TimeoutError, Exception) as e:
                self.reconnect_attempts += 1
                self.logger.error(f"[CONN] ❌ Failed (attempt {self.reconnect_attempts}): {e}")
                
                if self.reconnect_attempts < self.max_reconnect_attempts:
                    delay = min(
                        self.reconnect_delay_base * (2 ** self.reconnect_attempts),
                        self.reconnect_delay_max
                    )
                    await asyncio.sleep(delay)
        
        self.connection_state = ConnectionState.FAILED
        self.logger.error("[CONN] ❌ All connection attempts failed")
        await self.session.send_disconnect('error', 'Failed to connect to bot service', {})

    def _start_audio_sender(self):
        """Start audio sender"""
        if self._audio_send_task is None or self._audio_send_task.done():
            self._audio_send_task = asyncio.create_task(self._audio_send_loop())
            self._send_start_time = time.time()
            self.logger.info("[AUDIO] 🔊 Audio sender started (100ms interval)")

    async def _audio_send_loop(self):
        """Send audio every 100ms"""
        self.logger.info("[AUDIO] Audio send loop running...")
        try:
            loop_count = 0
            while True:
                await asyncio.sleep(self.AUDIO_SEND_RATE_SEC)
                loop_count += 1
                
                if self.session.disconnecting or self.session.closed:
                    self.logger.info("[AUDIO] Session closing, stopping sender")
                    break
                
                # Just log every 10 loops to confirm it's running
                if loop_count % 10 == 0:
                    self.logger.debug(f"[AUDIO] Send loop tick {loop_count}, buffer: {len(self._pcm16_buffer)} bytes")
                
        except asyncio.CancelledError:
            self.logger.info("[AUDIO] Sender cancelled")
        except Exception as e:
            self.logger.error(f"[AUDIO] ❌ Send loop error: {e}")

    async def _receive_loop(self):
        """Receive frames from Pipecat"""
        self.logger.info("[RECV] 🎧 Receive loop started")
        
        try:
            while True:
                if self.session.disconnecting or self.session.closed:
                    self.logger.info("[RECV] Session closed, exiting")
                    return
                
                # Receive message
                message = await self.ws.recv()
                self._messages_received += 1
                
                # Deserialize
                frame = await self.serializer.deserialize(message)
                frame_type = type(frame).__name__
                
                # Log first 10 messages and every 100th
                if self._messages_received <= 10 or self._messages_received % 100 == 0:
                    self.logger.info(f"[RECV] #{self._messages_received}: {frame_type}")
                
                # Handle frame types
                if isinstance(frame, EndFrame):
                    self.logger.info("[RECV] 🛑 EndFrame received")
                    await self._flush_remaining_audio()
                    await self.session.send_disconnect('completed', '', {})
                    return
                
                elif isinstance(frame, TransportMessageFrame):
                    await self._handle_transport_message(frame)
                
                # Check for audio in frame
                elif hasattr(frame, 'audio'):
                    audio_data = getattr(frame, 'audio', None)
                    if audio_data and len(audio_data) > 0:
                        self._audio_frames_received += 1
                        sr = getattr(frame, 'sample_rate', self.PIPECAT_SAMPLE_RATE)
                        nc = getattr(frame, 'num_channels', 1)
                        
                        self.logger.info(
                            f"[AUDIO-IN] 🎤 Frame #{self._audio_frames_received}: "
                            f"{frame_type}, {len(audio_data)} bytes, {sr}Hz, {nc}ch"
                        )
                        
                        if not self.session.disconnecting and not self.session.closed:
                            await self._process_audio_frame(audio_data, sr, nc)

        except websockets.exceptions.ConnectionClosed:
            self.logger.info("[RECV] WebSocket closed")
        except Exception as e:
            self.logger.error(f"[RECV] ❌ Error: {e}", exc_info=True)
            await self.session.send_disconnect('error', 'Bot service error', {})

    async def _handle_transport_message(self, frame: TransportMessageFrame):
        """Handle transport messages"""
        msg_type = frame.message.get('type')
        msg_data = frame.message.get('data', {})
        
        self.logger.debug(f"[MSG] Transport: {msg_type}")
        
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
                    sr = msg_data.get('sample_rate', self.PIPECAT_SAMPLE_RATE)
                    nc = msg_data.get('num_channels', 1)
                    
                    self._audio_frames_received += 1
                    self.logger.info(
                        f"[AUDIO-IN] 🎤 bot-tts-audio #{self._audio_frames_received}: "
                        f"{len(pcm_data)} bytes, {sr}Hz, {nc}ch"
                    )
                    
                    await self._process_audio_frame(pcm_data, sr, nc)
                except Exception as e:
                    self.logger.error(f"[AUDIO-IN] ❌ bot-tts-audio error: {e}")

    async def _process_audio_frame(self, pcm_data: bytes, sample_rate: int, num_channels: int):
        """Process audio frame"""
        await self._process_and_buffer_audio(pcm_data, sample_rate, num_channels)

    async def _process_and_buffer_audio(self, pcm_data: bytes, sample_rate: int, num_channels: int):
        """
        Process audio with frame boundaries and send immediately to Genesys
        """
        try:
            input_len = len(pcm_data)
            self.logger.info(f"[PROCESS] 🔄 Processing {input_len} bytes @ {sample_rate}Hz, {num_channels}ch")
            
            # Mix to mono
            if num_channels > 1:
                self.logger.debug(f"[PROCESS] Mixing {num_channels} channels to mono")
                pcm_data = self._mix_to_mono(pcm_data, num_channels)
            
            # Resample if needed
            if sample_rate != self.GENESYS_SAMPLE_RATE:
                self.logger.warning(f"[PROCESS] ⚠️ Resampling from {sample_rate}Hz to 8kHz")
                pcm_data = self._resample(pcm_data, sample_rate, self.GENESYS_SAMPLE_RATE)
            
            pcm_len = len(pcm_data)
            self.logger.debug(f"[PROCESS] After processing: {pcm_len} bytes PCM16")
            
            # Append to buffer
            async with self._buffer_lock:
                self._pcm16_buffer.extend(pcm_data)
                buffer_len = len(self._pcm16_buffer)
            
            self.logger.debug(f"[BUFFER] Buffer now has {buffer_len} bytes")
            
            # Extract and send frames
            frames_sent = 0
            while True:
                async with self._buffer_lock:
                    if len(self._pcm16_buffer) < self.GENESYS_BYTES_PER_FRAME_PCM16:
                        break
                    
                    # Extract one frame
                    frame_pcm16 = bytes(self._pcm16_buffer[:self.GENESYS_BYTES_PER_FRAME_PCM16])
                    del self._pcm16_buffer[:self.GENESYS_BYTES_PER_FRAME_PCM16]
                
                # Convert to PCMU
                frame_pcmu = audioop.lin2ulaw(frame_pcm16, 2)
                
                if len(frame_pcmu) != self.GENESYS_BYTES_PER_FRAME_PCMU:
                    self.logger.error(f"[FRAME] ❌ Bad frame size: {len(frame_pcmu)} (expected 160)")
                    continue
                
                # Send immediately to Genesys via session
                self.logger.debug(f"[SEND] 📤 Sending 160-byte PCMU frame to Genesys")
                self.session.send_audio(frame_pcmu)
                
                self._frames_generated += 1
                self._bytes_sent += len(frame_pcmu)
                frames_sent += 1
            
            if frames_sent > 0:
                self.logger.info(
                    f"[SENT] ✅ Sent {frames_sent} frames (160 bytes each) to Genesys. "
                    f"Total frames: {self._frames_generated}"
                )
            
        except Exception as e:
            self.logger.error(f"[PROCESS] ❌ Error: {e}", exc_info=True)

    async def _flush_remaining_audio(self):
        """Flush remaining audio"""
        self.logger.info("[FLUSH] 🔚 Flushing remaining audio")
        
        async with self._buffer_lock:
            while len(self._pcm16_buffer) >= self.GENESYS_BYTES_PER_FRAME_PCM16:
                frame_pcm16 = bytes(self._pcm16_buffer[:self.GENESYS_BYTES_PER_FRAME_PCM16])
                del self._pcm16_buffer[:self.GENESYS_BYTES_PER_FRAME_PCM16]
                frame_pcmu = audioop.lin2ulaw(frame_pcm16, 2)
                if len(frame_pcmu) == self.GENESYS_BYTES_PER_FRAME_PCMU:
                    self.session.send_audio(frame_pcmu)
                    self._frames_generated += 1

    def _mix_to_mono(self, pcm_data: bytes, num_channels: int) -> bytes:
        """Mix to mono"""
        try:
            return audioop.tomono(pcm_data, 2, 1.0 / num_channels, 1.0 / num_channels)
        except Exception:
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
        """Resample audio"""
        if from_rate == to_rate:
            return pcm_data
        try:
            resampled, _ = audioop.ratecv(pcm_data, 2, 1, from_rate, to_rate, None)
            return resampled
        except Exception as e:
            self.logger.error(f"[RESAMPLE] ❌ Error: {e}")
            return pcm_data

    async def send_user_audio(self, g711_bytes: bytes):
        """Send user audio to Pipecat"""
        if not self.ws or self.ws.closed:
            self.logger.warning("[USER-AUDIO] Cannot send: WebSocket not connected")
            return
        
        try:
            # Convert PCMU to PCM16
            pcm16_8k = audioop.ulaw2lin(g711_bytes, 2)
            
            # Send to Pipecat at 8kHz
            frame = OutputAudioRawFrame(
                audio=pcm16_8k,
                sample_rate=self.GENESYS_SAMPLE_RATE,
                num_channels=1
            )
            serialized = await self.serializer.serialize(frame)
            
            if serialized:
                await self.ws.send(serialized)
                self.logger.debug(f"[USER-AUDIO] 📥 Sent {len(pcm16_8k)} bytes to Pipecat")
            
        except Exception as e:
            self.logger.error(f"[USER-AUDIO] ❌ Error: {e}")

    async def stop(self):
        """Stop the service"""
        self.logger.info("[STOP] 🛑 Stopping...")
        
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
        
        self.logger.info("="*60)
        self.logger.info(
            f"[STATS] Final: {self._frames_generated} frames generated, "
            f"{self._bytes_sent} bytes sent, "
            f"{self._audio_frames_received} audio frames received"
        )
        self.logger.info("="*60)

    def is_healthy(self) -> bool:
        return (self.connection_state == ConnectionState.CONNECTED and 
                self.ws and not self.ws.closed)

    def get_stats(self) -> dict:
        elapsed = time.time() - self._send_start_time if self._send_start_time else 0
        return {
            "connection_state": self.connection_state.value,
            "frames_generated": self._frames_generated,
            "audio_frames_received": self._audio_frames_received,
            "messages_received": self._messages_received,
            "bytes_sent": self._bytes_sent,
            "pcm16_buffer_bytes": len(self._pcm16_buffer),
            "rate_bytes_per_sec": self._bytes_sent / elapsed if elapsed > 0 else 0,
        }