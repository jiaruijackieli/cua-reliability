# Theory: Binary Active Intent Extraction

Formal treatment of the algorithm in this repository, the ARIA v2 engine,
and the information-theoretic limits that govern both.

## 1. Problem statement

Let Θ = {θ₁, …, θ_M} be a finite set of candidate intents with prior π, and
𝒬 = {q₁, …, q_Q} a bank of yes/no questions. Ground truth is a matrix
T ∈ [0,1]^{M×Q}, where T[m,q] is the probability that a user whose intent is
θ_m truthfully answers "yes" to q. Answers pass through a **binary symmetric
channel** with crossover (noise) rate ε:

    P(A_q = yes | θ_m) = ℓ(m,q) = ε + (1 − 2ε) · T[m,q]

A *policy* adaptively chooses which question to ask next given the answer
history. After k questions it outputs the MAP estimate
θ̂ = argmax_m P(θ_m | answers). The objective is to minimize identification
error P(θ̂ ≠ θ) at a question budget k — equivalently, to maximize acc@k.

**Posterior update** (Bayes filter): after answer a ∈ {yes, no} to q,

    p_m ← p_m · ℓ(m,q)^{[a=yes]} · (1 − ℓ(m,q))^{[a=no]},  then renormalize.

Because ℓ ∈ [ε, 1−ε], no single answer can zero out a hypothesis: noise is
handled natively, not by backtracking.

## 2. The Rényi-α objective family

The Rényi entropy of order α ≥ 0, α ≠ 1:

    H_α(p) = (1 / (1−α)) · log₂ Σ_m p_m^α

unifies every classical question-selection objective as a special case:

