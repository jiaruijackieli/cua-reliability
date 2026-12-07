# Constraint Closure Planning

Stability-aware verification for long-horizon computer-use agents. Finish every action that can change
a constraint, then verify it once, at the point where it becomes stable. Reorder actions so that
stable point comes as early as possible. Reopen the constraint if a later action can change it again.

## Layout

This directory is kept separate from the OSWorld benchmark checkout (`../OSWorld`). Run `./fetch_vendor.sh`
once to pull the pinned Pointer and UI-Mate modules into `vendor/` (not checked in).

```
research/
  constraint_closure/   the package: graph, optimizer, closure (ledger), planner, prompts, and two agents:
                        open_agent.py (open models via vLLM, UI-Mate harness) and agent.py (Claude, optional)
    bench/              ClosureBench: the graph-generation benchmark (gold graphs + scorer)
    sim/                policy simulator and experiments E1-E4 (not part of ClosureBench)
  tests/                unit tests, seeded property tests, golden simulator regression
  scripts/              osworld_closure.py (OSWorld runner for open models, on top of osworld_baseline.py)
                        run_closure_shard.sh (GPU host: serve one model with vLLM, run several policies)
                        closure_report.py (compares OSWorld runs, paired McNemar tests)
                        calibrate.py (estimates simulator parameters from OSWorld runs)
  closure_bench/        ClosureBench results (graphgen.md/json) and cached LLM graphs
  sim_results/          simulator report and results.json (pareto.png: from the removed baseline arms)
  pointer_harness/      Pointer's gate + milestone planner re-implemented for an open-model executor (OSWorld)
  hab_pointer/          the same harness ported to HealthAdminBench, plus the GUI-observer variants
  hab_casefile/         casefile architecture for HAB: harvest evidence, draft a work order, audit, then execute
  long_horizon/         long-horizon failure study: does recall of earlier steps decay as context grows
  HAB_failure_analysis/ per-task failure write-ups for the HAB runs
  results/              compact summaries (report.md / NOTES.md) for every OSWorld and HAB run
  vendor/               pinned third-party modules, fetched by fetch_vendor.sh
```

Experiments use open models served by vLLM on the EC2 GPU host (Qwen3.8-27B, Qwen3.5-9B, UI-Mate-9B), through an
OpenAI-compatible endpoint. `OpenClosureAgent` (`open_agent.py`) adds the planner, ledger and gates to the
UI-Mate harness of the open-model baseline (`scripts/osworld_baseline.py`), so a closure run differs from the
baseline run of the same model only by the closure layer. The code runs in OSWorld's uv environment with
`research` and `research/vendor` on `PYTHONPATH`.

Claude remains available as an option: `ConstraintClosureAgent` (`agent.py`) subclasses OSWorld's
`AnthropicAgent`, and the planner and benchmarks accept `--api-provider bedrock|anthropic|vertex`. OSWorld has two
small hooks for it: the `--verification_policy` flags in `scripts/python/run_multienv_claude.py` (the import only
happens when a policy is set), and a `save_closure_report` call in `lib_run_single.py`, which both agents use.

```
task ─► LLM planner ─► constraints (weighted) + actions          planner.py  (stage 1)
     ─► LLM dependency graph generator ─► requires + D(a,c)      planner.py  (stage 2)
     ─► Constraint closure optimizer ─► action order             optimizer.py
     ─► scheduler ─► VERIFY at each closure point                closure.build_schedule
     ─► executor + ledger: R_c, verify, reopen, commit gate      closure.ClosureLedger, agent.py
```

## Definitions (graph.py)

- `D(a,c) = 1` when action `a` can change whether constraint `c` holds (`Action.affects`).
- `R_c` is the number of unfinished planned actions with `D(a,c) = 1`. The constraint is **closed** when `R_c = 0`.
- The closure point is `K_c(P) = max{pos_P(a) : D(a,c) = 1}`, or 0 if no action can change `c`.
- The objective is `min_P Σ_c w_c K_c(P)`, subject to the prerequisite graph. Commit gates add edges:
  every writer of `c` must run before an irreversible action that requires `c`.

## Orderings (optimizer.py)

| name | what it does |
|---|---|
| `planner` | Keeps the LLM's order, with minimal repair so prerequisites hold |
| `gain` | ClosureFirst greedy: `Gain(a) = Σ w_c / R_c` over the open constraints `a` affects |
| `gain_bonus` | The proposal's rule: `gain` plus `w_c` for every constraint that `a` closes (`R_c = 1`) |
| `ratio` | Sidney-style batching. Repeatedly runs the cheapest set of actions that closes constraints (writers plus their unfinished prerequisites), ranked by closed weight / set size |
| `ratio_ls` (default) | `ratio`, followed by insertion local search on the objective |
| `optimal` | Exact DP over prerequisite-closed action sets, feasible up to about 20 relevant actions. Only the reference for E1 and the tests, not a policy ordering |

Actions that neither change a constraint nor are prerequisites of one never delay a closure, so every
ordering runs them last.

