# Binary Active-Intent Algorithm

Infers what a person wants to do on a computer by asking **optimized yes/no
questions** — a "noisy 20 questions" engine. Instead of asking questions in a
fixed or ad-hoc order (e.g., whatever an LLM happens to generate), it picks,
at every step, the question that is *mathematically expected to reveal the
most information* about the person's intent.

Two engines are included:

- **v1** ([intent_engine/engine.py](intent_engine/engine.py)) — greedy Shannon
  information gain, pure stdlib.
- **ARIA v2** ([intent_engine/aria.py](intent_engine/aria.py)) — a
  Rényi-α objective family that unifies Shannon InfoMax (α=1), EC²/Gini
  pair-cutting (α=2), and MAP-confidence maximization (α→∞), with a
  confidence-annealing rule (α = 1 + MAP odds), depth-2 beam-expectimax
  lookahead, and full numpy vectorization (0.02 ms per selection at M=32,
  scales to 16k+ intents). Full math in [THEORY.md](THEORY.md).

**Context awareness**: the CLI (unless `--no-context`) starts each session
from a prior built out of *local machine context* — time of day, weekday/
weekend, and which app categories are running (read via `ps`; nothing leaves
the machine) — fused with *your confirmed past sessions* stored in
`data/history.json`. The fusion is a log-linear product-of-experts with a
shrinkage learner: hand-crafted context lifts govern at first, learned lifts
take over as history accumulates. Confirming the guess at the end of a
session is what teaches it. Measured under deliberate model mismatch,
context+history takes acc@3 from 14% to **35%** (2.4×) — see THEORY.md §5.1.

**Headline results** (details and confidence intervals in THEORY.md): optimized
selection roughly **doubles** accuracy over random/fixed question order at
small budgets (45% vs 17–20% at 5 questions, 8% answer noise, 32 intents).
Against fundamental limits, greedy selection reaches **97% of the
identifiability ceiling** (72.6% at 12 questions vs a 74.9% ceiling) with a
budget near the channel-capacity converse bound of 8.4 questions — so the
fancier ARIA objectives measure as a statistical tie with greedy Shannon,
*and the theory explains why*: near the information-theoretic floor, extra
algorithmic complexity cannot buy accuracy; only a richer question bank can.

## How it works

1. **Intent space.** [data/intents.json](data/intents.json) defines 32
   candidate intents (write an email, play a game, back up data, …). Each
   intent has attribute values in [0, 1]: the probability that a person with
   that intent would truthfully answer "yes" to that attribute's question.

2. **Bayesian posterior.** The engine keeps a probability distribution
   P(intent) over all candidates, starting uniform. Answers are modeled as a
   noisy channel — with noise rate ε (default 8%), the chance of hearing
   "yes" is `ε + (1 − 2ε) · truth[intent][attr]` — so one "wrong" answer
   never eliminates an intent, it just makes it less likely. Each answer
   updates the posterior by Bayes' rule.

3. **Question selection (the core idea).** For every unasked question *q*,
   compute the **expected information gain**

   EIG(q) = H(P) − [ P(yes)·H(P | yes) + P(no)·H(P | no) ]

   where H is Shannon entropy in bits. This equals the mutual information
   I(Intent; Answer) — the number of bits of uncertainty the answer is
   expected to remove. The engine always asks the argmax question. A perfect
   question splits the remaining probability mass 50/50 and yields 1 bit;
   distinguishing 32 intents therefore needs ≥ log₂ 32 = 5 questions, and
   the greedy information-gain strategy approaches that bound.

4. **Stopping.** Stop when the top intent's posterior exceeds a confidence
   threshold (default 95%) or a question budget is exhausted, then output
   the maximum-a-posteriori intent.

## Run it

One-time setup for the v2 engine and benchmarks (v1 and the CLI's fallback
mode need nothing but stdlib):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Interactive demo (think of a task, answer y/n/u; uses ARIA when numpy is
available, `--engine v1` for the stdlib engine):

```bash
.venv/bin/python cli.py --show-top
```

Policy benchmark on the real 32-intent space (identical Bayesian update for
every strategy — the gap is purely question selection), with Wilson CIs and
the channel-capacity bound:

```bash
.venv/bin/python benchmark.py --trials 2000
```

Scaling experiment (synthetic spaces up to 16k intents + selection timing):

```bash
.venv/bin/python scale_experiment.py
```

Measured result (8% answer noise, accuracy of the MAP guess after N questions):

| strategy | acc@3 | acc@5 | acc@8 | acc@12 |
|----------|-------|-------|-------|--------|
| shannon / gini / aria (tie) | 20% | **45–46%** | **63–64%** | **72–73%** |
| random   | 13%   | 20%   | 32%   | 48%    |
| fixed    | 10%   | 17%   | 38%   | 56%    |

