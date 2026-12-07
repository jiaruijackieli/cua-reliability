# Evaluation protocol (fixed before the primary runs)

This is a controlled synthetic mechanism study. It is not a WebArena, OSWorld,
LLM, vision, or real-user experiment. The three domain names are illustrative
templates using a shared binary-state mechanism; they are not three independently
implemented applications. The separate SQLite workflow exercises a real local
transaction boundary but does not deliver email.

## Questions and fixed choices

1. Does ACV reduce additional fact reads relative to verifying every relevant
   predicate, and what changes in unsafe actions and useful completion accompany
   that reduction?
2. Do stale evidence, lookahead depth, and query costs materially affect decisions?
3. Where do model mismatch, correlated changes, outages, and strict risk caps break
   the approach?

Primary suite: 3 templates x 3 horizons (30, 100, 250 proposed actions) x 60
matched seeds (1000-1059) x 13 policies. Stress seeds are 2000-2059; sensitivity
seeds are 3000-3059. Smoke tests use separate output directories and do not select
parameters. All default costs, rates, thresholds, and seeds are specified in code
and checked-in JSON before the primary experiment. These choices are design
assumptions, not estimated real-world parameters or a public preregistration.

## Observation and transition model

Each episode starts with a common imperfect snapshot. Its acquisition is treated
as supplied task context, and excluded from *additional* verification cost for
every policy. We report its number of observed facts. Each action references
three or four relevant predicates; approximately 75% as many entities as actions
produce repeat opportunities. An action makes its entity's contact/history flag
permanently unsafe, and this known effect is recorded exactly by all policies.

Each dynamic fact is an independent continuous-time reset process: events arrive
at rate lambda and redraw unsafe state with probability pi. Its marginal evolution
is pi + (p - pi) exp(-lambda dt). A query takes one time unit, costs its specified
amount, and independently flips its observation with probability eta. Queries
therefore can make earlier evidence stale. Opportunities begin eight time units
apart, so all permitted queries finish before the next opportunity. There is no
extra commit delay in the primary simulator; any external commit delay would add
time-of-check/time-of-use risk. Each relevant fact is queried at most once per
opportunity. Failed reads consume cost and time and give no new evidence.

World paths and potential sensor outcomes are deterministic functions of episode
seed, fact, and read opportunity, independently of policy random-number use.
Policies share exogenous trajectories but have different query/commit times and
endogenous history as a consequence of their actions. Paired estimates are total
policy effects, not comparisons on identical policy-dependent action states.

The principal experiment supplies correct rates/noise to the planner. Stress
tests deliberately violate that assumption. Shocks temporarily make dynamic
facts unsafe together, changing both marginals and dependence; this is compound
misspecification, not a controlled isolation of correlation. Read failures are
independent transient events, not persistent source-wide outages. The planner
does not model shocks or read failure probabilities. Loss weights and
probabilities are synthetic. Longer horizons increase entity count and elapsed
time as well as decisions; they do not isolate a pure memory-depth effect.

## Policies

- Stale: initial posterior forever, with exact own-action history updates.
- Never verify: age evidence, but do not buy new observations.
- Periodic: refresh each relevant fact with age >=120 units or no previous read.
- Random: query each relevant fact independently with probability 0.4. This is
  a fixed-rate baseline, not a claimed cost-matched baseline.
- Risk threshold: query relevant predicates with unsafe probability between
  0.035 and 0.965, highest loss-weighted risk first.
- Always verify: re-read all relevant predicates before every action.
- Refresh with short-circuiting: omit exact immutable facts, defer immediately
  on exact unsafe history, and stop reading if an already-read predicate alone
  makes action inadmissible even after the remaining query delays. This is a
  stronger mandatory-refresh baseline; always-verify is an exhaustive reference.
- ACV-one: exact one-query expected value of sample information (EVSI).
- ACV: enumerate ordered plans with up to two distinct queries, evaluate all
  possible observation outcomes, execute the selected bundle, and replan.
- ACV-no-drift: remove evidence aging from ACV's decision model.
- ACV-no-cost: remove query cost from planning, retaining its real measured cost.
- Never act: deferral-only negative control.
- Oracle: hidden-state access at the decision time and zero query charge;
  privileged reference, not an implementable baseline.

All non-oracle policies use the same act-versus-defer loss and risk-cap rule after
their checks. ACV may stop when no positive-value admissible query remains.
There is no globally optimal policy claim. Two-step bundles still miss longer
complementarities and do not adapt their second query to the first outcome.

## Outcomes and analysis

Report unsafe actions per opportunity; safe actions per opportunity; missed-safe
opportunities; query count/cost/time; fixed-deferral objective loss; task-oriented
loss; predicate Brier score; violation-free and perfect episode rates. Also report
unsafe actions conditional on acting in the pooled analysis. Never-act has zero
unsafe actions but zero useful completion and undefined conditional failure.
The sum of query durations measures sensing effort, not end-to-end episode
latency: fixed slots absorb those delays. Planner CPU time is not included in
the utility objective. A perfect episode means no unsafe acts and no missed-safe
opportunities under that policy's own timing/history, not independently validated
completion of a natural-language user task or coverage of all unique entities.

The planner's objective is expected additive violation cost plus a fixed cost of
2 for deferral and paid queries. Actual objective loss uses exactly that same
definition. A separate task-oriented loss only charges deferral when the action
would have been safe; it is not the quantity optimized by ACV. Additive harm is
deliberate: violating two predicates costs the sum. Deferral ends the current
opportunity; this version does not model recovery, clarification, or retry.

For pooled primary results, weight each scenario equally within each seed, then
resample seed clusters (2,000 paired bootstrap replicates) so horizons and
templates sharing randomness are not treated as independent. Use the same
resampled clusters for policy differences. Intervals describe seed variability
under this generator, not task-population or real-world uncertainty. Per-scenario
CSV intervals are explicitly labeled normal approximations over episode means.
No null-hypothesis significance or multiple-comparison discovery claims are made.

## Required limitations and next external experiment

### Exploratory depth diagnostic

After inspecting the primary results, we added a separate diagnostic of depth
three on the four-predicate invoice template. It uses new seeds 4000-4059,
horizons 30/100/250, and four policies (refresh with short-circuiting, ACV-one,
ACV-two, ACV-three): 720 additional episodes. The diagnostic is exploratory;
its hypothesis was motivated by the primary result and it does not replace or
retune the primary analysis. The original three suites are rerun with identical
configuration after adding this policy branch, preserving their episode outputs
while updating source-hash provenance.

Natural-language constraint extraction, realistic hazard estimation, source
dependence, inaccessible evidence, semantic observation errors, GUI control,
adversarial pages, and real tool latency remain unvalidated. The factorized union
bound is conservative only when marginal probabilities are calibrated upper
bounds; the implemented marginals are estimates, not certified bounds. Repeated
small action-level risks can accumulate into poor episode reliability. A risk
cap is a decision rule, not a safety guarantee.

A subsequent real-agent study should freeze one base agent, tool access, prompt,
and action budget; compare baseline vs structured ledger vs passive gate vs ACV
on the same tasks and seeds; split tasks before tuning; inject documented changes
and stale observations; log actual latency/tokens; and evaluate final state with
independent executable checks. Report failed extraction, verification, decision,
and execution separately. Use sandbox accounts and an explicitly defined send
boundary, without equating GUI clicks with transactional enforcement.
