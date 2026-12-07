# EGA: Environment-Grounded Amnesia

A computer-use agent architecture that **deliberately throws away its accumulated
reasoning and trajectory history** and forces the agent to work out its current
situation again from the observable environment.

**Hypothesis.** Wrong assumptions, stale observations and reasoning errors carried in
an agent's history can last for the whole trajectory. If the agent periodically
forgets and re-grounds itself in what it can actually see, those errors can't
persist, so long-horizon reliability should improve.

## Architecture

```
            ┌──────────────── immutable goal ────────────────┐
            ▼                                                │
 ┌─────────────────────┐   trigger fires    ┌────────────────┴──────┐
 │ epoch k (one fresh  │ ─────────────────► │ AMNESIA: discard the  │
 │ model context)      │                    │ entire context        │
 │                     │                    └────────────┬──────────┘
 │ 1. RECONSTRUCT      │ ◄── seed = goal + current screen │
 │    observation      │       (nothing else)            │
 │    tools only       │ ◄───────────────────────────────┘
 │    → report_situation (grounded claims + evidence)
 │ 2. ACT              │
 │    all tools        │ ── task_complete ──► amnesic verification epoch
 └─────────────────────┘                     (a fresh context must confirm without changing anything)
            ▲ observe / act
            ▼
 ┌─────────────────────┐
 │    ENVIRONMENT      │  the only durable state
 └─────────────────────┘
```

| Component | File | Role |
|---|---|---|
| Runner | [ega/runner.py](ega/runner.py) | Owns every memory decision: epochs, phases, read-only enforcement, completion verification, traces |
| Memory policies | [ega/memory.py](ega/memory.py) | `EGA` plus the baselines `FullHistory`, `SlidingWindow`, `SummaryCarryover` |
| Amnesia triggers | [ega/memory.py](ega/memory.py) | `EveryN` (turns), `EveryNActions` (environment actions), `OnError`, `OnStall`, `OnContextTokens`, `OnCheckpoint`, combined with `AnyOf` |
| Adaptive Epistemic Forgetting | [ega/memory.py](ega/memory.py), [ega/epistemic.py](ega/epistemic.py) | `AdaptiveForgetting`: forgets when the expected cost of stale beliefs reaches the cost of reconstruction, learning both online. `ViewMemory`: the runner's change detection that supplies the evidence |
| Prompts / control tools | [ega/prompts.py](ega/prompts.py) | `report_situation`, `task_complete`, `checkpoint`; system prompt; seed rendering |
| Chat agent | [ega/agents/chat.py](ega/agents/chat.py) | Qwen3-32B, gpt-oss-20b, Qwen3-14B (or any model) behind an OpenAI-compatible Chat Completions endpoint. One epoch is one conversation (append-only); amnesia starts a new one |
| BrowserGymEnv | [ega/envs/browser/env.py](ega/envs/browser/env.py) | A WebArena, WorkArena or MiniWoB++ task as an EGA environment: one observation and action format for all three, graded by each task's official evaluator |
| Benchmarks | [ega/envs/browser/benchmarks.py](ega/envs/browser/benchmarks.py) | The three benchmarks: action sets, step budgets, how state changes are detected, WebArena task configs and resets, MiniWoB setup |
| Browser tools | [ega/envs/browser/tools.py](ega/envs/browser/tools.py) | Strict-schema tools compiled to BrowserGym actions; observation tools vs action tools |

### Design decisions

- **The only thing that crosses an amnesia boundary is the goal.** The system prompt
  and tool list stay fixed for the whole run, so prompt caching keeps working across
  epochs. Nothing the agent wrote, read, or decided carries over. (`ega+hint` is an
  ablation that passes the previous situation report forward, clearly labelled as
  unverified.)
- **Reconstruction is enforced, not just suggested.** Until the agent calls
  `report_situation`, the runner rejects any tool the environment marks as
  state-changing. The report has to cite evidence for each item it claims is done,
  and the runner scores it against ground truth (`report_prec`).
