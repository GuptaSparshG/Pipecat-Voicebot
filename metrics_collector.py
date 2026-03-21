"""
Metrics collection helpers for pipecat pipelines.

  MetricsCollector  — FrameProcessor that records TTFB / processing / LLM
                      usage metrics into a TurnTracker.
  wrap_tool         — Wraps an async tool handler to capture tool call data
                      (arguments + result) into a TurnTracker.
"""

from datetime import datetime
from loguru import logger

from pipecat.frames.frames import Frame, MetricsFrame
from pipecat.metrics.metrics import (
    LLMUsageMetricsData,
    ProcessingMetricsData,
    TTFBMetricsData,
    TTSUsageMetricsData,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.llm_service import FunctionCallParams

from metrics_tracker import TurnTracker


def wrap_tool(handler, name: str, tracker: TurnTracker):
    """Wrap an async tool handler to record the call into tracker."""
    async def wrapped(params: FunctionCallParams):
        original_cb = params.result_callback
        start_time = datetime.utcnow()

        async def capturing_cb(result):
            tracker.record_tool_call(name, params.arguments, result, start_time=start_time)
            await original_cb(result)

        params.result_callback = capturing_cb
        await handler(params)

    return wrapped


class MetricsCollector(FrameProcessor):
    """Pipeline processor that records pipecat metrics into a TurnTracker."""

    def __init__(self, turn_tracker: TurnTracker, **kwargs):
        super().__init__(**kwargs)
        self._tracker = turn_tracker

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, MetricsFrame):
            for d in frame.data:
                if isinstance(d, TTFBMetricsData):
                    logger.debug(f"📊 TTFB: {d.processor} = {d.value:.3f}s")
                    self._tracker.record_ttfb(d.processor, d.value)
                elif isinstance(d, ProcessingMetricsData):
                    logger.debug(f"📊 Processing: {d.processor} = {d.value:.3f}s")
                    self._tracker.record_processing(d.processor, d.value)
                elif isinstance(d, LLMUsageMetricsData):
                    tokens = d.value
                    logger.debug(f"📊 LLM usage: prompt={tokens.prompt_tokens}, completion={tokens.completion_tokens}")
                    self._tracker.record_llm_usage(
                        prompt_tokens=tokens.prompt_tokens,
                        completion_tokens=tokens.completion_tokens,
                    )
                elif isinstance(d, TTSUsageMetricsData):
                    logger.debug(f"📊 TTS usage: {d.value} characters")

        await self.push_frame(frame, direction)
