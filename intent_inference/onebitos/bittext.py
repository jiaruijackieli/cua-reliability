"""Free text through the one-bit channel: LM-weighted binary scanning.

The system needs occasional free text (a search query). With only a binary
channel, the classic answer is a scanning keyboard: the system partitions
the alphabet, asks "is your character in this half?", and recurses — the
user spells with membership bits. Splitting the alphabet by a character
language model (rather than in half by count) makes each bit remove close
to one bit of *entropy*, so common letters cost fewer questions: this is
Shannon–Fano coding where the user's answers are the codeword.

Two recovery/acceleration mechanisms, both first-class symbols in the same
alphabet (so they cost bits like everything else and need no side channel):

  ⌫  undo the last character — the repair path when a flipped bit sends
     the scan down the wrong branch (text entry uses raw bits; repair +
     a final reliable confirmation is cheaper than coding every bit);
  ⏎  done.

Word completion: after each character the entry may spend one bit offering
the most likely dictionary completion ("→ weather ?"); a yes buys the whole
suffix. One bit risked, several characters × ~4 bits saved.
"""

from .channel import BitQuery

DONE = "⏎"
BACKSPACE = "⌫"

# English unigram-ish weights (percent-scale; exact values matter little -
# only the induced ordering and rough mass balance do).
CHAR_WEIGHTS = {
    " ": 15.0, "e": 10.2, "t": 7.5, "a": 6.5, "o": 6.2, "i": 5.7, "n": 5.6,
    "s": 5.3, "h": 5.0, "r": 4.8, "d": 3.5, "l": 3.3, "u": 2.3, "c": 2.2,
    "m": 2.0, "w": 1.9, "f": 1.8, "g": 1.6, "y": 1.6, "p": 1.5, "b": 1.3,
    "v": 0.8, "k": 0.6, "j": 0.12, "x": 0.12, "q": 0.08, "z": 0.06,
    "0": 0.10, "1": 0.14, "2": 0.12, "3": 0.08, "4": 0.06, "5": 0.08,
    "6": 0.05, "7": 0.05, "8": 0.05, "9": 0.06,
    "'": 0.10, "-": 0.10, ".": 0.15, "?": 0.10,
    DONE: 5.0, BACKSPACE: 1.2,
}

# Small query-oriented dictionary for one-bit completions.
WORDS = """the weather today tomorrow news email time near best how what
where when directions restaurant recipe movie music open file calendar
meeting project report late running search flight hotel price review
translate define convert phone number address map traffic score game
birthday gift idea python error fix install update schedule remind
""".split()


def _fmt(ch):
    return "␣" if ch == " " else ch


def split_half(chars):
    """Partition chars into (left, right) with left holding the heaviest
    symbols until it covers ~half the probability mass."""
    ordered = sorted(chars, key=lambda c: -CHAR_WEIGHTS[c])
    total = sum(CHAR_WEIGHTS[c] for c in ordered)
    left, mass = [], 0.0
    for c in ordered:
        if left and mass + CHAR_WEIGHTS[c] / 2.0 > total / 2.0:
            break
        left.append(c)
        mass += CHAR_WEIGHTS[c]
    if len(left) == len(ordered):          # never an empty right side
        left = ordered[:-1]
    return left, [c for c in ordered if c not in set(left)]


class BitTextEntry:
    """Spell strings one membership bit at a time over a BitChannel."""

    def __init__(self, words=WORDS):
        self.words = list(words)

    def read_char(self, channel, typed):
        candidates = list(CHAR_WEIGHTS)
        while len(candidates) > 1:
            left, right = split_half(candidates)
            text = ("next character — is it one of:  "
                    + " ".join(_fmt(c) for c in left) + "  ?")
            bit = channel.read(BitQuery(
                text, "charset", {"candidates": tuple(left), "typed": typed}))
            candidates = left if bit else right
        return candidates[0]

    def _completion(self, typed):
        prefix = typed.rsplit(" ", 1)[-1]
        if len(prefix) < 2:
            return None
        for w in self.words:
            if w.startswith(prefix) and w != prefix:
                return w
        return None

    def read_string(self, channel, say, label="text", max_symbols=120):
        say(f"  spell the {label} one bit at a time "
            f"({_fmt(' ')}=space, {BACKSPACE}=undo, {DONE}=done)")
        typed = ""
        offered = set()
        for _ in range(max_symbols):  # hard stop for very noisy channels
            ch = self.read_char(channel, typed)
            if ch == DONE:
                break
            if ch == BACKSPACE:
                typed = typed[:-1]
            else:
                typed += ch
            say(f"  > {typed}_")
            word = self._completion(typed)
            if word and (typed, word) not in offered:
                offered.add((typed, word))
                bit = channel.read(BitQuery(
                    f"complete the word as “{word}”?", "word",
                    {"word": word, "typed": typed}))
                if bit:
                    typed = typed[: len(typed) - len(typed.rsplit(" ", 1)[-1])] \
                        + word + " "
                    say(f"  > {typed}_")
        return typed.strip()


def oracle_answer(query, target):
    """Truthful membership/completion answers for a user spelling `target`.

    Used by tests and channel_experiment.py to drive text entry without a
    human. Self-healing: if noise already sent the buffer off `target`,
    the desired symbol becomes ⌫."""
    typed = query.payload["typed"]
    if query.kind == "charset":
        if typed == target:
            desired = DONE
        elif not target.startswith(typed):
            desired = BACKSPACE
        else:
            desired = target[len(typed)]
        return desired in query.payload["candidates"]
    if query.kind == "word":
        prefix = typed.rsplit(" ", 1)[-1]
        new = typed + query.payload["word"][len(prefix):]
        return target == new or target.startswith(new + " ")
    raise ValueError(f"not a text-entry query: {query.kind}")
