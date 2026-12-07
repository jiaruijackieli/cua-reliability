"""The symbolic demo's task: one situation, five candidate intentions.

A Task is what the user *might* want right now.  The system never observes the
intention directly -- it only ever sees one bit at a time (questions.py) and
must decide when it knows enough to move (belief.py, workflows.py).

Intentions are referred to everywhere by their slug (the dict key).  The prior
is the belief the system starts the episode with: local context (time of day,
open apps, recent files) is assumed to have already been folded in, so these
numbers stand in for "what a context collector would hand us".
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Task:
    """A situation plus the intentions that could explain it."""

    name: str
    context: str
    labels: dict          # slug -> human-readable label
    prior: dict           # slug -> probability, sums to 1

    @property
    def intentions(self):
        return tuple(self.labels)

    def label(self, slug):
        return self.labels[slug]

    def check(self):
        """Fail loudly if the task is malformed -- cheap insurance for a demo."""
        assert set(self.labels) == set(self.prior), "labels and prior disagree"
        total = sum(self.prior.values())
        assert abs(total - 1.0) < 1e-9, f"prior sums to {total}, not 1"
        assert all(p > 0 for p in self.prior.values()), "priors must be positive"
        return self


HOMEWORK_TASK = Task(
    name="after-school",
    context="Student opens the laptop at 4pm on a school night.",
    labels={
        "EMAIL_MS_SMITH":   "Email Ms. Smith",
        "EMAIL_COUNSELOR":  "Email counselor",
        "CHECK_ASSIGNMENT": "Check assignment",
        "CHECK_CALENDAR":   "Check calendar",
        "SEARCH_WEB":       "Search web",
    },
    prior={
        "EMAIL_MS_SMITH":   0.40,
        "EMAIL_COUNSELOR":  0.25,
        "CHECK_ASSIGNMENT": 0.15,
        "CHECK_CALENDAR":   0.12,
        "SEARCH_WEB":       0.08,
    },
).check()

# The single task the demo runs on.
TASK = HOMEWORK_TASK
