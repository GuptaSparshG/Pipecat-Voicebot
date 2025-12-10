import asyncio
import audioop
import base64
import websockets
import time
from enum import Enum
from typing import Optional
from pipecat.frames.frames import (
    OutputAudioRawFrame, EndFrame, TransportMessageFrame, 
    TTSAudioRawFrame, InputAudioRawFrame
)
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from ..config import get_config

class ConnectionState(Enum):
    """Connection state enumeration"""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    FAILED = "failed"


class PipecatService:
    def __init__(self, session):
        self.session = session
        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.serializer = ProtobufFrameSerializer()
        self.receive_task: Optional[asyncio.Task] = None
        self.logger = session.logger
        
        # Load configuration
        config = get_config()
        self._pipecat_url = config.pipecat.url
        self._genesys_sample_rate = config.genesys.sample_rate
        self._pipecat_sample_rate = config.pipecat.sample_rate
        self._channels = config.genesys.channels
        self._sample_width = config.genesys.sample_width
        
        # Connection management
        self.connection_state = ConnectionState.DISCONNECTED
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = config.pipecat.reconnect_attempts
        self.reconnect_delay_base = config.pipecat.reconnect_delay_base
        self.reconnect_delay_max = config.pipecat.reconnect_delay_max
        self.connection_timeout = config.pipecat.connection_timeout
        
        # ✅ MATCHING TYPESCRIPT EXACTLY
        # TypeScript: audioSendRate = 100ms, audioChunkSize = 1600 bytes (200ms)
        self.audio_buffer = []  # List of byte chunks
        self.audio_buffer_size = 0
        self.audio_send_task = None
        
        # ✅ CRITICAL: Match TypeScript timing exactly
        self.audio_send_rate = 0.100  # 100ms - sends every 100ms
        self.audio_chunk_size = 1600  # 200ms at 8kHz = 1600 bytes
        self.max_audio_buffer_size = 16000  # 2 seconds max
        
        # Statistics
        self.total_bytes_sent = 0
        self.send_start_time = None
        self.successful_sends = 0

    async def start(self):
        """Start the Pipecat service with retry logic"""
        await self._connect_with_retry()

    async def _connect_with_retry(self):
        """Connect to Pipecat with exponential backoff retry logic"""
        self.reconnect_attempts = 0
        
        while self.reconnect_attempts < self.max_reconnect_attempts:
            try:
                self.connection_state = ConnectionState.CONNECTING if self.reconnect_attempts == 0 else ConnectionState.RECONNECTING
                
                self.logger.info(
                    f"Connecting to Pipecat at {self._pipecat_url} "
                    f"(attempt {self.reconnect_attempts + 1}/{self.max_reconnect_attempts})"
                )
                
                self.ws = await asyncio.wait_for(
                    websockets.connect(self._pipecat_url),
                    timeout=self.connection_timeout
                )
                
                self.connection_state = ConnectionState.CONNECTED
                self.reconnect_attempts = 0
                self.logger.info("Successfully connected to Pipecat WebSocket server.")
                
                # Start receive loop and audio sender
                self.receive_task = asyncio.create_task(self._receive_loop())
                self._start_audio_sender()
                return
                
            except asyncio.TimeoutError:
                self.reconnect_attempts += 1
                self.logger.warning(
                    f"Connection timeout (attempt {self.reconnect_attempts}/{self.max_reconnect_attempts})"
                )
                
            except Exception as e:
                self.reconnect_attempts += 1
                self.logger.error(
                    f"Failed to connect to Pipecat (attempt {self.reconnect_attempts}/{self.max_reconnect_attempts}): {e}"
                )
            
            if self.reconnect_attempts < self.max_reconnect_attempts:
                delay = min(
                    self.reconnect_delay_base * (2 ** (self.reconnect_attempts - 1)),
                    self.reconnect_delay_max
                )
                self.logger.info(f"Retrying in {delay:.1f} seconds...")
                await asyncio.sleep(delay)
        
        self.connection_state = ConnectionState.FAILED
        self.logger.error(f"Failed to connect to Pipecat after {self.max_reconnect_attempts} attempts")
        await self.session.send_disconnect('error', 'Failed to connect to bot service', {})

    def _start_audio_sender(self):
        """Start periodic audio sender task"""
        if self.audio_send_task is None or self.audio_send_task.done():
            self.audio_send_task = asyncio.create_task(self._audio_send_loop())
            self.send_start_time = time.time()

    async def _audio_send_loop(self):
        """
        ✅ MATCHES TYPESCRIPT flushAudioBuffer() EXACTLY
        Sends every 100ms, combining buffered audio into chunks
        """
        try:
            while True:
                await asyncio.sleep(self.audio_send_rate)
                
                if self.session.disconnecting or self.session.closed:
                    break
                
                await self._flush_audio_buffer()
                        
        except asyncio.CancelledError:
            self.logger.info("Audio sender task cancelled")
        except Exception as e:
            self.logger.error(f"Error in audio send loop: {e}")

    async def _flush_audio_buffer(self):
        """
        ✅ MATCHES TYPESCRIPT flushAudioBuffer() logic
        """
        if len(self.audio_buffer) == 0 or self.session.closed:
            return
        
        # Combine all buffered chunks
        total_size = self.audio_buffer_size
        combined = bytearray(total_size)
        
        offset = 0
        for buf in self.audio_buffer:
            combined[offset:offset + len(buf)] = buf
            offset += len(buf)
        
        # Clear buffer
        self.audio_buffer = []
        self.audio_buffer_size = 0
        
        # Send in chunks
        await self._send_audio_chunked(bytes(combined))

    async def _send_audio_chunked(self, audio_bytes: bytes):
        """
        ✅ MATCHES TYPESCRIPT sendAudioChunked() logic
        Send audio in chunks with smooth pacing
        """
        if len(audio_bytes) <= self.audio_chunk_size:
            self.logger.debug(f"✅ Sending {len(audio_bytes)} bytes")
            await self.session.send_audio(audio_bytes)
            self.total_bytes_sent += len(audio_bytes)
            self.successful_sends += 1
            return
        
        # Send in chunks with 10ms pacing between them
        pos = 0
        while pos < len(audio_bytes):
            if self.session.closed:
                break
                
            end = min(pos + self.audio_chunk_size, len(audio_bytes))
            chunk = audio_bytes[pos:end]
            
            self.logger.debug(f"✅ Sending chunk {len(chunk)} bytes")
            await self.session.send_audio(chunk)
            self.total_bytes_sent += len(chunk)
            self.successful_sends += 1
            
            pos = end
            
            # 10ms delay between chunks for smooth pacing
            if pos < len(audio_bytes):
                await asyncio.sleep(0.010)
        
        # Log stats periodically
        if self.successful_sends % 50 == 0:
            elapsed = time.time() - self.send_start_time
            rate = self.total_bytes_sent / elapsed if elapsed > 0 else 0
            self.logger.info(
                f"📊 Audio: {self.successful_sends} chunks, "
                f"{self.total_bytes_sent} bytes, "
                f"{rate:.0f} bytes/sec"
            )

    async def _receive_loop(self):
        """Receive frames from Pipecat and forward audio to Genesys."""
        try:
            while True:
                if self.session.disconnecting or self.session.closed:
                    self.logger.info("Session closed; exiting receive loop.")
                    return
                    
                message = await self.ws.recv()
                frame = await self.serializer.deserialize(message)
                
                if isinstance(frame, EndFrame):
                    self.logger.info("Received EndFrame from Pipecat; disconnecting.")
                    await self._flush_remaining_audio()
                    await self.session.send_disconnect('completed', '', {})
                    return
                
                elif isinstance(frame, TransportMessageFrame):
                    msg_type = frame.message.get('type')
                    msg_data = frame.message.get('data', {})
                    
                    # Handle transcripts
                    if msg_type == 'user-transcription':
                        text = msg_data.get('text', '')
                        is_final = msg_data.get('final', False)
                        if text:
                            await self.session.on_pipecat_transcript(text, is_final, 'user')
                    
                    elif msg_type == 'bot-transcription':
                        text = msg_data.get('text', '')
                        if text:
                            await self.session.on_pipecat_transcript(text, True, 'agent')
                    
                    # Handle bot speaking state
                    elif msg_type == 'bot-started-speaking':
                        await self.session.on_pipecat_bot_started_speaking()
                    
                    elif msg_type == 'bot-stopped-speaking':
                        await self.session.on_pipecat_bot_stopped_speaking()
                    
                    # Handle audio from bot
                    elif msg_type == 'bot-tts-audio':
                        if self.session.disconnecting or self.session.closed:
                            continue
                            
                        audio_b64 = msg_data.get('audio')
                        if not audio_b64:
                            continue
                        try:
                            pcm_pipecat = base64.b64decode(audio_b64)
                            sample_rate = msg_data.get('sample_rate', self._pipecat_sample_rate)
                            num_channels = msg_data.get('num_channels', self._channels)
                            
                            await self._process_and_buffer_audio(pcm_pipecat, sample_rate, num_channels)
                        except Exception as e:
                            self.logger.error(f"Error processing bot-tts-audio: {e}")
                
                elif isinstance(frame, (TTSAudioRawFrame, OutputAudioRawFrame, InputAudioRawFrame)):
                    if self.session.disconnecting or self.session.closed:
                        continue
                        
                    pcm_pipecat = frame.audio
                    sample_rate = frame.sample_rate or self._pipecat_sample_rate
                    num_channels = getattr(frame, 'num_channels', self._channels)
                    
                    try:
                        await self._process_and_buffer_audio(pcm_pipecat, sample_rate, num_channels)
                    except Exception as e:
                        self.logger.error(f"Error processing audio frame: {e}")
                
        except websockets.exceptions.ConnectionClosed:
            self.logger.info("Pipecat WebSocket closed.")
        except Exception as e:
            self.logger.error(f"Error in Pipecat receive loop: {e}")
            await self.session.send_disconnect('error', 'Bot service error', {})

    async def _process_and_buffer_audio(self, pcm_data: bytes, sample_rate: int, num_channels: int):
        """
        ✅ MATCHES TYPESCRIPT sendAudio() logic
        Buffer audio frames, flush when buffer gets too large
        """
        try:
            # Mix to mono if needed
            if num_channels > 1:
                pcm_data = await self._mix_to_mono(pcm_data, num_channels)
            
            # Resample to Genesys rate (8kHz)
            if sample_rate != self._genesys_sample_rate:
                pcm_data = await self._resample_audio(pcm_data, sample_rate, self._genesys_sample_rate)
            
            # Convert to G.711 µ-law
            g711_bytes = audioop.lin2ulaw(pcm_data, self._sample_width)
            
            # ✅ Add to buffer list (matches TypeScript)
            self.audio_buffer.append(g711_bytes)
            self.audio_buffer_size += len(g711_bytes)
            
            # ✅ Emergency flush if buffer too large (matches TypeScript)
            if self.audio_buffer_size >= self.max_audio_buffer_size:
                self.logger.warning(f"⚠️ Buffer full ({self.audio_buffer_size} bytes), emergency flush")
                await self._flush_audio_buffer()
            
        except Exception as e:
            self.logger.error(f"Error processing audio: {e}", exc_info=True)

    async def _flush_remaining_audio(self):
        """Flush any remaining audio in buffer on disconnect"""
        self.logger.info(f"Flushing {self.audio_buffer_size} remaining bytes")
        
        if self.audio_buffer_size > 0:
            await self._flush_audio_buffer()

    async def _mix_to_mono(self, pcm_multi: bytes, num_channels: int) -> bytes:
        """Mix multi-channel audio to mono."""
        try:
            samples_per_channel = len(pcm_multi) // (num_channels * self._sample_width)
            pcm_mono = bytearray()
            
            for i in range(samples_per_channel):
                offset = i * num_channels * self._sample_width
                samples = []
                
                for j in range(num_channels):
                    sample_offset = offset + j * self._sample_width
                    sample_bytes = pcm_multi[sample_offset:sample_offset + self._sample_width]
                    sample = int.from_bytes(sample_bytes, 'little', signed=True)
                    samples.append(sample)
                
                avg_sample = sum(samples) // num_channels
                avg_sample = max(-32768, min(32767, avg_sample))
                pcm_mono.extend(avg_sample.to_bytes(self._sample_width, 'little', signed=True))
            
            return bytes(pcm_mono)
        except Exception as e:
            self.logger.error(f"Mono mix error: {e}")
            return pcm_multi

    async def send_user_audio(self, g711_bytes: bytes):
        """Send user audio to Pipecat."""
        if not self.ws:
            self.logger.warning("Pipecat not connected.")
            return
        try:
            pcm_genesys = audioop.ulaw2lin(g711_bytes, self._sample_width)
            
            if self._genesys_sample_rate != self._pipecat_sample_rate:
                pcm_pipecat = await self._resample_audio(pcm_genesys, self._genesys_sample_rate, self._pipecat_sample_rate)
            else:
                pcm_pipecat = pcm_genesys
            
            frame = OutputAudioRawFrame(
                audio=pcm_pipecat,
                sample_rate=self._pipecat_sample_rate,
                num_channels=self._channels
            )
            serialized = await self.serializer.serialize(frame)
            await self.ws.send(serialized)
        except Exception as e:
            self.logger.error(f"Error sending audio to Pipecat: {e}")

    async def _resample_audio(self, pcm_in: bytes, input_rate: int, output_rate: int) -> bytes:
        """Resample audio using audioop."""
        if input_rate == output_rate:
            return pcm_in
        
        try:
            resampled, _ = audioop.ratecv(pcm_in, self._sample_width, 1, input_rate, output_rate, None)
            return resampled
        except Exception as e:
            self.logger.error(f"Resampling error ({input_rate}Hz -> {output_rate}Hz): {e}")
            return pcm_in

    def is_healthy(self) -> bool:
        """Check if the service is healthy"""
        return (self.connection_state == ConnectionState.CONNECTED and 
                self.ws is not None and 
                not self.ws.closed)
    
    def get_stats(self) -> dict:
        """Get service statistics"""
        elapsed = time.time() - self.send_start_time if self.send_start_time else 0
        return {
            "connection_state": self.connection_state.value,
            "total_bytes_sent": self.total_bytes_sent,
            "successful_sends": self.successful_sends,
            "buffer_size": self.audio_buffer_size,
            "send_interval_ms": self.audio_send_rate * 1000,
            "uptime_seconds": elapsed,
            "bytes_per_second": self.total_bytes_sent / elapsed if elapsed > 0 else 0,
        }

    async def stop(self):
        """Stop the Pipecat service and cleanup."""
        self.logger.info("Stopping Pipecat service...")
        self.connection_state = ConnectionState.DISCONNECTED
        
        if self.audio_send_task:
            self.audio_send_task.cancel()
            try:
                await self.audio_send_task
            except asyncio.CancelledError:
                pass
        
        if self.audio_buffer_size > 0:
            try:
                await self._flush_remaining_audio()
            except Exception as e:
                self.logger.error(f"Error flushing audio buffer: {e}")
        
        if self.receive_task:
            self.receive_task.cancel()
            try:
                await self.receive_task
            except asyncio.CancelledError:
                pass
        
        if self.ws:
            try:
                await self.ws.close()
                self.logger.info("Pipecat connection closed.")
            except Exception as e:
                self.logger.error(f"Error closing WebSocket: {e}")