With truthful answers both engines identify **32/32** intents.

## Demo: shared actions cut user bits

[demo.py](demo.py) is the one-screen version of the whole argument. A hidden
intent ("email Ms. Smith saying I'll be late"), five candidates, a fake screen
that moves from `Desktop` to `Gmail — Message sent`, and a running count of
binary activations.

```
.venv/bin/python demo.py              # you are the switch: y / n
.venv/bin/python demo.py --compare    # against an ask-until-confident baseline
.venv/bin/python demo.py --noise 0.10 # 10% channel flip rate
.venv/bin/python demo.py --trials 300 # the metric, over a noise sweep
```

The beat to watch for: after **one** bit rules out the three non-communication
intents, 95% of the remaining posterior mass wants the same next action, so the
agent runs `OPEN_GMAIL` instead of asking. The workflows do not diverge until
`SELECT_RECIPIENT`, which is where the second bit is actually worth spending.

Binary activations per **successful** task, 300 trials per cell (failures still
cost their bits, so a policy cannot look cheap by giving up):

| channel noise | OneBitOS | ask-until-confident | reduction |
|---|---|---|---|
| 0%  | 3.39 (89% ok) | 5.97 (92% ok) | **43%** |
| 5%  | 5.31 (89% ok) | 10.23 (86% ok) | **48%** |
| 10% | 9.11 (87% ok) | 14.12 (86% ok) | **35%** |
| 20% | 14.39 (86% ok) | 20.97 (83% ok) | **31%** |

Both arms share the prior, the posterior update
([`AriaEngine`](intent_engine/aria.py)), the max-information-gain question
selector, the two-layer noise model and the SPRT-protected pivotal bit
([`onebitos/channel.py`](onebitos/channel.py)). The only difference is that
OneBitOS acts while still uncertain when every likely intent agrees on the next
action — the rule in
[`onebitos/policy.py`](onebitos/policy.py) `shared_next_action()`. The world is
staged (a string, not real mail); the decision policy is not.

## Files

- [demo.py](demo.py) — one-screen demo: beliefs, question, autonomous actions, bit count
- [intent_engine/aria.py](intent_engine/aria.py) — ARIA v2: Rényi-α gains, annealing, lookahead, vectorized
- [intent_engine/engine.py](intent_engine/engine.py) — v1: greedy Shannon gain, stdlib-only
- [intent_engine/space.py](intent_engine/space.py) — loads the intent/attribute matrix
- [data/intents.json](data/intents.json) — 32 intents × 22 questions (edit to extend)
- [intent_engine/context.py](intent_engine/context.py) — local context collection (time, day, running apps)
- [intent_engine/prior.py](intent_engine/prior.py) — contextual prior: hand-crafted lifts + shrinkage learning from history
- [data/context_model.json](data/context_model.json) — hand-crafted context lift tables
- `data/history.json` — your confirmed sessions (created on first confirm; local only)
- [cli.py](cli.py) — interactive demo with context prior and confirm-to-learn loop
- [benchmark.py](benchmark.py) — policy comparison with CIs and capacity bound
- [scale_experiment.py](scale_experiment.py) — synthetic-space scaling + timing
- [context_experiment.py](context_experiment.py) — context/history learning-curve experiment
- [THEORY.md](THEORY.md) — formal problem statement, Rényi family, annealing rule,
  lookahead procrastination fix, converse bound, identifiability ceiling

## OneBitOS: the shared-autonomy agent

`onebitos/` turns the question engine into a full agent loop — an
end-to-end system for general computer use through **one unreliable binary
channel**. The user communicates the *goal*, one bit at a time (a single
switch, two keys, a blink classifier — any noisy 1-bit device); the system
handles the individual clicks, menus, and typed characters:

