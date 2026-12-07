# Formal model and conditional guarantees

## 1. Preconditions and evidence

For a proposed action a at time t, let I(a) be its relevant constraint keys. Each
key i has a binary violation variable X_i(t): 1 means executing a would violate
that precondition. The requirement and its evidence are separate objects. A
requirement contains an entity-scoped predicate, authoritative source, loss L_i,
and transition/observation model. The ledger stores a posterior p_i at evidence
time tau_i, the last observation, and its provenance. Missing evidence begins at
a declared prior rather than defaulting to safe. Invalidation explicitly restores
that prior and records a reason.

The implementation represents current binary preconditions and an irreversible
action-history flag. It does not parse arbitrary natural language or implement a
general temporal-logic monitor. Conditions such as "never contact twice" are
compiled into a monotone history predicate by the workflow binding.

## 2. Aging and observation updates

Assume a two-state continuous-time Markov chain with safe-to-unsafe rate
lambda_i*pi_i and unsafe-to-safe rate lambda_i*(1-pi_i). Then:

```text
p_i(t) = pi_i + (p_i(tau_i) - pi_i) exp(-lambda_i (t - tau_i)).       (1)
```

The stationary probability pi_i and mixing rate lambda_i have different meanings.
Old evidence approaches a prior determined by the model; age is not itself an
error probability. Lambda=0 handles immutable facts. A known committed local
action updates its history flag exactly. Other facts can still change afterward.

For a symmetric binary sensor with error eta_i, let y=1 denote an unsafe reading.
The update at the actual completion time of the query is:

```text
P(y=1 | p) = p(1-eta) + (1-p)eta.
p' = p(1-eta) / [p(1-eta) + (1-p)eta]       if y=1,
p' = p eta / [p eta + (1-p)(1-eta)]          if y=0.                (2)
```

A query that fails supplies no observation. The current policy does not forecast
query failure probabilities; failure stress tests intentionally violate its
observation model. Impossible observations under a zero-probability prior and
perfect sensor raise an error rather than silently inventing a posterior.

## 3. Action gate and verification objective

At the planned commit time, the modeled additive violation loss and union bound
are:

```text
R(b,a) = sum_{i in I(a)} L_i p_i,
U(b,a) = min(1, sum_{i in I(a)} p_i).                              (3)
```

The additive expectation requires no independence. The union inequality also
requires no independence if the marginals are correct. However, the implemented
joint observation-branch weights assume factorized states and independent
sensor errors. Positive correlation and wrong marginals can invalidate those
predictions.

Let D be the fixed deferral cost. With optional cap epsilon, define terminal loss:

```text
g(b) = min(R(b,a), D)   if U(b,a) <= epsilon,
g(b) = D               otherwise.                               (4)
```

Without a cap, the first case always applies. Action latency is included by
predicting every relevant marginal to the actual commit time before (3)-(4).
An action with a known violated precondition exceeds any cap below one. For
hard prohibitions in external workflows, use an explicit execution safeguard;
the optional economic rule alone is not a substitute for one.

For an ordered bundle Q of distinct queries, sum its query costs and enumerate
every possible observation sequence y. All facts age during each query, and the
queried fact is updated at its own completion time. Its expected net value is:

```text
C(Q) = sum_{q in Q} c_q,
V(Q | b) = g(b) - [C(Q) + sum_y P(y | b,Q) g(b_after(Q,y))].        (5)
```

Choose the highest positive V among bundles of size at most d. Otherwise select
the lower-loss admissible terminal choice. Ties are deterministic. V is expected
decision improvement, not entropy reduction. A reading can greatly reduce
uncertainty without affecting whether to act or defer; it then has no decision
value. Query delay can make information acquisition harmful even with zero
monetary query cost.

```text
repeat:
    identify relevant constraints for the proposed action
    predict their unsafe probabilities to now
    score admissible act/defer without a query
    for every ordered query bundle of 1..d unread relevant constraints:
        recursively integrate noisy observations and elapsed query times
        add query cost to expected terminal loss
    if an enumerated bundle improves on the terminal decision:
        execute its ordered reads and update timestamped evidence
    else:
        return act or defer
```

The simulator executes the whole chosen bundle before replanning. This is a
non-adaptive query plan within each bundle; its second query is not conditioned
on the first result. Across bundles the controller does replan. It queries each
fact at most once per opportunity. These choices bound sensing loops but can
waste a second query when the first already determines deferral.

For K relevant constraints and depth d, there are sum_{j=1}^d K!/(K-j)! ordered
bundles and up to 2^j observation leaves per bundle. A direct implementation
costs O(K * sum_j [K!/(K-j)!] * 2^j) arithmetic operations for fixed d, with
O(K*d) working branch state aside from the ledger. This version caps d at 3 and
uses d=2 in the principal policy. Runtime measurements charge query costs, not
planner CPU cost; large-K scaling remains an engineering limit.

Depth two can recover complementary queries missed by one-step EVSI. For
example, if two independent predicates each have unsafe probability 0.5, only
two perfect readings together can permit an action under a 0.1 cap. Reading one
leaves the other at 0.5 and cannot change the terminal choice. With cheap enough
reads, their bundle has positive value. This is tested in `tests/test_core.py`.
It does not imply global optimality: depth three, adaptive trees, waiting,
recovery, changing future opportunities, and non-factorized beliefs are omitted.

## 4. Conditional risk propositions

**Per-action proposition.** Suppose u_i is a valid conditional upper bound on
P(X_i=1 | all information at execution), includes state changes during commit
latency, and covers every relevant constraint. If sum_i u_i <= epsilon, the
conditional probability that the executed action violates any constraint is at
most epsilon. This follows immediately from the union bound. No independence is
needed. Missing constraints, wrong entity bindings, or incorrectly timed facts
break the premise.

**Episode proposition.** Let V_t be the event that executed opportunity t violates
a constraint, and let F_t include all information used for the action decision.
Suppose P(V_t | F_t) <= epsilon_t, where predictable nonnegative budgets satisfy
sum_t epsilon_t <= delta almost surely. Then:

```text
P(any V_t) <= sum_t E[P(V_t | F_t)] <= E[sum_t epsilon_t] <= delta. (6)
```

Adaptive decisions and dependent errors do not invalidate this argument when
the conditional bounds remain valid. Skipped opportunities have V_t=false. With
a fixed budget epsilon for T opportunities, the bound is min(1,T*epsilon), which
is uninformative for the primary configuration epsilon=0.1 and T>=30.

The current program uses **estimated probabilities, not certified upper bounds**.
Neither proposition supplies a real-world guarantee for this implementation.
The primary experiment also does not allocate a total episode risk budget. Its
violation-free episode metric is empirical, not guaranteed by the per-action
gate. Calibrating conservative conditional bounds and learning a useful episode
risk allocation remain future work.

## 5. Execution semantics

Verification scheduling and atomic execution are distinct. A check can establish
a fact at one moment without preventing a change before the write. The SQLite
workflow obtains a deterministic local guarantee because submission, extension,
history checks, and outbox insertion occur in one serialized transaction.
Assignment/student uniqueness prevents duplicate local outbox rows. This does
not establish exactly-once remote delivery. Ambiguous responses are retained
and reconciled; the generic pending journal is process-local, while SQLite
uniqueness can persist in a file-backed database.

The simulator intentionally has no such final atomic truth guard, so scheduler
errors remain observable. Adding an oracle execution check to every synthetic
action would hide the effect being studied.
