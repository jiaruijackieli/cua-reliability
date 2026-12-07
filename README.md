# Computer-use agent reliability

Computer-use agents (models that drive a desktop or browser from screenshots) are
pretty good at short tasks and fall apart on long ones. When I looked at why, most
failures were not "the model is too dumb". They were the agent checking something
and then changing it afterwards, saying it was done when it wasn't, trusting a note
it wrote twenty steps ago, or getting stuck copying its own last message.

This repo is the work I did on that problem from August to December 2026: harnesses
and planners on top of open models (mostly Qwen3.8-27B served with vLLM), evaluated
on OSWorld, OSWorld 2.x and HealthAdminBench, plus a few smaller side projects that
attack the same problem from different angles.

## What's in here

| Directory | What it is |
|---|---|
| `research/constraint_closure/` | **Constraint closure planning.** Reorder a plan so each constraint stops changing as early as possible, then verify it once at that point. Includes ClosureBench (dependency-graph generation) and a policy simulator. |
| `research/pointer_harness/` | Pointer's gate + milestone planner, re-implemented so an open model can be the executor on OSWorld. |
| `research/hab_pointer/` | The same harness ported to HealthAdminBench, a ClosureFirst planner for HAB, and observer variants that split "looking at the screen" from "thinking". |
| `research/hab_casefile/` | **Casefile** architecture for HAB: harvest evidence into a case file, draft a work order (3 drafts + reconcile + review), audit it, then execute. |
| `research/long_horizon/` | A study testing whether agents fail on long tasks because retrieval decays as context grows. (Short answer: no.) |
| `research/scripts/`, `research/tests/` | Benchmark runners, report generators, unit and property tests. |
| `research/results/` | Compact report/notes for every run. Raw trajectories and screenshots are not checked in. |
| `infra/` | AWS scripts: provisioning GPU/CPU hosts, pushing code, running shards, collecting results, auto-shutdown. |
| `ega/` | **Environment-Grounded Amnesia.** An agent that throws away its own history on purpose and re-derives its situation from the screen. WebArena / WorkArena / MiniWoB++ via BrowserGym. |
| `active_verification/` | **Active constraint verification.** Decide which preconditions are worth re-checking before an action, given that evidence goes stale. Synthetic study + SQLite outbox demo. |
| `intent_inference/` | Figuring out what a user wants through yes/no questions only (one-bit channel), with an agent loop that acts as soon as all likely intents agree on the next step. |

Each of `ega/`, `active_verification/`, `intent_inference/` and `research/` has its
own README with more detail.

## Results worth knowing

All OSWorld numbers are on the same 30 `multi_apps` tasks, one trial per task, 50
steps. "Score" is the benchmark's mean score; "solved" is score 1.0.

**OSWorld baseline (UI-Mate harness, instruction only)**

| Model | Mean score |
|---|---:|
| Qwen3.5-9B | 16.5% |
| UI-Mate-9B | 30.0% |
| Qwen3.8-27B | 59.6% |

**Pointer harness with Qwen3.8-27B as executor** (Sonnet 5.5 gate/planner): 89.1%
mean, 23/30 solved. On the 23 tasks both arms finished, 85.8% vs 64.6% for the
baseline. Paired McNemar on solved tasks: 6 only-pointer vs 1 only-baseline, p = 0.125,
so with 30 tasks it's a strong trend but not significant.

**ClosureFirst on OSWorld** didn't get a clean comparison. In the first multi-task
run every closurefirst failure ended on a prose-only turn with no tool call, and
the parse-failure rate was 1.8% vs 0.2–0.3% for the baseline (Fisher p = 0.008).
My guess is that legal ledger-only turns teach the model that a turn without an
action is fine. Verification also rubber-stamped: 8/8 checks passed.

**OSWorld 2.x (osworld-v2.1), 10 tasks, 500-step budget:** Pointer 61.1% (3 solved),
ClosureFirst 63.6% (4 solved).

**HealthAdminBench, same 10 tasks** (subtask score / fully solved):