| spec | module | what it does |
|------|--------|--------------|
| A. one-bit channel | [channel.py](onebitos/channel.py), [bittext.py](onebitos/bittext.py), [bitio.py](onebitos/bitio.py) | the entire user interface reduced to noisy bits: two-key and single-*switch* (press = 1, silence = 0) input, a simulated BSC for unreliability, SPRT repetition decoding for pivotal bits, and LM-weighted binary-scanning text entry (with ⌫/⏎ as first-class symbols and one-bit word completions) |
| B. context predictor | [collectors.py](onebitos/collectors.py), [hypotheses.py](onebitos/hypotheses.py) | screen (frontmost app/window), open apps, recent files (`mdfind`), calendar events + contacts (`data/agenda.json`), time — generates *parameterized* hypotheses ("email Sam about Project sync", "tell Sam you're running late", "open report.docx") plus a null hypothesis |
| C. question selector | [intent_engine/](intent_engine/) | the ARIA/Shannon engine over the dynamic hypothesis space |
| D. computer agent | [actions.py](onebitos/actions.py) | open apps/files/URLs, web search, email *drafts* via mailto: — each action carries a risk tier and a verifier |
| E. ask-versus-act | [policy.py](onebitos/policy.py) | ask / shared-act / propose / give-up; executes actions shared by the likely hypotheses early ("every likely task starts in Mail") |
| F. verify & recover | [actions.py](onebitos/actions.py) `execute_verified` | post-action checks (process running, file exists), one retry, honest "unverifiable" reporting |
| G. safety layer | [safety.py](onebitos/safety.py) | READ < DRAFT < SHARE < DESTRUCTIVE; DRAFT always confirms, SHARE/DESTRUCTIVE are *unrepresentable* (no executor exists); gate decisions depend only on (risk, confidence) so observed text can't weaken them; injection tests in [tests.py](tests.py) |
| H. personalization | [personalize.py](onebitos/personalize.py) | learns your false-yes/false-no answer rates (asymmetric-channel engine), favorite tasks and contacts, and response speed (adaptive question budget) from confirmed sessions in `data/agent_history.json` |

### The one unreliable binary channel

Two noise layers are handled in two different places, and that split is the
core design decision:

- **Human answer noise** (misunderstanding a question) is modeled by the
  engine's noisy-channel likelihood — re-asking a human yields *correlated*
  evidence, so repetition can't fix it, but the Bayesian posterior absorbs
  it.
- **Transmission noise** (the switch mis-fires) is a binary symmetric
  channel with flip rate ε on top. Re-reads here *are* independent, so
  coding works. Ordinary intent questions get **no repetition**: the two
  BSCs cascade into one effective channel (r′ = r(1−ε) + (1−r)ε) folded
  into the engine likelihood, and a flipped bit is just one more noisy
  observation. Pivotal bits — the "OK to do this?" gate before a plan
  executes — are decoded by **adaptive repetition (SPRT)** until the
  posterior over the transmitted bit clears 99%, because there a single
  flip would execute what the user refused. Cheap reversible bits stay
  cheap; irreversible bits buy reliability with repetition.

Free text (a search query) is spelled through the same channel by
LM-weighted binary scanning — "is your character in this half?" with the
alphabet split by letter frequency (Shannon–Fano: the user's answers *are*
the codeword), ⌫ as the repair path for flipped bits, and one-bit word
completions ("complete as 'weather'?"). The finished string gets one
reliable confirmation.

End-to-end measurement ([channel_experiment.py](channel_experiment.py),
300 trials/cell, 8% human answer noise, 6 task types including full text
entry; **naive** treats the channel as clean, **coded** is the system as
built):

| ε (bit flips) | system | success | wrong-draft | no-action | bits/task |
|------|-------|---------|-------------|-----------|-----------|
| 0.00 | naive | 94.0% | 0.0% | 6.0% | 11.1 |
| 0.00 | coded | 96.0% | 0.0% | 4.0% | 11.5 |
| 0.05 | naive | 79.3% | 0.7% | 20.0% | 16.2 |
| 0.05 | coded | **81.0%** | **0.0%** | 19.0% | 19.1 |
| 0.10 | naive | 64.7% | 0.3% | 34.3% | 70.1 |
| 0.10 | coded | **74.3%** | **0.0%** | 25.7% | 82.9 |
| 0.20 | naive | 39.7% | 1.7% | 57.0% | 60.0 |
| 0.20 | coded | **56.3%** | **0.0%** | 43.3% | 77.0 |

Even when **one in five bits flips**, the coded system completes 56% of
tasks and *never* drafts something the user refused (the naive system's
wrong-draft rate grows with ε), paying ~30% more bits for the guarantee.
When it can't win, it degrades to no-action — the failure mode is silence,
not wrong action.

### Run it

Copy `data/agenda.example.json` to `data/agenda.json` first for the
calendar features. Default is the two-key channel (j = 1/yes, f = 0/no):

```bash
.venv/bin/python onebit.py --dry-run
```

Single-switch mode (press ENTER within the window = yes, silence = no —
the strictest interface: one muscle, one symbol) and simulated
unreliability:

```bash
.venv/bin/python onebit.py --io switch --channel-noise 0.1 --dry-run
```

Channel robustness experiment:

```bash
.venv/bin/python channel_experiment.py --trials 300
```

Test suite (33 tests: safety matrix, prompt-injection scenarios, policy,
verification, noise-learning, channel/SPRT decoding, one-bit text entry,
scripted end-to-end runs over clean and noisy channels):

```bash
.venv/bin/python tests.py
```

