# pointer-hab-10task-20261111: Pointer on HealthAdminBench v3, 10 tasks

Goal (2026-11-11): run Pointer on a 10-task subset of HealthAdminBench.
Run on host A (g7e.2xlarge), 04:04–06:03 UTC 2026-11-12 (1.99 h), suite exit 0, 10/10 scored, each task done on its
first HAB attempt.

## Setup
- **Harness.** Pointer arm, with the gate on Sonnet 5.5 (high effort), the planner on Sonnet 5.5 (max effort), and
  the Qwen3.8-27B executor on vLLM. Code is in research/hab_pointer/ and was loaded into HAB with `--agent-module`;
  HAB itself is unedited (commit b88844c).
- **Tools** (GUI plus JS on the page). Pointer's GUI tools act on HAB's Playwright page, and
  chrome_cdp means JavaScript in the page; the prompt says to use it for reading only. Shell, file and window tools
  aren't offered. An environment note is appended to each role's system prompt. The KnowledgeBank isn't used,
  because its facts describe the OSWorld VM.
- **HAB setting.** v3 tasks with locally served portals, prompt `general` (HAB's portal guidance is appended to the
  instruction), observation `screenshot_only`. The step cap is HAB's per-task one (40–200), the wall limit is
  180 min, and 8 tasks run in parallel.
- **Judge** (gpt-5.4 on Bedrock). `global.openai.gpt-5.4` via Bedrock Converse, with the
  same prompt, max tokens and 3-vote majority as HAB's own routes.
- **Tasks.** research/hab_pointer10.json, a seeded draw (20261111): 4 prior_auth, 4 appeals_denials, 2 dme, mixed
  difficulty.

## Result
| arm | tasks | success | solved | min_mean | min_median | steps | Claude $ | GPU $ | $/task | detection | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|
| pointer | 10 | 91.0% | 4 | 60.9 | 65.4 | 39.2 | $0.208 | $0.67 | $0.88 | 0% (0/6) | 100% (1/1) |

- **Success** is the mean subtask score (HAB's points / max). Solved means every subtask passed (HAB's "passed").
- **Solved:** 4/10 (emr-easy-4, emr-easy-19, denial-medium-19, fax-easy-1). The other 6 scored 0.67–0.95.
- **Gate:** called every task feasible (all v3 tasks are feasible). The executor ended every task with DONE; none
  hit the step or wall limit.
- **Failed subtasks:**
  - emr-hard-2 (0.79): none of the 5 codes was entered in the Payer A form (Z51.11, 96413, 96415, J9263, J9190).
  - denial-easy-4 (0.67): wrong disposition, and the triage note lacks J06.9 and the coding error.
  - denial-easy-16 (0.89): wrong disposition.
  - denial-hard-8: appeal rationale incomplete.
  - fax-hard-4: the note omits the patient's name.
  - emr-medium-17: the clinical indication lacks the MRI findings.
- **Detection:** no failed episode was flagged. Pointer's only self-check signals are FAIL and plan revisions, and
  the one revision (emr-easy-19) happened on a solved task.
- **Judge:** 117 Bedrock calls, 59k tokens in and 8.8k out (including smoke checks). This is evaluation cost, not
  counted in agent $.

## Caveats
- **Page JS was not audited.** The executor made 85 chrome_cdp calls (40 in emr-medium-17), and the JS code was not
  recorded: traj.jsonl keeps only each step's final, GUI-action reply. So this run can't show whether any call wrote
  page state instead of reading it. Since then, agent.py records every executor tool call with its input
  (`executor_tool_calls` in pointer.json). A rerun is needed before any of these scores are treated as GUI-only.
- **Not comparable to HAB's leaderboard.** The leaderboard uses task success (all subtasks), and this sample is 10
  tasks. The judge transport is Bedrock rather than OpenAI; the model is the same.
- **Step counts.** A step is one executor predict() (GUI action or WAIT), as on OSWorld. HAB itself records 1 step
  per episode, because the agent runs inside a single get_action, the same as HAB's CUA agents.