- **Completion is checked by a fresh context.** `task_complete` triggers a new
  amnesic epoch. The claim is accepted only when a context with no memory of the
  work reconstructs the situation and confirms it without changing anything. This
  targets the most expensive long-horizon failure: confidently declaring victory too
  early.
- **Answers are graded only after that check.** On WebArena the final answer goes in
  `task_complete`, not in a chat message (WebArena's stop action, which would end the
  episode at once). The runner hands the accepted claim's answer to the official
  evaluator, so under `ega` the answer graded is the one a fresh context confirmed.
- **Fits the API naturally.** Within an epoch, history is append-only, which keeps
  replayed thinking blocks and the prompt cache valid. Amnesia starts a brand-new
  conversation rather than editing an old one.
- **Triggers are composable.** Periodic forgetting is the core schedule. Errors,
  stalls (screen unchanged or the same action repeated), context size, and
  agent-declared milestones (`checkpoint`) are extra reasons to forget.

### Baselines

| Policy | What crosses the context boundary |
|---|---|
| `full` | Everything (never resets) |
| `window` | The last k actions and results, verbatim |
| `summary` | A summary the agent writes itself, on the same trigger schedule as EGA. This is the key control: same forgetting points, but the agent's beliefs survive |
| `ega-noverify` | Goal only; no amnesic completion check |
| `ega` | Goal only, plus the amnesic completion check |
| `aef-noverify` | Like `ega-noverify`, on the adaptive schedule |
| `aef` | Like `ega`, on the adaptive schedule (see below) |

## Adaptive Epistemic Forgetting (AEF)

EGA's fixed schedule (`interval:N`, `actions:N`) forgets just as often in a world
that never changes as in one that changes all the time. AEF instead forgets when the
context's beliefs have probably gone stale. `aef` is EGA with that one change: the
amnesia, reconstruction and completion check are the same. The agent sees nothing
different; only the timing of resets changes.

**Rule.** A context's beliefs go stale at an unknown rate λ per environment step. A
belief that went stale *u* steps after the context was grounded has misled it for
*a − u* steps by belief age *a*. So the *epistemic debt* (actions wasted acting on stale
beliefs) grows as `D(a) = cost·λ·a(a+1)/2`. A reset clears the debt but costs a
reconstruction of *R* actions. AEF resets when `D ≥ R`. This is the age-replacement
rule from maintenance theory. With constant λ it gives epochs of about
`sqrt(2R / (cost·λ))` acting steps:

- volatile worlds get short epochs and stable worlds long ones;
- expensive reconstructions happen less often.

**Learning λ and R.** Neither is known in advance; both are learned during the episode:

- **λ** has a Gamma prior (mean 0.02 per step, worth 50 steps of evidence). It is
  updated from three kinds of evidence, all collected by the runner without asking the
  model anything:
  - **Surprises.** The runner remembers what every view looked like the last time any
    context read it ([ega/epistemic.py](ega/epistemic.py)). A view that changes when
    nothing the agent did since could explain it means whoever read the old version
    now holds a stale belief. Environments name their views (`Environment.view`) and
    say which views an action may change (`Environment.mutation_scope`), so the
    agent's own work never counts.
    - *Inherited* surprises are found during reconstruction: stale beliefs a
      forgotten context would have kept acting on.
    - *Live* surprises are caught by the context that held the belief. A live surprise
      in the act phase also adds R/2 to the debt directly, since its other beliefs may
      be stale too.

    The benchmarks don't name views: their pages needn't render the same twice
    (relative timestamps, recommendations, element ids), so a changed page isn't
    evidence of a changed world. On them AEF learns from the other two kinds of
    evidence only.
  - **Refuted completion claims.** A verification epoch that has to change something
    shows that the previous context wrongly believed the task was done. This exposes
    the agent's own errors (misreads, made-up progress), which no view change shows.
  - **Failed actions**, at half weight.
- **R** is a moving average of the measured cost of reconstruction.

