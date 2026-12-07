"""What each intention would actually do, as an ordered list of symbolic actions.

Nothing here touches the machine -- these are names, so the demo can reason
about *when* to act without an executor existing yet.  The interesting property
is the shared prefix: several intentions begin with OPEN_GMAIL, which is exactly
what lets the system act before it knows which intention it is serving.

An action is gated when committing it is not undoable through the one-bit
channel.  SEND is the only such action here; it costs one binary activation to
confirm, which is why confirmations are counted alongside questions.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Action:
    name: str
    gated: bool = False       # requires an explicit one-bit confirmation
    confirm_text: str = ""

    def __str__(self):
        return self.name


OPEN_GMAIL      = Action("OPEN_GMAIL")
COMPOSE         = Action("COMPOSE")
SELECT_MS_SMITH = Action("SELECT_MS_SMITH")
SELECT_COUNSELOR = Action("SELECT_COUNSELOR")
WRITE_MESSAGE   = Action("WRITE_MESSAGE")
SEND            = Action("SEND", gated=True, confirm_text="Send?")

OPEN_CLASSROOM  = Action("OPEN_CLASSROOM")
OPEN_ASSIGNMENT = Action("OPEN_ASSIGNMENT")
READ_ASSIGNMENT = Action("READ_ASSIGNMENT")

OPEN_CALENDAR   = Action("OPEN_CALENDAR")
VIEW_WEEK       = Action("VIEW_WEEK")

OPEN_BROWSER    = Action("OPEN_BROWSER")
TYPE_QUERY      = Action("TYPE_QUERY")
READ_RESULTS    = Action("READ_RESULTS")


WORKFLOWS = {
    "EMAIL_MS_SMITH": (
        OPEN_GMAIL, COMPOSE, SELECT_MS_SMITH, WRITE_MESSAGE, SEND,
    ),
    "EMAIL_COUNSELOR": (
        OPEN_GMAIL, COMPOSE, SELECT_COUNSELOR, WRITE_MESSAGE, SEND,
    ),
    "CHECK_ASSIGNMENT": (
        OPEN_CLASSROOM, OPEN_ASSIGNMENT, READ_ASSIGNMENT,
    ),
    "CHECK_CALENDAR": (
        OPEN_CALENDAR, VIEW_WEEK,
    ),
    "SEARCH_WEB": (
        OPEN_BROWSER, TYPE_QUERY, READ_RESULTS,
    ),
}


def next_action(intention, cursor):
    """The action `intention` would take next, or None if it is finished."""
    steps = WORKFLOWS[intention]
    return steps[cursor] if cursor < len(steps) else None


def check(intentions):
    missing = set(intentions) - set(WORKFLOWS)
    assert not missing, f"no workflow for {sorted(missing)}"
    for slug, steps in WORKFLOWS.items():
        assert steps, f"workflow {slug} is empty"
    return WORKFLOWS