| α | H_α | Selection criterion it induces |
|---|-----|-------------------------------|
| α → 1 | Shannon entropy −Σ p log₂ p (L'Hôpital limit) | greedy InfoMax / generalized binary search |
| α = 2 | collision entropy −log₂ Σ p² | EC² pair-cutting / Gini impurity (see §2.1) |
| α → ∞ | min-entropy −log₂ max_m p_m | direct MAP-confidence maximization |

A step's **expected Rényi gain** for question q is

    G_α(q) = H_α(p) − [ P(yes)·H_α(p|yes) + P(no)·H_α(p|no) ]

where P(yes) = Σ_m p_m ℓ(m,q) is the answer's marginal probability.
G₁ is exactly the mutual information I(Θ; A_q) — the v1 algorithm.

### 2.1 α = 2 is EC² pair-cutting

The EC² objective (Golovin, Krause & Ray, 2010) weights each pair of
distinct hypotheses by w(i,j) = p_i·p_j and asks questions that "cut" the
most weight. Total weight is

    W(p) = Σ_{i<j} p_i p_j = (1 − Σ_m p_m²) / 2

a monotone function of Σ p² = 2^{−H₂(p)}. So minimizing expected residual
pair weight is exactly maximizing expected reduction of the order-2 Rényi
exponential — Gini-impurity splitting, as in decision-tree induction (CART).
EC² matters because its objective is **adaptive submodular**, giving the
greedy policy a provable (ln(1/π_min) + 1) approximation factor to the
optimal adaptive plan even under noise — a guarantee plain InfoMax lacks.

### 2.2 Confidence annealing: α = 1 + odds

Shannon gain is the right objective for *compressing* uncertainty, but the
terminal objective is *identification* — max_m p_m, i.e. α = ∞. ARIA
interpolates with a one-line annealing rule:

    α(p) = min( α_max,  1 + p_max / (1 − p_max) )   ("order = 1 + MAP odds")

Near-uniform posterior ⇒ odds ≈ 0 ⇒ α ≈ 1: explore, maximize information.
Confident posterior ⇒ odds → ∞ ⇒ α → ∞: exploit, ask the question that most
decisively confirms or refutes the leader. The selection objective anneals
smoothly into the decision objective as the interaction approaches its end.

## 3. Non-myopic lookahead and the procrastination failure

Greedy selection is provably suboptimal in general (there are trees where
the best first question has zero myopic gain). ARIA therefore scores the
top-B myopic candidates by depth-2 expectimax.

**A subtle trap we hit and fixed.** The naive lookahead value
V(q) = G(q) + E_a[ max_{q'} G(q' | a) ] is correct for Shannon gains, which
telescope: G₁(q) + E[G₁(q')] = H₁(p) − E[H₁(p_final)]. Rényi gains with
α ≠ 1 (and *a fortiori* with α re-annealed per node) **do not telescope**.
Consequence: for a null question q₀ (gain ≈ 0) and a decisive question q*,
V(q₀) = 0 + E[G(q*)] can exceed V(q*) by ε — so the planner defers q*
forever, asking null questions while the posterior stalls ("procrastination").
We observed exactly this: a stuck posterior at 0.40 confidence for 8
consecutive near-zero-gain questions while the one decisive question sat
unasked.

**Fix.** Score each candidate by the *expected final entropy of the depth-2
posterior*, evaluated at the root's α for the whole subtree:

    V(q) = H_α(p) − E_{a}[ min_{q'} E_{a'}[ H_α(p_{a,a'}) ] ]

This objective is consistent by construction (it evaluates end states, so
"q now, q' later" and "q' now, q later" tie exactly), and a strict-improvement
tie-break then prefers the myopically stronger question. Cost:
O(B · Q · M) per selection — a few matrix products.

## 4. Fundamental limits

### 4.1 Channel-capacity converse

Each answer traverses a BSC(ε) with capacity C(ε) = 1 − h₂(ε) bits, where
h₂ is the binary entropy function. By Fano's inequality, any policy with
error probability δ satisfies

    E[#questions] ≥ ( (1−δ)·log₂ M − 1 ) / C(ε)  ≈  log₂ M / C(ε)

For M = 32, ε = 0.08: C = 0.598 bits/question ⇒ **≥ 8.4 questions** for
reliable identification. No algorithm — greedy, annealed, lookahead, or an
oracle — can beat this. It is the yardstick all results below are read against.

### 4.2 Identifiability ceiling

Distinct intents with similar rows of T cannot be separated by *any*
questioning strategy at finite noise. We measure the ceiling directly:
Bayes (MAP) accuracy after asking **all** Q questions. For the real 32-intent
space at ε = 0.08 this is **74.9%** (4000 trials). The ceiling is a property
of the question bank, not of any policy.

## 5. Empirical results (honest, with intervals)

Real space (M=32, Q=22, ε=8%, 2000 trials, 95% Wilson CIs on acc@5):

| policy | acc@3 | acc@5 | acc@8 | acc@12 |
|--------|-------|-------|-------|--------|
| aria (annealed+lookahead) | 19.7% | 40.1% | 60.8% | 68.8% |
| aria-1 (annealed, myopic) | 19.6% | 45.1% | 62.6% | 68.2% |
| shannon (greedy InfoMax)  | 19.6% | 45.5% | 63.2% | 72.6% |
| gini (Rényi-2 / EC²)      | 19.6% | 45.9% | 64.1% | 71.9% |
| random                    | 12.6% | 19.8% | 31.9% | 47.9% |
| fixed                     | 10.2% | 17.2% | 38.0% | 55.9% |

Synthetic scaling (ε=8%): at M=128 all informative policies tie; at M=1024
(1000 trials) aria led shannon at acc@12 on one seed (25.2% vs 21.0%) but the
gap fell inside overlapping CIs on a second seed (19.6% [17.3, 22.2] vs
17.4% [15.2, 19.9]). We report this as **no reliable separation**.

**Findings:**

1. *Optimized selection is the big win*: every informative policy roughly
   **doubles** accuracy over random/fixed ordering at small budgets
   (45% vs 17–20% at five questions). This is the core claim of the project,
   and it is decisive.
2. *Greedy Shannon is empirically near-optimal here*: at 12 questions it
   attains 72.6% against the 74.9% ceiling — **97% of the maximum achievable
   by any policy** — while the converse bound (8.4 questions) shows its
   budget is already near the information-theoretic floor. The sophisticated
   machinery (annealing, EC², lookahead) has ≤ 2 points of headroom by
   construction, and measures as a statistical tie. This *negative result is
   explained by the theory*: when a greedy policy sits this close to the
   converse bound and the identifiability ceiling, complexity cannot buy
   accuracy — only a richer question bank can.
3. *Aggressive exploitation can hurt*: full ARIA's early annealing +
   peak-seeking lookahead slightly lags at mid-budgets on the small space —
   with an often-wrong leader at q4–5, confirmation-directed questions lock
   in errors. Annealing is safe only once the leader is likely correct.
4. *Vectorization is where "optimized" pays*: 0.02 ms/selection at M=32
   (16× the pure-Python v1) and 10 ms at M=16,384 with Q=80 — the design
   scales four orders of magnitude beyond the demo space.

## 5.1 Contextual priors and learned history

The converse bound E[#questions] ≥ H(π)/C(ε) makes prior sharpening a
first-class optimization: every bit removed from the prior's entropy is
worth 1/C(ε) ≈ 1.67 questions at ε = 8%. The context subsystem
([intent_engine/context.py](intent_engine/context.py),
[intent_engine/prior.py](intent_engine/prior.py)) builds

    π(m | c) ∝ base(m) · Π_{t ∈ c} lift(t, m)

a log-linear product-of-experts over context tokens t (hour bucket, weekday/
weekend, running-app categories — all collected locally). Each lift blends a
hand-crafted likelihood ratio H with a Laplace-smoothed lift L learned from
the user's confirmed past sessions, geometrically:

    lift = H^{1−w} · L^{w},   w = n(m) / (n(m) + s)

a shrinkage estimator: with no history the hand-crafted model governs; as
sessions accumulate the data takes over. base(m) similarly blends uniform
with historical intent frequency.

Measured ([context_experiment.py](context_experiment.py), 800 trials, 8%
noise, and *deliberate model mismatch* — the world's true context lifts are
the hand-crafted ones perturbed by exp(N(0, 0.4)) per (token, intent), so
the hand-crafted model is systematically wrong and history must correct it):

| prior | bits gained | acc@3 | acc@5 | acc@8 |
|-------|------------|-------|-------|-------|
| uniform | 0.00 | 14.4% | 40.5% | 63.4% |
| hand-crafted context | 0.26 | 21.5% | 43.6% | 63.4% |
| + 100 learned sessions | 0.25 | 28.2% | 48.6% | 65.0% |
| + 400 learned sessions | 0.40 | 33.6% | 51.6% | 64.1% |
| + 1600 learned sessions | 0.49 | 34.8% | 50.0% | 65.8% |

Context **2.4×'s accuracy at three questions** and the learning curve
behaves exactly as the theory predicts: the benefit concentrates at small
question budgets (at 8 questions the answers dominate the prior and all
arms converge), and grows with history as the shrinkage weight shifts from
the mismatched hand-crafted model to the learned lifts.

## 6. Complexity

Per selection step (M intents, Q questions, beam B, depth 2):
myopic scoring O(M·Q); lookahead O(B·M·Q); posterior update O(M);
memory O(M·Q). All steps are dense matrix operations (numpy), no Python
loops over intents.

## 7. Limitations & extensions

- Users are simulated from the same likelihood model the engine assumes
  (well-specified case). Human answers are correlated and context-dependent.
- Questions are never repeated; for humans, re-asking yields correlated (not
  fresh) evidence, so repetition-coding gains do not apply.
- The bank is static. The ceiling analysis (§4.2) says the highest-leverage
  future work is *bank optimization*: choosing/learning questions that
  maximize minimum pairwise divergence between intent rows — a code-design
  problem (answers as adaptive error-correcting codewords).
- Non-uniform priors (time of day, user history) plug in directly and
  shrink H(π), proportionally shrinking the converse bound.

## 8. The one unreliable binary channel (OneBitOS)

The agent's interaction model sharpens the setting of §1: the user's *only*
output device is a binary channel that itself flips bits with probability
ε (a mis-firing switch, a blink classifier's error rate). Every observation
now passes through **two cascaded BSCs** — the human's answer channel
(rate r, from §1/personalization) and the transmission channel:

    r′ = r(1 − ε) + (1 − r)ε        (cascade of BSC(r) ∘ BSC(ε))

The two layers demand *different* treatments, and the difference is
information-theoretic, not stylistic:

- **Human noise is correlated across repeats** (§7): re-asking the same
  question yields the same misunderstanding, so repetition coding buys
  nothing. The only defense is the Bayesian likelihood, which §1 already
  provides. Hence ordinary intent questions are sent **uncoded**, with ε
  folded into the likelihood via the cascade formula — the engine simply
  operates on a slightly worse channel, and the converse bound of §4
  degrades gracefully to E[#questions] ≥ H(π)/C(r′).

- **Transmission noise is independent across repeats**: the switch's
  mis-fires are fresh coin flips, so repetition coding works exactly as
  Shannon says. Pivotal bits — the confirmation gating a plan's execution,
  where a single flip executes what the user refused — are decoded by a
  **sequential probability ratio test**: re-read until the posterior over
  the transmitted bit clears a target τ (default 0.99). The SPRT's error
  probability is ≈ 1 − τ regardless of ε, its expected cost is
  ≈ log(τ/(1−τ)) / D(1−ε‖ε) reads, and on a clean channel it degenerates
  to a single read. Reliability is bought only where a flip is expensive
  (cost-weighted coding); a wrong reversible bit is cheaper to *absorb*
  (posterior) or *undo* (⌫) than to prevent.

Free-text entry is source coding run in reverse: the system partitions the
alphabet by a character LM's mass and asks membership — the user's answer
sequence *is* a Shannon–Fano codeword for the string, costing ≈ H(char) + 1
bits per character instead of log₂|Σ|. Backspace and done are symbols *in*
the code (the repair path needs no side channel), and one-bit dictionary
completions are block codes on words. The finished string is sealed with
one SPRT-confirmed bit.

Measured end-to-end (channel_experiment.py; §5-style honest simulation
with 8% human noise): at ε = 0.20 the coded system completes 56% of tasks
vs 40% naive, with a **0.0% wrong-draft rate** across every ε tested
(naive grows to 1.7%), at ~30% extra bits. Failure degrades to inaction,
never to unwanted action — the property the safety layer (§ spec G) is
designed around.

## References

- Golovin, Krause, Ray (2010). *Near-Optimal Bayesian Active Learning with
  Noisy Observations* (EC²; adaptive submodularity guarantee).
- Cover & Thomas, *Elements of Information Theory* (BSC capacity, Fano).
- Rényi (1961). *On measures of entropy and information.*
- Nowak (2009). *Noisy generalized binary search.*
