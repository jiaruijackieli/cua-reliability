"""Environment-Grounded Amnesia (EGA): a computer-use agent architecture that
periodically discards its working context and reconstructs its situation from the
observable environment."""

from ega.memory import (EGA, AdaptiveForgetting, FullHistory, SlidingWindow, SummaryCarryover, make_policy,
                        parse_triggers)
from ega.runner import EpisodeResult, EpisodeRunner, RunConfig

__all__ = [
    "EGA", "AdaptiveForgetting", "FullHistory", "SlidingWindow", "SummaryCarryover", "make_policy", "parse_triggers",
    "EpisodeResult", "EpisodeRunner", "RunConfig",
]
