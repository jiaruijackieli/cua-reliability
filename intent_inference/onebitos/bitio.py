"""BitIO: the agent's whole interface, reduced to one binary channel.

Implements the IO contract agent.py expects (say / ask_yes_no / ask_text,
plus confirm) on top of a BitChannel, so the identical decision loop runs
whether the user has a keyboard or a single unreliable switch.

Reliability budget (the design decision this module encodes):

  ask_yes_no  ONE raw bit. Transmission noise is *folded into the intent
              engine's likelihood* (agent.py composes the two BSCs), so a
              flipped bit is just another noisy observation the posterior
              absorbs — repetition here would waste the user's effort.
  confirm     SPRT-decoded bit (channel.read_reliable). These bits gate
              plan execution; a flip would execute what the user refused,
              so they are bought up to `confirm_target` posterior
              confidence by adaptive repetition.
  ask_text    raw bits for scanning entry (⌫ is the repair path), then one
              reliable confirmation of the finished string; re-entry on
              rejection.
"""

from .bittext import BitTextEntry
from .channel import BitQuery, read_reliable


class BitIO:
    def __init__(self, channel, confirm_target=0.99, fold=True,
                 reliable_confirm=True, text_retries=3, quiet=False):
        self.channel = channel
        self.confirm_target = confirm_target
        #: agent.py folds channel eps into the engine likelihood iff True
        self.fold = fold
        self.reliable_confirm = reliable_confirm
        self.text_retries = text_retries
        self.quiet = quiet
        self.entry = BitTextEntry()
        self.bits_used = 0

    @property
    def channel_eps(self):
        return getattr(self.channel, "eps", 0.0)

    # IO contract

    def say(self, text):
        if not self.quiet:
            print(text)

    def ask_yes_no(self, prompt):
        self.bits_used += 1
        return "yes" if self.channel.read(BitQuery(prompt)) else "no"

    def confirm(self, prompt):
        if not self.reliable_confirm:
            self.bits_used += 1
            bit = self.channel.read(BitQuery(prompt, "confirm"))
            return "yes" if bit else "no"
        bit, reads = read_reliable(
            self.channel, BitQuery(prompt, "confirm"),
            target=self.confirm_target)
        self.bits_used += reads
        return "yes" if bit else "no"

    def ask_text(self, prompt):
        counting = _CountingChannel(self.channel)
        for _ in range(self.text_retries):
            text = self.entry.read_string(counting, self.say, label=prompt)
            self.bits_used += counting.take()
            if not text:
                continue
            if self.confirm(f"did you mean “{text}”?") == "yes":
                return text
            self.say("  ok — let's spell it again")
        return ""


class _CountingChannel:
    """Pass-through wrapper that counts reads (keeps eps visible)."""

    def __init__(self, inner):
        self.inner = inner
        self.eps = getattr(inner, "eps", 0.0)
        self.n = 0

    def read(self, query):
        self.n += 1
        return self.inner.read(query)

    def take(self):
        n, self.n = self.n, 0
        return n