## Verification policies (closure.py)

| policy | order | when it verifies | gates |
|---|---|---|---|
| `none` | planner | never (the plain baseline agent: `osworld_baseline.py`, or `AnthropicAgent` for Claude) | – |
| `closurefirst` | ClosureFirst | at closure points | commits + completion |

The OSWorld run script also takes `pointer` (Pointer's gate + planner harness, `pointer_harness/`) as a third arm.
The baseline arms `end`, `periodic`, `after_change`, `llm`, `closure_detect` and `optimal` were removed on
2026-10-27; their simulator results are still in `sim_results/`.

Under closurefirst the ledger does four things:
- It rejects verification while `R_c > 0`, because the result would go stale.
- It refuses, unless forced, to start a step that would reopen a VERIFIED constraint.
- It blocks irreversible actions whose required constraints are unverified.
- It blocks task completion until every constraint is VERIFIED.

**Online edge learning:** if a VERIFIED constraint later fails a check, and no step believed to affect it
ran in between, the graph missed an edge. Every step finished since that verification is added as a writer
of the constraint. `report_change` during an active step does the same for that step. Learned edges are
logged in `closure.json` (`learned_edges` event and metric).

**Ledger-only turns:** a reply containing only `closure_ledger` calls doesn't change the screen. The agent
answers it in-process with the same screenshot instead of spending an environment step, up to 3 per step.
The count is recorded as `ledger_only_turns`, so the extra LLM calls stay visible.

**Dynamic reopening:** `add_step(description, affects)` inserts unplanned work. Starting a step that
can change a verified constraint moves it from VERIFIED back to OPEN, and the constraint is verified
again when it closes. `ClosureLedger(reopen=False)` is the ablation that keeps the stale verification.

## Running on OSWorld

Open models (default). The ledger is a second function next to `computer_use`, in the harness's XML
tool-call format, and its replies come back in the next `<tool_response>`. A turn of only ledger calls, or a
gated `finished`, is answered in-process with the same screenshot, as in the Claude agent.

```bash
# on the GPU host: serve the model, smoke-test the harness and the planner, then run the policies in turn
POLICIES="none closurefirst pointer" ~/research/scripts/run_closure_shard.sh closure-multi30-MMDD \
    "Qwen3.8-27B Qwen/Qwen3.8-27B 1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0"   # desktops per GPU fixed per model: vms_per_gpu.sh
#   EXTRA="--graph-samples 3 --graph-review"   recall-biased graph: union of 3 samples + missing-edge review
#   TASKS="id1 id2"                            subset of pilot_multi30.json (default: task_order.json, longest first)
#   POLICIES="none closurefirst" PARALLEL=1     baseline and closure arms at once against the one server

# one policy against a running endpoint
~/OSWorld/.venv/bin/python ~/research/scripts/osworld_closure.py --policy closurefirst --model Qwen3.8-27B \
    --base-url http://127.0.0.1:8000/v1 --result-dir ~/OSWorld/results/RUN --num-envs 8
#   --closure-rule ratio_ls  --no-closure-reopen  --no-planner-thinking
#   --smoke (plans a toy task)
#   planner + graph generator: Claude Sonnet 5.5 on Bedrock by default (--planner-effort high);
#   --planner-provider openai [--planner-model NAME --planner-base-url URL] plans with an open model instead

# policy none is the baseline run of the same model (osworld_baseline.py, same harness and settings)
python research/scripts/closure_report.py BASELINE_DIR/MODEL RUN/closurefirst/MODEL ...
python3 research/scripts/calibrate.py RUN_DIR ...  # p_err, p_miss upper bound, learned edges -> simulator command
```

Claude (optional), on the CPU runner:

```bash
cd OSWorld && PYTHONPATH=.:../research uv run python scripts/python/run_multienv_claude.py --verification_policy closurefirst ...
POLICY=closurefirst MODEL=... ~/run_eval_claude.sh
```

Each task writes `closure.json` with the graph, the schedule, every ledger event and these metrics:
verifications, stale verification rate, reopenings, premature checks rejected, commit and completion
blocks, unplanned steps, and closure cost against the planner's order.

## ClosureBench: dependency-graph generation (bench/)

ClosureBench measures one thing: how well a model generates the dependency graphs that closure planning
runs on. Each item gives the model a task, its constraints and its planned actions (descriptions and
kinds only). The model must output, for every action,
- `requires`: the actions that must finish before it (the prerequisite graph), and
- `affects`: the constraints it can change (D(a, c)).

This is exactly stage 2 of the agent's planner (`planner.generate_graph`). Predictions are scored against
hand-labeled gold graphs. No simulation is involved.

**Items** (`bench/scenarios.py`): 8 computer-use tasks with gold graphs (spreadsheet+email, report, flight
booking, file cleanup, slide deck, git, shopping, calendar). The listed action order is a legal, natural
planner order.

**Metrics** (`bench/graphgen_eval.py`):

| metric | meaning |
|---|---|
| D P / R / F1 | D edge precision, recall and F1, averaged over scenarios. `D F1 (micro)` pools all edges |
| prereq P / R / F1 | on the transitive closure of `requires` (A1→A2→A3 counts A1→A3) |
| complete writers | share of constraints for which every gold writer is predicted |
| premature closures | share of constraints whose closure point on the predicted graph comes before the gold one in the listed order, so a check there would go stale |
| exact D | share of scenarios whose predicted D equals the gold D exactly |

Missed and spurious D edges are listed per scenario in `graphgen.json`. Constraint gates (`required_for`)
come from planner stage 1, so the gold ones are kept.

**Variants:** `unionK` keeps D edges from any of K samples, `voteK` keeps edges from a majority, and `+review`
adds an LLM pass that only adds missing edges. Every sample and review is cached in `closure_bench/llm_cache`,
so rescoring makes no API calls.

```bash
cd research
PYTHONPATH=.:../OSWorld uv run --project ../OSWorld python -m constraint_closure.bench \
    --models Qwen3.8-27B --base-url http://127.0.0.1:8000/v1 --out closure_bench \
    --variants base union3 vote3 union5 review union3+review
#   --no-thinking   disables Qwen's <think> phase (cached and reported as MODEL-nothink)
```

Results go to `closure_bench/graphgen.md` and `graphgen.json`.

## Policy simulator (sim/, not part of ClosureBench)

A ground-truth simulator measures the policy metrics that cannot be observed on OSWorld. It uses the
ClosureBench gold graphs as realistic tasks, but it evaluates verification policies, not graph generation.

- **World.** The world follows the true graph, while the agent plans with a believed graph (the LLM's, possibly wrong).
- **Violations.** An action breaks each constraint it truly affects with probability `p_err`. The break persists until repaired.
- **Verifier.** A check misses a real violation with probability `p_miss`. There are no false alarms.
- **Repair.** Detecting a violation means redoing the culprit action plus every already-executed action downstream of it.
- **Replanning.** With probability `p_replan`, an unplanned action that can change a random constraint is inserted.
- **Irreversible actions.** Running one while a required constraint is violated loses that constraint permanently.

Besides the gold scenarios, `sim/synthetic.py` makes random tasks with controllable length, number of constraints
and number of intermediate irreversible actions.

```bash
cd research
PYTHONPATH=.:../OSWorld uv run --project ../OSWorld python -m constraint_closure.sim.experiments --out sim_results
```

Simulator knobs beyond the above (`SimConfig`):
- `miss_corr`: re-checking the same violation reuses the first outcome with this probability. Models an LLM verifier repeating its own mistake. The per-check miss rate stays `p_miss`.
- `closure_checks`: number of checks at the closure point.
- `progress_every`: a progress check after every k-th writer of a still-open constraint. A pass doesn't verify it.

Policy names in `experiments.py` take `+`-separated variants: `closurefirst+prog4+checks2`, `closurefirst+noreopen`.

The `experiments` run writes `results.json` and `report.md` to `sim_results/`:
- **E1:** closure optimality of every rule against the exact optimum.
- **E2:** none vs closurefirst on the scenarios and on synthetic tasks.
- **E3:** ablations: reopening, missed and spurious D edges, task length, number of constraints, intermediate irreversible actions, and scoring rule.
- **E4:** hybrids on long tasks, a p_err × p_miss grid, and correlated verifier misses. `--experiments e4` runs only E4 and merges it into the existing `results.json`.

## Tests

```bash
cd research && PYTHONPATH=.:../OSWorld uv run --project ../OSWorld python -m unittest discover -s tests
UPDATE_GOLDEN=1 ... python -m unittest tests/test_properties.py   # after an intended simulator change
```

## Limitations

- The agent knows which constraint a click affects only through the step it has declared active.
  Mutating actions taken with no active step are counted, but they don't reopen anything.
- closurefirst verifies each constraint once. With a fallible verifier, the removed `after_change` arm's
  repeated checks caught more missed violations, at about 3x the verification calls (simulator E2, before 10-27).
- Missed D edges are the dominant failure mode. A missing edge closes a constraint too early, and a later
  change slips through. LLMs mostly miss indirect effects, such as an edit making an exported PDF stale.
  Union-of-3 plus review targets this. The review prompt was written against the same 8 scenarios it is
  scored on, so its effect on open models has to be measured, ideally on a held-out labeled set.
- In simulation, reordering (closurefirst vs the removed closure_detect arm) roughly halved detection delay.
  Its effect on success was within ±5 points in every length × irreversible-actions cell tested (E4, before
  10-27). The simulator's repair cost barely grows with delay, so whether reordering pays depends on how real
  repair cost scales.
- `+checks2` beat the removed `periodic` arm at equal verify calls only when verifier misses were independent. At
  `miss_corr=0.9` the advantage is gone. How correlated real misses are has to be measured on real runs.
- `progress_every` assumes a partial check can catch a mistake before the constraint closes. The OSWorld
  agent doesn't implement progress checks yet.
