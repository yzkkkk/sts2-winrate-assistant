"""Zero-mod SpireNet neural inference bridge (pure-stdlib Frame encoder + sidecar TCP client)."""
from __future__ import annotations

from sts_assistant.spirenet_bridge.frame_builder import ActionLabel, SpireNetFrameBuilder, SpireNetVocab
from sts_assistant.spirenet_bridge.neural_client import SpireNetAdvisorClient, get_default_neural_client

__all__ = [
    "ActionLabel",
    "SpireNetAdvisorClient",
    "SpireNetFrameBuilder",
    "SpireNetVocab",
    "get_default_neural_client",
]