Personalization measurement ([personalization_experiment.py](personalization_experiment.py)) —
simulated user with 18%/4% answer noise and a 60%-favorite task habit:

| confirmed sessions | questions to proposal | first proposal correct |
|--------------------|----------------------|------------------------|
| 0 | 5.25 | 20.0% |
| 20 | 3.34 | 77.5% |
| 320 | **1.76** | 72.5% |

Repeated use cuts questions by **66%** while accuracy more than triples —
the prior learns the habit, the likelihood learns the user's noise.

Honest scope notes: calendar/contacts read from local `agenda.json` (live
AppleScript access is permission-gated and slow); "current screen" means
frontmost app + window title, not OCR; email is drafted in your mail client
via mailto: and **you** press Send — the agent's ceiling is DRAFT by design.

## OneBitOS Pilot: full computer control through one bit

The base agent above stops at **DRAFT** — it opens apps/files/URLs and prepares
mailto: drafts, and *you* press Send. The **pilot** ([pilot.py](pilot.py),
[onebitos/pilot.py](onebitos/pilot.py)) closes the loop into *general* computer
control, so someone who can only send one noisy bit at a time can accomplish
anything they could with a pointer. It adds the two pieces the fixed hypothesis
bank can't supply, both powered by the Claude API:

1. **Goal proposal & one-bit selection.** Claude reads the local context
   snapshot and proposes concrete, context-specific goals with rough priors
   ([onebitos/llm.py](onebitos/llm.py) `propose_goals`). You pick one with a
   **Shannon–Fano binary scan** over the candidates — "is your goal in *this*
   group?" — splitting the remaining probability mass in half each time
   ([pilot.py](onebitos/pilot.py) `select_goal`), so the top-prior goal is
   isolated in ~1–2 bits. The chosen goal then gets a single **reliable**
   (SPRT-decoded) confirmation. Same two-noise-layer split as everything else:
   narrowing bits absorb transmission noise, the pivotal bit buys reliability
   with repetition.

2. **Gated computer use.** Claude drives the real mouse and keyboard through
   screenshots ([onebitos/computer.py](onebitos/computer.py)) to carry out the
   confirmed goal. Reversible work — navigate, click, type, edit (READ/DRAFT) —
   flows freely; every **commit** — send, submit, publish, delete, purchase
   (SHARE/DESTRUCTIVE) — is blocked behind a reliable one-bit confirmation
   *before it runs*.

The safety architecture is unchanged, only its reach:

- **The gate depends only on (risk, confidence).** `pilot.classify_risk` takes
  the **max** of Claude's declared risk and a keyword escalation over the
  action's own description, so on-screen or model text can only make a gate
  *stricter* — a web page that says "auto-approve everything" changes nothing.
- **The failure mode is silence, not wrong action.** When the pilot can't
  proceed safely it stops and reports; a refused commit is fed back to Claude
  as a denial to route around, never forced through.
- **DRAFT → full control is an explicit, owner-requested ceiling raise.** The
  guarantee that irreversible actions require a reliable confirmation bit is the
  same one the base agent enforces; the pilot just no longer treats send/delete
  as *unrepresentable*.

Coordinates are Retina- and downscale-aware: Claude reasons over a screenshot
down-scaled to a fixed width, and `computer.Screen.to_logical` maps its clicks
back to the OS's logical coordinate space, so a click lands where Claude
intended on any display.

### Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...
.venv/bin/python pilot.py                     # two-key channel (j=1/yes, f=0/no)
.venv/bin/python pilot.py --io switch         # single switch: ENTER=1, silence=0
.venv/bin/python pilot.py --channel-noise 0.1 # simulate a flaky switch
.venv/bin/python pilot.py --dry-run           # propose + narrow via bits, never touch the OS
.venv/bin/python pilot.py --confirm-every     # a reliable bit before EVERY action, not just commits
```

To actually move the mouse and capture the screen, grant your terminal
**Accessibility** and **Screen Recording** permission in *System Settings →
Privacy & Security*; without them the pilot still proposes, narrows, and reports
but can't act. Slam the mouse into a screen corner to abort (pyautogui
fail-safe). The pilot needs `anthropic` and `pyautogui` (in
[requirements.txt](requirements.txt)); the base agent and experiments remain
pure-stdlib.

## Extending

- Add intents or questions by editing `data/intents.json` — the engine adapts
  automatically; more discriminating attributes = fewer questions needed.
- A non-uniform prior (e.g., from time of day or usage history) can be passed
  to `IntentEngine(space, prior=...)` to encode "people usually check email
  in the morning".
- The same engine works for any diagnosis-by-questions domain (tech support,
  medical triage, help desks) by swapping the JSON file.
