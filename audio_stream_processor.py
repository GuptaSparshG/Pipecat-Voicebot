"""
AudioStreamProcessor — real-time audio streaming to Kafka.

Intercepts InputAudioRawFrame (user audio, 8 kHz from Genesys) and
OutputAudioRawFrame (bot TTS audio, 24 kHz) as they flow through the pipeline
and publishes each chunk to the Kafka audio topic so an admin can listen live.

S3 recording (AudioBufferProcessor) is unaffected — this processor is additive.

Kafka message schema  →  see TranscriptionKafkaProducer.publish_audio()
"""

from pipecat.frames.frames import Frame, InputAudioRawFrame, OutputAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from loguru import logger


class AudioStreamProcessor(FrameProcessor):
    """
    Pipecat FrameProcessor that streams audio chunks to Kafka in real time.

    Place in after_output_processors so it sees both directions:
      • InputAudioRawFrame  (downstream)  — 8 kHz user audio from Genesys
      • OutputAudioRawFrame (downstream)  — 24 kHz bot TTS audio

    Args:
        session_id: broadcast / tracking ID for this call (Kafka partition key)
        producer:   TranscriptionKafkaProducer singleton (already started)
    """

    def __init__(self, session_id: str, producer, **kwargs):
        super().__init__(**kwargs)
        self._session_id = session_id
        self._producer = producer
        self._input_seq = 0   # monotonic counter for user audio chunks
        self._output_seq = 0  # monotonic counter for bot audio chunks

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        # Let the base class handle SystemFrames (auto-forwarded) and
        # internal bookkeeping (EndFrame, etc.)
        await super().process_frame(frame, direction)

        if isinstance(frame, InputAudioRawFrame):
            # Forward first so downstream processors (AudioBufferProcessor, etc.)
            # receive user audio, then capture for Kafka.
            await self.push_frame(frame, direction)
            await self._producer.publish_audio(
                session_id=self._session_id,
                channel="input",
                audio=frame.audio,
                sample_rate=frame.sample_rate,
                num_channels=frame.num_channels,
                sequence=self._input_seq,
            )
            self._input_seq += 1

        elif isinstance(frame, OutputAudioRawFrame):
            # OutputAudioRawFrame is a DataFrame — base class does NOT forward it.
            # Forward first so downstream processors (AudioBufferProcessor, etc.)
            # are not starved, then capture for Kafka.
            await self.push_frame(frame, direction)
            await self._producer.publish_audio(
                session_id=self._session_id,
                channel="output",
                audio=frame.audio,
                sample_rate=frame.sample_rate,
                num_channels=frame.num_channels,
                sequence=self._output_seq,
            )
            self._output_seq += 1

        else:
            # Forward every other non-system frame unchanged.
            await self.push_frame(frame, direction)