| Arm | Score | Solved |
|---|---:|---:|
| Pointer (first port) | 91.0% | 4/10 |
| Pointer (with HAB's benchmark-date line) | 96.3% | 7/10 |
| ClosureFirst, HAB-tuned | 91.0% | 5/10 |
| Observer: text-only Qwen thinker + UI-Mate-9B describing the screen | 17.8% | 0/10 |
| Observer-both: executor keeps the screenshot, plus the observer's report | 94.1% | 6/10 |
| Observer-lead: understands from the report, uses the screenshot to aim | 95.3% | 6/10 |
| Casefile, Opus 5.5 in every role | 99.0% | 9/10 |

Taking the screenshot away from the thinker was a disaster. Adding a describer on
top of it didn't hurt but didn't clearly help either. The casefile architecture was
the most accurate but cost about $3.29/task. On the harder dev20 split it solved
12/20 (92.0% subtask). The all-Qwen version solved 12/19 scored tasks (85.8%), but
it was slow, around 125 min per task.

**Long-horizon study:** across 170 labeled OSWorld episodes, the decisive cause of
the 61 failed baseline episodes was execution obstacles (19), wrong plan or knowledge
(17), and memory problems (15). Memory events don't increase with context length.
The memory failures that do happen are short-range self-copying (loops, copy drift),
not long-range retrieval misses. A controlled probe on four models agreed.

**ClosureBench:** Sonnet 5.5 generates dependency graphs with D-edge F1 0.94 and no
premature closures on the 8 gold scenarios. Adding a "find missing edges" review pass
raises recall to 0.99 but drops precision to 0.72.

**EGA on hard MiniWoB++** (Haiku 4.5, 10 tasks x 5 seeds): 30/50 for full history,
EGA and adaptive EGA alike. MiniWoB episodes are too short for stale beliefs to
matter, so this doesn't test the idea. WebArena is the real test and hasn't been run.

**ACV (synthetic):** depth-2 ACV reads about 43% fewer facts than the strongest
refresh baseline with fewer unsafe actions but also fewer completions. Objective
loss is tied.

## Setup

The research code expects the benchmark checkouts to sit next to `research/`:

```bash
git clone https://github.com/xlang-ai/OSWorld
cd OSWorld && git checkout b138d348 && git apply ../research/osworld/osworld-hooks.patch && uv sync && cd ..
git clone https://github.com/som-shahlab/health-admin-bench HealthAdminBench   # I used b88844c
git clone https://github.com/xlang-ai/OSWorld-V2                               # release osworld-v2.1
research/fetch_vendor.sh   # pinned Pointer + UI-Mate modules into research/vendor/
```

`osworld-hooks.patch` holds my changes to OSWorld: the `--verification_policy` flags
in `run_multienv_claude.py`, a `save_closure_report` hook in `lib_run_single.py`,
Haiku 4.5 model ids, the task lists (`pilot_multi30.json`) and the client VM instance type.

Models are served with vLLM on an EC2 GPU host behind an OpenAI-compatible endpoint.
The planner and gate roles call Claude through Bedrock. The `infra/` scripts read AWS
settings from `OSWorld/.env` and per-run host info from small JSON files. See
`infra/examples/` for their shape, and set `AWS_SUBNET_ID(S)` and
`AWS_SECURITY_GROUP_ID` for your own VPC.

## Tests

```bash
# research (inside OSWorld's environment)
cd research && PYTHONPATH=.:vendor:../OSWorld ../OSWorld/.venv/bin/python -m pytest -q tests

cd ega && python -m pytest -q tests
cd active_verification && python3 -m unittest discover -s tests
cd intent_inference && python -m unittest tests      # needs numpy
```

## Credits

Built on OSWorld, OSWorld 2.x, HealthAdminBench, BrowserGym, Pointer's OSWorld agent
and Tencent's UI-Mate (both Apache-2.0, fetched at pinned commits by
`research/fetch_vendor.sh`).
