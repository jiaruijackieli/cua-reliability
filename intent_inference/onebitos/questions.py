"""The binary channel: five yes/no questions and their answer per intention.

Each question carries a hand-written truth table -- for every intention, what a
truthful user would answer.  Three values are allowed:

    True   -> a truthful user says YES
    False  -> a truthful user says NO
    None   -> the question is meaningless for that intention, so the answer is
              a coin flip and the question tells us nothing about it

`None` is what stops questions from being magically discriminative.  "Are you
contacting a teacher?" genuinely has no answer if you meant to check your
calendar, and modelling that honestly is what makes the coarse question ("Is
this about communicating?") the higher-information first move.
"""

from dataclasses import dataclass

AMBIGUOUS = None


@dataclass(frozen=True)
class Question:
    key: str
    text: str
    truth: dict           # slug -> True | False | AMBIGUOUS

    def answer_for(self, intention):
        return self.truth[intention]


QUESTIONS = (
    Question(
        key="COMMUNICATE",
        text="Is this about communicating?",
        truth={
            "EMAIL_MS_SMITH":   True,
            "EMAIL_COUNSELOR":  True,
            "CHECK_ASSIGNMENT": False,
            "CHECK_CALENDAR":   False,
            "SEARCH_WEB":       False,
        },
    ),
    Question(
        key="TEACHER",
        text="Are you contacting a teacher?",
        truth={
            "EMAIL_MS_SMITH":   True,
            "EMAIL_COUNSELOR":  False,
            "CHECK_ASSIGNMENT": AMBIGUOUS,
            "CHECK_CALENDAR":   AMBIGUOUS,
            "SEARCH_WEB":       AMBIGUOUS,
        },
    ),
    Question(
        key="ABOUT_CLASS",
        text="Is this about a specific class?",
        truth={
            "EMAIL_MS_SMITH":   True,
            "EMAIL_COUNSELOR":  AMBIGUOUS,   # counselor mail may or may not be
            "CHECK_ASSIGNMENT": True,
            "CHECK_CALENDAR":   AMBIGUOUS,   # the calendar holds class and life
            "SEARCH_WEB":       False,
        },
    ),
    Question(
        key="SCHEDULE",
        text="Is this about dates or scheduling?",
        truth={
            "EMAIL_MS_SMITH":   False,
            "EMAIL_COUNSELOR":  AMBIGUOUS,
            "CHECK_ASSIGNMENT": False,
            "CHECK_CALENDAR":   True,
            "SEARCH_WEB":       False,
        },
    ),
    Question(
        key="OUTSIDE_SCHOOL",
        text="Do you need something from outside school systems?",
        truth={
            "EMAIL_MS_SMITH":   False,
            "EMAIL_COUNSELOR":  False,
            "CHECK_ASSIGNMENT": False,
            "CHECK_CALENDAR":   False,
            "SEARCH_WEB":       True,
        },
    ),
)

BY_KEY = {q.key: q for q in QUESTIONS}


def check(intentions):
    """Every question must have an entry for every intention."""
    for q in QUESTIONS:
        missing = set(intentions) - set(q.truth)
        assert not missing, f"question {q.key} missing {sorted(missing)}"
        extra = set(q.truth) - set(intentions)
        assert not extra, f"question {q.key} has unknown {sorted(extra)}"
    return QUESTIONS
