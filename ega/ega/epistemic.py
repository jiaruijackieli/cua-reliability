"""Runner-side change detection: the evidence Adaptive Epistemic Forgetting runs on.

The runner remembers what every view looked like the last time any context read it.
When a view is read again and looks different, although nothing the agent did since
could have changed it, the world moved on without the agent. That is a *surprise*:
whoever last read the old version held a belief that had gone stale.

* A **live** surprise is detected by the same context that saw the old version: it
  has just watched the world contradict something it believed.
* An **inherited** surprise is detected by a later context: the belief belonged to a
  context that has since been discarded (or, for baselines, summarised).

This memory belongs to the runner, never to the agent. Nothing in it is shown to the
agent; it crosses amnesia boundaries only as statistics that schedule forgetting.

Environments opt in by naming their views (`Environment.view`) and saying which views
an action may change (`Environment.mutation_scope`). A change is only a surprise when
no action since the last read was in scope, so the agent's own work never counts.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class Surprise:
    """A view that changed with nothing the agent did to explain it."""

    key: str
    epoch: int  # the epoch that noticed the change
    phase: str  # "reconstruct" or "act", in the noticing epoch
    step: int  # episode environment step of the read that noticed it
    seen_epoch: int  # the epoch that last saw the old version
    seen_step: int

    @property
    def live(self) -> bool:
        return self.epoch == self.seen_epoch

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "live": self.live}


@dataclass
class _Seen:
    digest: str
    epoch: int
    step: int
    clean: bool = True  # no action in scope since this read


class ViewMemory:
    """The last version of every view any context has read, for change detection."""

    def __init__(self) -> None:
        self._views: dict[str, _Seen] = {}

    def read(self, key: str, content: str, *, epoch: int, phase: str, step: int) -> Surprise | None:
        digest = hashlib.sha256(content.encode()).hexdigest()[:16]
        old = self._views.get(key)
        self._views[key] = _Seen(digest, epoch, step)
        if old is None or not old.clean or old.digest == digest:
            return None
        return Surprise(key, epoch, phase, step, old.epoch, old.step)

    def invalidate(self, scope: Iterable[str] | None) -> None:
        """An action ran that may change views whose keys start with any prefix in
        `scope` (None: any view). Their next change is then explained, not a surprise."""
        prefixes = None if scope is None else tuple(scope)
        for key, seen in self._views.items():
            if prefixes is None or key.startswith(prefixes):
                seen.clean = False
