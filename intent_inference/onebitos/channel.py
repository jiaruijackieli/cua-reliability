"""The one unreliable binary channel (spec A).

Everything the user ever transmits to OneBitOS is a single bit — 1 or 0.
No keyboard text, no mouse, no "unsure": the system owns the clicks, menus
and typed characters; the user owns two symbols. This models single-switch
access (sip-puff, blink, large button) and any other minimal or noisy
input device (early BCI, EMG twitch).

Two noise layers, handled in two different places:

  * HUMAN answer noise (the user misunderstands or mis-answers a question)
    is already modeled by the intent engine's noisy-channel likelihood.
  * TRANSMISSION noise (the switch mis-fires; the classifier mis-reads the
    blink) is a binary symmetric channel with flip rate `eps` on top.

For ordinary intent questions the two BSCs compose into one effective BSC
(bitio.py folds `eps` into the engine's likelihood — no repetition needed,
the Bayesian posterior absorbs it). For pivotal bits (the "OK to do this?"
gate before executing a plan) a single flipped bit would trigger an action
the user refused, so `read_reliable` decodes the bit by adaptive
repetition — a sequential probability ratio test that re-asks until the
posterior over the *transmitted* bit clears a target confidence. Cheap
reversible bits stay cheap; irreversible bits buy reliability with
repetition. That cost-weighted split is the safety story of the channel.
"""

import random
import select
import sys
from dataclasses import dataclass


@dataclass
class BitQuery:
    """One bit's worth of question, with machine-readable meaning attached.

    Human channels display `text` and ignore the rest; simulated channels
    (OracleChannel) use `kind`/`payload` to compute the truthful answer,
    which is what lets tests and experiments drive the whole system
    end-to-end through nothing but bits.
    """
    text: str
    kind: str = "question"   # question | propose | confirm | charset | word
    payload: object = None


# human channels

class TwoKeyChannel:
    """Two physical keys: j (or y/1) = 1, f (or n/0) = 0."""

    eps = 0.0  # advertised transmission flip rate

    YES = ("j", "y", "1")
    NO = ("f", "n", "0")

    def read(self, query):
        while True:
            raw = input(f"{query.text}  [j=1/yes  f=0/no] > ").strip().lower()
            if raw in self.YES:
                return 1
            if raw in self.NO:
                return 0
            print("  one key only: j (yes) or f (no)")


class SwitchChannel:
    """A single switch: activate within the window = 1, stay silent = 0.

    ENTER stands in for the switch. This is the strictest interface — one
    muscle, one symbol, time does the rest — and is how real single-switch
    access devices signal.
    """

    eps = 0.0

    def __init__(self, window=3.0):
        self.window = float(window)

    def read(self, query):
        print(query.text)
        print(f"  [switch (ENTER) within {self.window:.0f}s = YES … "
              "silence = NO] ", end="", flush=True)
        ready, _, _ = select.select([sys.stdin], [], [], self.window)
        if ready:
            sys.stdin.readline()
            print("-> 1")
            return 1
        print("-> 0")
        return 0


# wrappers / simulated channels

class NoisyChannel:
    """Flip each transmitted bit with probability `eps` (simulated BSC).

    Wraps any channel; used to demo and measure robustness. The advertised
    `eps` is what decoding layers assume — the honest-model case.
    """

    def __init__(self, inner, eps, seed=None):
        self.inner = inner
        self.eps = float(eps)
        self.rng = random.Random(seed)

    def read(self, query):
        bit = self.inner.read(query)
        if self.rng.random() < self.eps:
            bit ^= 1
        return bit


class OracleChannel:
    """answer_fn(query) -> 0/1: a scripted 'user' for tests/experiments."""

    eps = 0.0

    def __init__(self, answer_fn):
        self.answer_fn = answer_fn
        self.n_reads = 0

    def read(self, query):
        self.n_reads += 1
        return 1 if self.answer_fn(query) else 0


# reliable decoding of one pivotal bit

def read_reliable(channel, query, eps=None, prior_p1=0.5, target=0.99,
                  max_reads=15):
    """Decode one bit over BSC(eps) by adaptive repetition (SPRT).

    Keeps re-reading and updating P(transmitted bit = 1) until it clears
    `target` (return 1) or 1-target (return 0), or max_reads is spent
    (return the MAP bit). On a clean channel this costs exactly one read.

    Returns (bit, reads_used)."""
    eps = channel.eps if eps is None else eps
    if eps <= 0.0:
        return channel.read(query), 1
    eps = min(eps, 0.49)  # a fully random channel can't be decoded
    p1 = prior_p1
    reads = 0
    while reads < max_reads:
        q = query if reads == 0 else BitQuery(
            f"(making sure) {query.text}", query.kind, query.payload)
        bit = channel.read(q)
        reads += 1
        like1 = (1.0 - eps) if bit == 1 else eps
        like0 = eps if bit == 1 else (1.0 - eps)
        p1 = p1 * like1 / (p1 * like1 + (1.0 - p1) * like0)
        if p1 >= target:
            return 1, reads
        if p1 <= 1.0 - target:
            return 0, reads
    return (1 if p1 >= 0.5 else 0), reads


def compose_bsc(rate, eps):
    """Error rate of two cascaded BSCs: human error `rate` then channel
    flips `eps`. r' = r(1-e) + (1-r)e."""
    return rate * (1.0 - eps) + (1.0 - rate) * eps