Error, stall, context and checkpoint triggers still apply alongside AEF: `aef` takes
them from `--triggers` and drops `interval`/`actions`. `adaptive:C` adds AEF to any
policy's triggers, with stale-belief cost C (default 1). Episodes record the
surprises and the final estimates in `epistemic`, and each `epoch_start` trace event
records the schedule at that point.

## Install

BrowserGym pins `playwright==1.44`, which has no Python 3.14 wheels, so use Python 3.10–3.13:

```bash
uv venv -p 3.12 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -e ".[benchmarks,dev]"
.venv/bin/playwright install chromium
.venv/bin/ega setup miniwob        # MiniWoB++ assets (~/.cache/ega/miniwob-plusplus)
.venv/bin/pytest -q                # browser tests skip if Chromium is missing
```

Extras: `webarena`, `workarena`, `miniwob` (or `benchmarks` for all three), `dev`.

## Benchmarks

Three established benchmarks, run through [BrowserGym](https://github.com/ServiceNow/BrowserGym)
with their official tasks and evaluators. Task ids are BrowserGym's; `ega tasks <benchmark>`
lists them.

| Benchmark | `--env` | Tasks | Graded by | Budget |
|---|---|---|---|---|
| **WebArena** (primary) | `webarena.<0-811>` | 812 long-horizon tasks on six self-hosted sites: shopping, shopping admin, Reddit, GitLab, Wikipedia, map | WebArena's evaluators: the final answer (exact, must-include or LLM-judged match), the final URL, or the sites' state (`program_html`) | 30 |
| **WorkArena** | `workarena.servicenow.<task>` | 33 L1 tasks and 683 compositional L2/L3 tasks (`...-l2`, `...-l3`) in a ServiceNow instance | WorkArena's validators, which query the instance (or read the chat, for retrieval answers) | 15 (L1), 50 (L2/L3) |
| **MiniWoB++** | `miniwob.<task>` | 125 short web-interaction tasks | MiniWoB's own reward | 30 |

The budgets are the usual ones for each benchmark: WebArena's harness, and AgentLab's WorkArena
settings. MiniWoB keeps this repo's earlier budget. Override with `--max-steps`. Every
environment call counts, including EGA's observation calls during reconstruction.

### Setting up WebArena

WebArena's sites are Docker images you host yourself, following the
[WebArena setup](https://github.com/web-arena-x/webarena/blob/main/environment_docker/README.md)
or [BrowserGym's WebArena notes](https://github.com/ServiceNow/BrowserGym/tree/main/browsergym/webarena).
Then point BrowserGym at them:

```bash
export WA_SHOPPING=http://<host>:7770 WA_SHOPPING_ADMIN=http://<host>:7780/admin
export WA_REDDIT=http://<host>:9999 WA_GITLAB=http://<host>:8023
export WA_WIKIPEDIA="http://<host>:8888/wikipedia_en_all_maxi_2022-05/A/User:The_other_Kiwix_guy/Landing"
export WA_MAP=http://<host>:3000 WA_HOMEPAGE=http://<host>:4399
export WA_FULL_RESET=http://<host>:7565      # the reset server (see below)
export OPENAI_API_KEY=...                    # for the official LLM judge (see below)
ega setup webarena                           # checks that every site is reachable
```

- **Resets.** 411 tasks are graded on the sites' state (`program_html`). Solving one changes the
  sites, so the next episode of that task would start from the solution. Before each episode of
  such a task, `ega` restores the sites through BrowserGym's reset server at `WA_FULL_RESET`,
  which takes several minutes. Episodes that reset run one at a time (`--workers 1`), because
  every episode shares the sites. Answer-graded tasks don't reset and can run in parallel.
  `--webarena-reset always|never` overrides this; with `never`, resetting is up to you.
- **LLM judge.** 118 tasks are graded with `fuzzy_match`, which asks OpenAI's
  `gpt-4-1106-preview` (the official evaluator's fixed choice) whether the answer matches.
  They need `OPENAI_API_KEY`. BrowserGym runs the evaluator after every step, so each step of
  these tasks costs a judge call. The agent's own endpoint is `EGA_BASE_URL`, so pointing the
  agent at Ollama never redirects the judge.
- **Early stop.** As in BrowserGym, a task graded on the URL or the sites' state ends as soon
  as its evaluator gives it a positive score, without a `task_complete`.

### Setting up WorkArena

WorkArena needs a ServiceNow instance. Either request access to the gated
[instance pool](https://huggingface.co/datasets/ServiceNow/WorkArena-Instances) and set
`HUGGING_FACE_HUB_TOKEN`, or bring your own instance and set `SNOW_INSTANCE_URL`,
`SNOW_INSTANCE_UNAME` and `SNOW_INSTANCE_PWD` (see the
[WorkArena README](https://github.com/ServiceNow/WorkArena)). `ega setup workarena` checks the
login. Each episode runs as a fresh user that WorkArena creates and deletes, so episodes can
run in parallel.

### What the agent sees and does

The same on every benchmark: the page's accessibility tree with element ids
(`[a12] button 'Save'`), optionally a screenshot (`--obs screenshot|both`), and the same tools.
Every tool result carries the page as it is after the action.

**Observation tools vs action tools.** EGA's reconstruction phase allows observation tools
only: `read_page`, `follow_link` (opens a link's URL, so it can never submit a form), `reload`,
`goto`, `go_back`/`go_forward`, `scroll`, `hover`, and `tab_focus`. MiniWoB has no navigation
tools, since navigating away ends its episodes. Observation tools run behind a network guard
that blocks state-changing requests, so "observation changes nothing" is enforced rather than
assumed. A blocked form submission leaves the page as it was. Action tools: `click`, `fill`,
`select_option`, `press`, `clear`, `new_tab`, `tab_close`, plus `send_msg_to_user` and
`report_infeasible` on WorkArena, whose compositional tasks use the chat part-way through and
grade infeasibility by the reason given.

**Final answers.** On WebArena, `task_complete` takes an `answer`: empty when the task asks for
an action rather than information, and "N/A" when the task is impossible, as WebArena's own
prompt instructs. Once the claim is accepted, the answer is sent as BrowserGym's chat message,
the evaluator grades it, and the episode ends. WorkArena and MiniWoB tasks end themselves when
their validators say so.

**What counts as a change.** This decides whether a verification epoch "changed nothing".

| | Counts as a change | Blocked for observation tools |
|---|---|---|
| WebArena | Any non-GET request except GraphQL queries (GitLab renders its pages with them). Following a link or submitting a GET search form does not count | The same requests |
| WorkArena, MiniWoB | Every action tool: ServiceNow also reads with POSTs, and MiniWoB keeps its state in the page | Form submissions |

## Models

The models run locally under [Ollama](https://ollama.com), which serves an
OpenAI-compatible API at `http://localhost:11434/v1` (the default endpoint). Three models
are supported out of the box:

| `--model` alias | Ollama tag | Download | Notes |
|---|---|---|---|
| `qwen3-32b` (default for `run`) | `qwen3:32b` | 20 GB | Thinks by default; `--reasoning-effort none` turns it off |
| `gpt-oss-20b` | `gpt-oss:20b` | 13 GB | `--reasoning-effort low\|medium\|high` (model default: medium) |
| `qwen3-14b` | `qwen3:14b` | 9.3 GB | As Qwen3-32B |

Any other Ollama tag (e.g. `qwen3:32b-q8_0`) is passed through unchanged. Another
OpenAI-compatible server can be used with `--base-url` or `EGA_BASE_URL` (key in
`EGA_API_KEY`). The `OPENAI_*` variables are left to WebArena's judge.

Setup (Apple Silicon, no Homebrew or sudo needed):

```bash
# the standalone macOS build from https://github.com/ollama/ollama/releases
mkdir -p ~/.local/ollama && tar -xzf ollama-darwin.tgz -C ~/.local/ollama
# a 32K context: Ollama's default would silently cut long episodes short
OLLAMA_CONTEXT_LENGTH=32768 OLLAMA_MAX_LOADED_MODELS=1 ~/.local/ollama/ollama serve &
for m in qwen3:32b gpt-oss:20b qwen3:14b; do ~/.local/ollama/ollama pull $m; done
```

Each model loads on its own (`OLLAMA_MAX_LOADED_MODELS=1`). On a 48 GB M4 Pro, Qwen3-32B
with a 32K context fits in GPU memory.

How the agent handles these models:

- **Reasoning** goes back to the server in each assistant message's `reasoning` field.
  The chat template keeps it only for the tool calls since the last user message. gpt-oss
  needs it: without it, it often plans a tool call in prose and then never makes it.
  Traces record reasoning as `[thinking] ...`.
- **Tool arguments are validated** against each tool's schema, because Ollama doesn't
  constrain tool calls the way strict tool use does. An invalid or unparseable call isn't
  run. The model gets an error and can retry.
- **Sampling** uses each model's own Ollama defaults. Override the temperature with
  `--temperature`. Responses are capped at `--max-tokens` (default 8192).
- **Text only:** keep `--obs axtree` (the default). Screenshots are replaced by a note
  saying they were omitted.

## Usage

```bash
# one WebArena episode on the local Ollama server
ega run --env webarena.310 --model qwen3-32b --policy ega --triggers actions:10,error:2,stall:4 \
    --trace traces/wa310.jsonl
ega run --env webarena.310 --headful ...     # watch the browser

# compare policies on the GitLab tasks (summary.md: one table per benchmark, one per task)
ega sweep --env $(ega tasks webarena --site gitlab --comma) --model qwen3-32b --seeds 3 \
    --policies full,summary,ega --triggers actions:10,error:2,stall:4 --out results/wa_gitlab

# all three models (sweep's default --model is qwen3-32b,gpt-oss-20b,qwen3-14b)
ega sweep --env webarena.0,webarena.1,webarena.2 --seeds 3 --policies full,ega --out results/wa_small

# WorkArena: every task, or one compositional task
ega sweep --env $(ega tasks workarena --comma) --seeds 3 --policies full,ega --workers 4 --out results/workarena
ega run --env workarena.servicenow.basic-filter-problems-and-mark-duplicates-small-l2 --policy ega

# MiniWoB++ (runs out of the box after `ega setup miniwob`)
ega sweep --env miniwob.click-test,miniwob.book-flight,miniwob.email-inbox --seeds 10 \
    --policies full,ega --workers 4 --out results/miniwob
```

```bash
# Adaptive Epistemic Forgetting: no fixed interval; error/stall triggers still apply
ega run --env webarena.310 --model qwen3-14b --policy aef --triggers error:2,stall:4
ega sweep --env $(ega tasks webarena --site shopping --comma) --seeds 3 --policies ega,aef \
    --triggers actions:10,error:2,stall:4 --out results/wa_aef   # aef drops actions:10
```

Trigger syntax: `--triggers interval:8,actions:20,error:2,stall:4,context:60000,checkpoint,adaptive:1`.
`interval:N` counts turns; `actions:N` counts environment actions. Use `actions:N` when
comparing agents that batch different numbers of tool calls per turn.

## Using EGA with your own environment

Another BrowserGym benchmark can be added as a `Family` in
[benchmarks.py](ega/envs/browser/benchmarks.py). For anything else, subclass
`ega.envs.base.Environment`. Implement `goal`, `reset`, `tool_specs` (mark observation tools
`read_only=True`), `execute`, and `observe`. Optionally implement `is_success`, `progress`, and
`score_report` so results can be scored against ground truth. For a task graded on a final
answer, implement `answer_spec` (what the answer is) and `submit` (hand it to the grader).
For AEF's change detection, implement `view` (the key and content of what a read-only call
showed) and `mutation_scope` (the view-key prefixes an action may change). Without them AEF
still runs, but on errors and refuted claims only. Then:

```python
from ega import EpisodeRunner, RunConfig, EGA, parse_triggers
from ega.agents.chat import ChatAgent, ChatConfig

agent = ChatAgent(ChatConfig(model="gpt-oss-20b"))  # local Ollama
result = EpisodeRunner(MyEnv(), agent, EGA(parse_triggers("interval:8,stall:4")),
                       RunConfig(max_env_steps=200), trace_path="traces/run.jsonl").run()
```

## Results

No results on WebArena or WorkArena yet.

Earlier runs used a custom "ledger" environment I wrote myself; I dropped it in favour of
these benchmarks (see Limitations for why). The MiniWoB++ numbers below came from an earlier
version of the agent that called Claude Haiku 4.5 directly, before I switched to the
open-model chat agent.

### Claude Haiku 4.5 on hard MiniWoB++ tasks (live)

Ten of the hardest MiniWoB++ tasks that can be solved from the accessibility tree:
book-flight, buy-ticket, choose-date, click-scroll-list, email-inbox-forward-nl-turk,
guess-number, phone-book, search-engine, social-media-all and use-autocomplete. 5 seeds
each, 30-action budget, no extended thinking, triggers `actions:10,error:2,stall:4`
(`aef` drops `actions:10`). Results are in `results/miniwob_hard_haiku/`; the sweep cost at
most $11.

| task | full | ega | aef |
|---|---|---|---|
| book-flight | 4/5 | 5/5 | 4/5 |
| buy-ticket, choose-date, guess-number, phone-book | 20/20 | 20/20 | 20/20 |
| click-scroll-list | 2/5 | 0/5 | 1/5 |
| email-inbox-forward-nl-turk | 0/5 | 0/5 | 0/5 |
| search-engine | 0/5 | 0/5 | 0/5 |
| social-media-all | 1/5 | 1/5 | 0/5 |
| use-autocomplete | 3/5 | 4/5 | 5/5 |
| **total** | **30/50** | **30/50** | **30/50** |

| policy | actions | turns | epochs | input tok | output tok |
|---|---|---|---|---|---|
| full | 10.7 | 9.8 | 1.00 | 67K | 1.1K |
| ega | 12.4 | 15.0 | 1.96 | 60K | 1.9K |
| aef | 13.5 | 16.1 | 2.04 | 71K | 2.1K |

- **No difference between policies.** Each pair disagrees on only 4–8 of the 50
  task-seed pairs, split evenly (sign test p = 1.0).
- **MiniWoB doesn't test the hypothesis.** Episodes are about 11 actions long and nothing
  changes behind the agent's back, so there are no stale beliefs for forgetting to fix.
  The failures are capability failures that every policy shares: none solves
  search-engine or email-inbox-forward-nl-turk.
- **AEF has almost nothing to adapt to here.** Benchmark pages have no change detection,
  and MiniWoB ends the episode on submit, so there are no refuted completion claims. Its own rule fired 3 times in 50 episodes. Most resets under
  both EGA policies came from the `stall` trigger (screen unchanged for 4 turns), which is
  a weak signal on MiniWoB pages.
- **The cost of EGA is turns, not tokens.** Reconstruction adds about 5 turns per
  episode. Contexts stay short, so input tokens are about the same as `full`.

## Fairness guarantees (tested)

- **Official tasks and grading.** Every episode is a benchmark task, graded by that task's own
  evaluator through BrowserGym. Nothing in `ega` changes a reward.
- **Same starting state for every policy.** WebArena tasks graded on the sites' state reset the
  sites before every episode, and WorkArena gives every episode its own user.
- **Answers are graded once, after the completion check.** An answer is submitted only when its
  claim is accepted, and an unverified claim is never submitted. Submitting is not an agent
  action, so it doesn't use up the budget.
- **Fixed tool list and system prompt for the whole run.** No policy gets extra
  tools part-way through.
- **The action budget applies to every call,** including calls batched in one turn.
- **Cut-off responses aren't executed.** If a response stops at `max_tokens`, its
  tool calls are rejected rather than run with possibly incomplete inputs.
- **Summaries count toward token use.** The summary baseline's handoff summaries are
  added to its token totals.

## Metrics

Per episode (`episodes.jsonl`):
- `success` (the benchmark's reward is 1), and `progress.reward`
- `answer`: the graded answer (WebArena)
- `false_completion`: claimed done, the claim was accepted, but the task wasn't done
- `verified`, and the termination `unverified_claim`: whether fresh contexts confirmed
  the final claim. If they kept changing things until the checks ran out, no success
  is claimed and no answer is submitted
- `env_steps`, `epochs`, `resets` (with reasons)
- `report_scores`: one entry per situation report. The benchmarks have no ground truth to
  score reports against, so these record only when each report was made
- tokens, including summary requests
- `epistemic`: completion claims refuted by a verification epoch, and for AEF the final rate,
  reconstruction cost and implied epoch length

`summary.md` has one table per benchmark and one per task. Traces record every epoch, turn,
report, and submitted answer. Screenshots are left out of traces.

## Limitations and next steps

- **No WebArena or WorkArena results yet.** WebArena is the main test: its tasks are long
  enough (up to 30 actions, on sites with many pages) for a wrong belief to persist.
- **The benchmarks were not built for EGA, on purpose.** The removed ledger environment
  injected the faults EGA is designed to fix (silent failures, rollbacks, corrections
  behind the agent's back), and the only earlier live result in EGA's favour came from it.
  These benchmarks were designed by others and have no such faults, so any gain they show is
  not built into the test. Stale beliefs can only come from the agent's own errors and
  misreadings there.
- **AEF has less evidence here.** These benchmarks have no change detection (see above), so
  AEF learns from refuted completion claims and failed actions only.
- **Change detection is a heuristic.** On WebArena a write is a non-GET request other than a
  GraphQL query. A site that changes state with a GET (some Magento admin buttons do) goes
  unnoticed, so a verification epoch that used one would still confirm. A site that reads with
  a non-GET request counts as changing things, so its verification epoch would refute. On
  WorkArena and MiniWoB every action counts as a change, so a verifier that clicks just to look
  around also refutes.
- **The completion check doesn't apply everywhere.** WebArena tasks graded on the URL or the
  sites' state, and every WorkArena and MiniWoB task, end as soon as their evaluator scores
  them, without a `task_complete`. The check applies to WebArena's answer-graded tasks, and to
  claims made before a task is actually done.
- **`interval:N` counts turns, not actions.** An agent that batches several tool calls per turn
  gets longer epochs from the same `interval:N`. Use `actions:N` for comparisons across agents
  and models.
- **Environments where history can't be recovered.** Some tasks keep information that
  isn't visible anywhere: a value read from a page that has since closed, or a
  one-time code. EGA needs the environment to make progress legible. The system
  prompt asks the agent to act legibly, and an "environment notes" ablation (the
  agent writes a scratch file it has to re-read and verify) is a natural extension.
- **BrowserGym overhead.** Each episode starts two Chromium instances (page + BrowserGym's chat
  window), about 3 s per reset. Steps wait `pre_observation_delay` (0.5 s) before reading the
  page, and WebArena and WorkArena tasks run Playwright with a 1 s `slow_mo`.
- **Context length.** Qwen3 has a 32K-token native context. WebArena pages are large (up to
  24,000 characters of accessibility tree per observation), so a long episode under `full`
  history can outgrow it. The server then rejects the request and the episode ends with an
  `error` termination. That limit is itself what the memory policies are compared on, but
  count those episodes separately when you read a sweep. gpt-oss-20b supports 128K, but the
  server's `OLLAMA_CONTEXT_LENGTH` applies to every model.
- **Local runs are slow.** On an M4 Pro, Qwen3's long thinking dominates run time: a
  2-invoice episode of the removed text ledger took about 2 minutes with gpt-oss-20b, 10 with
  Qwen3-14B and 34 with Qwen3-32B.
  Start with one site's tasks and a few seeds, or use `--reasoning-effort none` with Qwen3.
