"""CasefileHABAgent: a reliability-first architecture for HealthAdminBench. With executor_model set, only the PLANNER
(step 2: work-order drafts, reconcile, review) runs on Claude Opus 5.5; harvest, the operator and both audits run on
the open model on the GPU host (OPEN_ROLES). Without it every role is Claude (the original all-Opus arm):

    --agent-module hab_casefile.agent --agent casefile -o both -a dom
        [--agent-setting executor_model=Qwen3.8-27B --agent-setting executor_base_url=http://127.0.0.1:8000/v1]

Pipeline (each role is a fresh, single-turn call per step; state lives in explicit artifacts, not in a long chat):
1. HARVEST   - navigate every tab, section and document of the record (read-only guard: no commits, no record
               edits, no leaving the EHR). The page text of every screen visited is stored verbatim as EVIDENCE.
2. DECIDE    - K independent work orders from the evidence (every value quoted from evidence or computed), then a
               reconciler resolves disagreements against the evidence into one final WORK ORDER: deliverables with
               exact field values, documents, commit control, and an observable done-condition.
3. EXECUTE   - the operator fills the work order deliverable by deliverable, keeping a LEDGER. Commit controls
               (Submit/Save/Send/Clear...) are guarded: they run only after an independent PRE-COMMIT AUDIT of the
               live form against the deliverable approved it, with no edits since.
4. VERIFY    - a FINAL AUDITOR checks every deliverable in the live portal state (read-only). Failures go back to
               the operator as specific fixes (up to REPAIR_ROUNDS), and anything still failing is reported.

One HAB step = one model decision that acts on the page (a batch of actions, as in HAB's multi-action DOM mode);
calls that only read or decide cost no step. The cap is HAB's per-task limit for the observation mode (`both`).
Like HAB's CUA agents, the whole episode runs inside the first get_action() and then returns done().
"""
from __future__ import annotations

import difflib
import hashlib
import json
import threading
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from harness.agents.base import BaseAgent
from harness.agents.registry import AgentSpec
from harness.benchmark_clock import BENCHMARK_DATE_PROMPT_TEXT
from harness.healthcare_hints import get_hints_for_task
from harness.prompts import ActionSpace, ObservationMode, PromptMode

from . import prompts as P
from .browser import Browser
from .llm import OPUS, SONNET, Claude, OpenModel, dumps, png_block, text_block

logger = logging.getLogger("hab_casefile")

TASK_TYPES = {"emr": "prior_auth", "denial": "appeals_denials", "fax": "dme"}
# Controls that commit work (guarded in every phase; the operator needs an approved audit).
COMMIT_RE = re.compile(r"\b(submit|send|save|clear from worklist|fax|confirm|finali[sz]e|approve|deny|resubmit|"
                       r"sign(?!\s*in)|post|complete|close referral|mark)\b", re.I)
# Controls that change the record or leave the EHR (blocked while harvesting and in the final audit).
EDIT_RE = re.compile(r"\b(note|communication|notification|letter|edit|upload|delete|remove|assign|defer|cancel|"
                     r"appeal|dispute|add|new|create|reset|discard)\b", re.I)
HISTORY_ACTIONS = 14
# Roles served by the open model when executor_model is set; the planner roles (decide, reconcile, review) stay Claude.
OPEN_ROLES = ("harvest", "execute", "audit", "final_audit")
# Elements that are never commit controls even when their label says "submit"/"resubmit" (dropdown options, tabs)
NON_COMMIT_REF_RE = re.compile(r"(-option-|option-|-tab-|^tab-|-tab$|select$|-select-)", re.I)
NON_COMMIT_ROLE_RE = re.compile(r"^(option|menuitem|menuitemradio|radio|checkbox|tab|treeitem|row|cell|StaticText)\b")
GOTO_BLOCK = ("goto reloads the app, which resets what the page shows (saved records may look unsaved) and can "
              "discard in-progress forms: use in-page links, buttons and Back instead")


def is_commit(ref: Optional[str], label: str) -> bool:
    if not COMMIT_RE.search(label or ""):
        return False
    if ref and NON_COMMIT_REF_RE.search(str(ref)):
        return False
    return not NON_COMMIT_ROLE_RE.search(label or "")


def _strip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + f"... [{len(text) - n} more chars]"


def _diff_body(old: list[str], new: list[str], j: int, context: int) -> str:
    hunks = []
    for group in difflib.SequenceMatcher(None, old, new, autojunk=False).get_grouped_opcodes(context):
        out = [f"@@ line {group[0][1] + 1} of SCREEN {j} @@"]
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                out += [f"  {ln}" for ln in new[j1:j2]]
            else:
                out += [f"- {ln}" for ln in old[i1:i2]] + [f"+ {ln}" for ln in new[j1:j2]]
        hunks.append("\n".join(out))
    return "\n".join(hunks) or "  (no visible change)"


def render_evidence(screens: list[dict], diff: bool = True, context: int = 1, window: int = 12) -> str:
    """The planner's EVIDENCE block. With diff, a screen that is close to one of the last `window` screens is shown
    only as its line changes against the closest one (lossless: that screen + the changes = this screen). Clicks
    and revisits re-capture pages that differ in a few lines, and dropping the repeats cuts the planner's input by
    about a third."""
    parts, seen = [], []
    for i, e in enumerate(screens, 1):
        lines = e["text"].split("\n")
        best = None
        if diff:
            for j, old in seen[-window:]:
                body = _diff_body(old, lines, j, context)
                if best is None or len(body) < len(best[1]):
                    best = (j, body)
        seen.append((i, lines))
        if best is not None and len(best[1]) < 0.7 * len(e["text"]):
            j, body = best
            parts.append(f"=== SCREEN {i}: {e['url']} (as SCREEN {j} except the changes shown: '-' line gone, "
                         f"'+' line new, '  ' unchanged context; lines between hunks are unchanged) ===\n{body}")
        else:
            parts.append(f"=== SCREEN {i}: {e['url']} ===\n{e['text']}")
    return "\n\n".join(parts)


class CasefileHABAgent(BaseAgent):
    def __init__(self, name: str = "CasefileHABAgent", model: str = OPUS, drafts: int = 3,
                 harvest_effort: str = "high", decide_effort: str = "xhigh", execute_effort: str = "high",
                 audit_effort: str = "high", repair_rounds: int = 2, harvest_share: float = 0.4, review: bool = True,
                 executor_model: Optional[str] = None, executor_base_url: str = "http://127.0.0.1:8000/v1",
                 planner_layout: str = "shared", evidence_diff: bool = True, draft_model: Optional[str] = None,
                 planner: str = "claude", planner_max_tokens: int = 32768, executor_context: int = 131072,
                 wall_minutes: float = 180, out_dir: Optional[str] = None,
                 prompt_mode: PromptMode = PromptMode.GENERAL,
                 observation_mode: ObservationMode = ObservationMode.BOTH,
                 action_space: ActionSpace = ActionSpace.DOM, **_ignored):
        super().__init__(name=name, use_message_history=False)
        # HAB passes its --model label (e.g. "claude-opus-5-5"); Bedrock needs the inference-profile id
        self.model = model if "." in str(model) else f"global.anthropic.{model}"
        self.drafts = int(drafts)
        self.efforts = {"harvest": harvest_effort, "decide": decide_effort, "execute": execute_effort,
                        "audit": audit_effort}
        self.repair_rounds, self.harvest_share, self.review = int(repair_rounds), float(harvest_share), bool(review)
        self.wall_seconds = float(wall_minutes) * 60
        self.executor_model = executor_model or None  # None: the operator is Claude too (the all-Opus arm)
        self.executor_base_url = executor_base_url
        # Planner cost controls. "shared": one cached prefix for all planner calls, drafts 2..K start once draft 1
        # streams (so they read its cache entry); "legacy": per-role system prompts, all drafts at once (pre-11-17).
        if planner_layout not in ("shared", "legacy"):
            raise ValueError(f"planner_layout must be shared or legacy, got {planner_layout!r}")
        self.planner_layout = planner_layout
        self.evidence_diff = str(evidence_diff).lower() not in ("0", "false", "no", "")
        dm = draft_model or None
        if dm and "." not in dm:
            dm = {"sonnet": SONNET, "opus": OPUS}.get(dm, f"global.anthropic.{dm}")
        self.draft_model = dm  # None: drafts run on the planner model
        # planner="open": drafts, reconcile and review also run on executor_model (the all-27B arm: no Claude at all)
        if planner not in ("claude", "open"):
            raise ValueError(f"planner must be claude or open, got {planner!r}")
        if planner == "open" and not self.executor_model:
            raise ValueError("planner=open needs executor_model (the open model that plans)")
        self.planner = planner
        self.planner_max_tokens, self.executor_context = int(planner_max_tokens), int(executor_context)
        self.out_dir = out_dir or os.environ.get("CASEFILE_HAB_OUT")
        self.prompt_mode, self.observation_mode, self.action_space = prompt_mode, observation_mode, action_space
        self._ctx = None
        self._finished = False

    # -- HAB wiring ------------------------------------------------------------------------------------------

    def reset(self):
        super().reset()
        self._finished = False

    def on_episode_start(self, task_goal: str):
        self._finished = False

    def configure_episode(self, ctx):
        self._ctx = ctx

    def get_action(self, observation: Dict[str, Any], trace) -> str:
        if self._finished:
            trace.update(model_action="done()", model_key_info="casefile episode already finished")
            return "done()"
        self._finished = True
        if self._ctx is None or self._ctx.page is None:
            raise RuntimeError("CasefileHABAgent needs the Playwright page (EpisodeContext.page)")
        episode = Episode(self, observation)
        try:
            episode.run()
        finally:
            episode.save()
        trace.update(model_action="done()", model_key_info=f"casefile finished: {episode.outcome}",
                     casefile_stopped_by=episode.stopped_by, casefile_steps=episode.steps)
        return "done()"


class Episode:
    def __init__(self, agent: CasefileHABAgent, observation: Dict[str, Any]):
        self.a, ctx = agent, agent._ctx
        self.task_id = str(observation.get("task_id") or "task")
        self.instruction = self._instruction(observation)
        base = ctx.env_base_url or "http://localhost:3002"
        self.browser = Browser(ctx.page, ctx.context, base)
        self.action_logger = ctx.action_logger
        self.cap = int(ctx.step_limit or 50)
        self.steps = 0
        self.start = time.monotonic()
        self.llm = Claude(agent.model)
        self.open_llm = OpenModel(agent.executor_model, agent.executor_base_url) if agent.executor_model else None
        self.open_planner = agent.planner == "open"
        self.evidence: dict[str, dict] = {}  # sha -> {url, text, phase, step}
        self.work_order: Optional[dict] = None
        self.drafts: list = []
        self.review_issues: list = []
        self.work_order_before_review: Optional[dict] = None
        self.ledger: list[dict] = []
        self.history: list[str] = []  # recent action results shown to the operator
        self.audits: list[dict] = []
        self.final_audits: list[dict] = []
        self.overrides: list[dict] = []
        self.blocked: list[dict] = []
        self.turns: list[dict] = []
        self.phase_seconds: dict[str, float] = {}
        self.approved: Optional[str] = None  # deliverable id with a valid pre-commit approval
        self.commits: list[dict] = []  # every commit click: deliverable, control, step, page text right after
        self.stopped_by: Optional[str] = None
        self.outcome = "unknown"
        self.error: Optional[str] = None
        self.out = self._task_dir()
        self.browser.shot_dir = self.out
        self.shot_names: dict[str, int] = {}

    # -- setup -----------------------------------------------------------------------------------------------

    def _instruction(self, observation) -> str:
        goal = str(observation.get("goal") or "").strip() or "Complete the browser task."
        goal = f"{goal}\n\n{BENCHMARK_DATE_PROMPT_TEXT}"  # HAB's harness adds this line to every prompt
        if self.a.prompt_mode == PromptMode.ZERO_SHOT:
            return goal
        hints = get_hints_for_task(portal=observation.get("task_portal"),
                                   task_type=observation.get("task_challenge_type") or observation.get("task_category"),
                                   action_space="dom", env_base_url=observation.get("env_base_url")).strip()
        hints = hints.replace("click([testid])", "click on the element id").replace("fill([testid]", "fill(id")
        return goal if not hints else (f"{goal}\n\n<HEALTHCARE_WORKFLOW_GUIDANCE>\n(Written for another harness: "
                                       f"use your own actions for the same operations.)\n{hints}\n"
                                       "</HEALTHCARE_WORKFLOW_GUIDANCE>")

    def _task_dir(self) -> Optional[Path]:
        if not self.a.out_dir:
            return None
        kind = TASK_TYPES.get(self.task_id.split("-", 1)[0], "other")
        out = Path(self.a.out_dir) / kind / self.task_id
        if out.exists():  # an earlier attempt of this run (HAB retry): keep it aside
            out.rename(out.with_name(f"{self.task_id}.attempt-{int(time.time())}"))
        out.mkdir(parents=True, exist_ok=True)
        return out

    # -- shared helpers --------------------------------------------------------------------------------------

    def model_for(self, role: str):
        """The open model for OPEN_ROLES when executor_model is set, else Claude."""
        return self.open_llm if self.open_llm is not None and role in OPEN_ROLES else self.llm

    def out_of_time(self) -> bool:
        return time.monotonic() - self.start >= self.a.wall_seconds

    def observe(self, phase: str) -> dict:
        if self.out and self.turns:  # every earlier turn is complete: keep a live copy (a hung task keeps its turns)
            with open(self.out / "turns.jsonl", "w") as f:
                for t in self.turns:
                    f.write(json.dumps(t, default=str) + "\n")
        obs = self.browser.observe()
        sha = hashlib.sha1(obs["axtree"].encode()).hexdigest()[:16]
        if sha not in self.evidence:
            self.evidence[sha] = {"url": obs["url"], "text": obs["axtree"], "phase": phase, "step": self.steps}
        if self.out:  # unique per observation (an audit turn no longer overwrites the screen of the same step)
            base = f"step_{self.steps:03d}_{phase}"
            n = self.shot_names[base] = self.shot_names.get(base, 0) + 1
            obs["shot"] = f"{base}.png" if n == 1 else f"{base}_{n}.png"
            (self.out / obs["shot"]).write_bytes(obs["screenshot"])
        return obs

    def page_blocks(self, obs: dict) -> list[dict]:
        return [text_block(f"CURRENT PAGE: {obs['url']}\nACCESSIBILITY TREE:\n{obs['axtree']}"),
                png_block(obs["screenshot"])]

    def act(self, phase: str, actions: list, guard) -> list[str]:
        """Run a batch on the page as one HAB step."""
        actions = [a for a in (actions or []) if isinstance(a, dict) and a.get("kind")]
        if not actions:
            return []
        self.steps += 1
        self.browser.step = self.steps
        results = self.browser.run_batch(actions, phase, guard)
        for r in results:
            if "BLOCKED" in r:
                self.blocked.append({"phase": phase, "step": self.steps, "result": r})
        if self.action_logger:
            for a in actions:
                self.action_logger(f"casefile.{phase}.{a.get('kind')}({a.get('ref') or a.get('url') or ''})")
        return results

    def evidence_text(self) -> str:
        return render_evidence(list(self.evidence.values()), diff=self.a.evidence_diff)

    def harvest_log(self) -> str:
        """Navigation the harvester already performed: these count as done (tabs opened, documents viewed and
        downloaded), so the work order must not repeat them."""
        done = [f"- {e['label'] or e['action'].get('kind')} [{e['action'].get('ref') or e['action'].get('url') or ''}]"
                for e in self.browser.log if e["phase"] == "harvest" and str(e.get("result", "")).startswith("ok")
                and e["action"].get("kind") in ("click", "fill", "press", "goto")]
        return "\n".join(done) or "(none)"

    def in_emr(self, url: str) -> bool:
        return urlparse(url).path.startswith("/emr")

    # -- 1. harvest ------------------------------------------------------------------------------------------

    def harvest_guard(self, action: dict) -> Optional[str]:
        kind = action.get("kind")
        if kind == "goto":
            return GOTO_BLOCK
        if kind == "click":
            label = self.browser.label(action.get("ref"))
            if is_commit(action.get("ref"), label) or EDIT_RE.search(label):
                if not re.search(r"\b(view|download|back|tab)\b", label, re.I):
                    return f"read-only phase: {label!r} would commit, edit the record, or leave the EHR"
        return None

    def harvest(self):
        t0 = time.monotonic()
        share = self.a.harvest_share if self.cap > 20 else min(self.a.harvest_share, 0.35)
        limit = max(4, int(self.cap * share))
        notes: list[str] = []
        for turn in range(60):
            if self.steps >= limit or self.out_of_time():
                notes.append(f"(harvest step budget {limit} reached)")
                break
            obs = self.observe("harvest")
            blocks = [text_block(f"TASK:\n{self.instruction}", cache=True),
                      text_block(f"SCREENS CAPTURED SO FAR: {len(self.evidence)}\n"
                                 f"YOUR PREVIOUS OBSERVATIONS:\n" + "\n".join(notes[-25:]) +
                                 f"\n\nSTEPS USED: {self.steps} of {limit} for harvesting."),
                      *self.page_blocks(obs)]
            r = self.model_for("harvest").respond("harvest", P.HARVEST_SYSTEM, blocks, "harvest_step",
                                 "Report this screen and the next navigation actions.", P.HARVEST_SCHEMA,
                                 self.a.efforts["harvest"])
            results = self.act("harvest", r.get("actions"), self.harvest_guard)
            notes.append(f"[{obs['url']}] {r.get('observation', '')} -> " + ("; ".join(results) or "no action"))
            self.turns.append({"phase": "harvest", "step": self.steps, "url": obs["url"], "reply": r,
                               "results": results, "screenshot": obs.get("shot")})
            if r.get("done") and not results:
                break
            if r.get("done"):
                self.observe("harvest")
                break
        self.observe("harvest")
        self.phase_seconds["harvest"] = time.monotonic() - t0

    # -- 2. decide -------------------------------------------------------------------------------------------

    def decide(self):
        t0 = time.monotonic()
        evidence = self.evidence_text()
        budget = (f"STEP BUDGET: {self.cap - self.steps} page steps remain for execution and verification (of "
                  f"{self.cap}; harvesting used {self.steps}).")
        how = "page text; a screen revisited is shown as its changes" if self.a.evidence_diff else "verbatim page text"
        base = [text_block(f"TASK:\n{self.instruction}\n\n{budget}\n\nHARVEST LOG (already done in the portal, in order):\n"
                           f"{self.harvest_log()}\n\nEVIDENCE ({len(self.evidence)} screens, {how}):\n{evidence}",
                           cache=True)]
        shared = self.a.planner_layout == "shared"
        wo_tool = {"name": "work_order", "description": "The complete work order.",
                   "input_schema": P.WORK_ORDER_SCHEMA}
        review_tool = {"name": "review", "description": "Issues fixed and the corrected work order.",
                       "input_schema": P.REVIEW_SCHEMA}

        def ask(llm: Claude, role: str, tail: str, tool_name: str, legacy_system: str, schema: dict, description: str,
                on_stream_start=None) -> dict:
            if shared:
                return llm.respond(role, P.PLANNER_SYSTEM, base + [text_block(
                    f"YOUR ROLE: {role.upper()}\n{P.PLANNER_ROLE[role]}\n\n{tail}\n\nAnswer by calling the "
                    f"{tool_name} tool.")], tool_name, description, schema, self.a.efforts["decide"],
                    max_tokens=64000, tools=[wo_tool, review_tool], on_stream_start=on_stream_start)
            return llm.respond(role, legacy_system, base + [text_block(tail)], tool_name, description, schema,
                               self.a.efforts["decide"], max_tokens=64000)

        cache_ready = threading.Event()

        def planner_llm():
            if self.open_planner:
                return OpenModel(self.a.executor_model, self.a.executor_base_url,
                                 max_tokens=self.a.planner_max_tokens, context=self.a.executor_context)
            return Claude(self.a.draft_model or self.a.model)

        main = planner_llm() if self.open_planner else self.llm

        def draft(i: int):
            llm = planner_llm()
            if shared and i > 0:
                cache_ready.wait(timeout=180)  # read draft 1's cache entry instead of writing one each
            wo = ask(llm, "decide", f"Write the work order (independent draft {i + 1}).", "work_order",
                     P.DECIDE_SYSTEM, P.WORK_ORDER_SCHEMA, "The complete work order.",
                     on_stream_start=cache_ready.set if i == 0 else None)
            return wo, llm.calls

        try:
            with ThreadPoolExecutor(max_workers=self.a.drafts) as pool:
                results = list(pool.map(draft, range(self.a.drafts)))
        finally:
            cache_ready.set()
        self.drafts = [wo for wo, _ in results]
        sink = self.open_llm if self.open_planner else self.llm
        for _, calls in results:
            sink.calls.extend(calls)
        if len(self.drafts) == 1:
            self.work_order = self.drafts[0]
        else:
            drafts = "\n\n".join(f"--- DRAFT {i + 1} ---\n{dumps(d)}" for i, d in enumerate(self.drafts))
            self.work_order = ask(main, "reconcile", f"DRAFT WORK ORDERS:\n{drafts}\n\nWrite the final work order.",
                                  "work_order", P.RECONCILE_SYSTEM, P.WORK_ORDER_SCHEMA, "The final work order.")
        if self.a.review:
            r = ask(main, "review", f"FINAL WORK ORDER TO REVIEW:\n{dumps(self.work_order)}\n\nReview it and "
                    "return the corrected work order.", "review", P.REVIEW_SYSTEM, P.REVIEW_SCHEMA,
                    "Issues fixed and the corrected work order.")
            self.review_issues = r.get("issues") or []
            if isinstance(r.get("work_order"), dict) and r["work_order"].get("deliverables"):
                self.work_order_before_review = self.work_order
                self.work_order = r["work_order"]
        if main is not self.llm:
            sink.calls.extend(main.calls)
        self.ledger = [{"id": d.get("id"), "status": "pending", "notes": ""}
                       for d in self.work_order.get("deliverables", [])]
        self.phase_seconds["decide"] = time.monotonic() - t0

    # -- 3. execute ------------------------------------------------------------------------------------------

    def deliverable(self, did: str) -> Optional[dict]:
        for d in (self.work_order or {}).get("deliverables", []):
            if d.get("id") == did:
                return d
        return None

    def exec_guard_factory(self, override: str):
        def guard(action: dict) -> Optional[str]:
            kind = action.get("kind")
            if kind == "goto":
                return GOTO_BLOCK
            if kind in ("fill", "type_text", "press"):
                self.approved = None  # any edit invalidates an approval
                return None
            if kind == "click":
                label = self.browser.label(action.get("ref"))
                if is_commit(action.get("ref"), label):
                    if self.approved:
                        logger.info(f"commit {label!r} for {self.approved} (audited)")
                        self.commits.append({"deliverable": self.approved, "control": label, "step": self.steps})
                        self.approved = None
                        return None
                    if override:
                        self.overrides.append({"step": self.steps, "label": label, "why": override})
                        return None
                    return (f"{label!r} is a guarded commit control: fill the deliverable, then set request_audit "
                            "(or give navigation_override if it is only navigation)")
            return None
        return guard

    def pre_commit_audit(self, did: str, obs: dict) -> dict:
        d = self.deliverable(did)
        if d is None:
            return {"approve": False, "problems": [f"no deliverable {did!r} in the work order"], "checks": []}
        done = [c for c in self.commits if c["deliverable"] == did]
        if done:  # never commit the same deliverable twice (duplicate submissions/notes/dispositions)
            r = {"approve": False, "checks": [], "deliverable": did, "step": self.steps, "duplicate": True,
                 "problems": [f"{did} was already committed at step {done[0]['step']} ({done[0]['control']}). "
                              "Committing it again would create a duplicate. Do not commit it again: record the "
                              "evidence of the first commit in the ledger and move on / finish."]}
            self.audits.append(r)
            return r
        facts = self.work_order.get("key_facts", [])
        blocks = [text_block(f"TASK:\n{self.instruction}\n\nKEY FACTS:\n{dumps(facts)}\n\nDELIVERABLE TO COMMIT:\n"
                             f"{dumps(d)}\n\nOPERATOR LEDGER:\n{dumps(self.ledger)}"), *self.page_blocks(obs)]
        r = self.model_for("audit").respond("audit", P.AUDIT_SYSTEM, blocks, "audit", "The audit result.", P.AUDIT_SCHEMA,
                             self.a.efforts["audit"])
        r["deliverable"], r["step"] = did, self.steps
        self.audits.append(r)
        return r

    def execute(self, feedback: str = "") -> None:
        t0 = time.monotonic()
        static = text_block(f"TASK:\n{self.instruction}\n\nALREADY DONE BEFORE YOU (harvest; do not repeat):\n"
                            f"{self.harvest_log()}\n\nWORK ORDER:\n{dumps(self.work_order)}", cache=True)
        audit_note = feedback
        idle = 0
        while True:
            if self.steps >= self.cap:
                self.stopped_by = "step_limit"
                break
            if self.out_of_time():
                self.stopped_by = "wall_time"
                break
            obs = self.observe("execute")
            blocks = [static, text_block(
                f"LEDGER:\n{dumps(self.ledger)}\n\nRECENT ACTIONS (oldest first):\n" +
                ("\n".join(self.history[-HISTORY_ACTIONS:]) or "(none)") +
                (f"\n\nAUDITOR FEEDBACK:\n{audit_note}" if audit_note else "") +
                (f"\n\nAPPROVED FOR COMMIT: {self.approved} (click its commit control now; any edit cancels the "
                 "approval)" if self.approved else "") +
                f"\n\nSTEPS USED: {self.steps} of {self.cap}."), *self.page_blocks(obs)]
            r = self.model_for("execute").respond("execute", P.EXECUTE_SYSTEM, blocks, "operator_step",
                                 "Ledger update and the next actions.", P.EXECUTE_SCHEMA, self.a.efforts["execute"])
            if isinstance(r.get("ledger"), list) and r["ledger"]:
                self.ledger = r["ledger"]
            turn = {"phase": "execute", "step": self.steps, "url": obs["url"], "reply": r, "screenshot": obs.get("shot")}
            self.turns.append(turn)
            did = (r.get("request_audit") or "").strip()
            if did:
                audit = self.pre_commit_audit(did, obs)
                if audit.get("approve"):
                    self.approved = did
                    disc = audit.get("discrepancies") or []
                    audit_note = f"{did} APPROVED. Click its commit control now." + (
                        "\nRecord these read-only discrepancies in the ledger (and in the deliverable's note if it "
                        "has one):\n- " + "\n- ".join(disc) if disc else "")
                else:
                    self.approved = None
                    audit_note = f"{did} NOT APPROVED. Fix:\n- " + "\n- ".join(audit.get("problems") or ["(none)"])
                self.history.append(f"[audit {did}] {'approved' if audit.get('approve') else 'rejected'}")
                turn["audit"] = audit
                continue
            if r.get("finished") and not r.get("actions"):
                break
            results = self.act("execute", r.get("actions"), self.exec_guard_factory(
                (r.get("navigation_override") or "").strip()))
            turn["results"] = results
            self.history.extend(f"[{self.steps}] {x}" for x in results)
            if self.commits and "after" not in self.commits[-1]:
                self.commits[-1]["after"] = _strip(self.browser.axtree(), 6000)
            if results:
                audit_note = "" if not any("BLOCKED" in x for x in results) else audit_note
                idle = 0
            else:
                idle += 1
                if idle >= 3:
                    self.stopped_by = "no_progress"
                    break
        self.phase_seconds["execute"] = self.phase_seconds.get("execute", 0) + time.monotonic() - t0

    # -- 4. verify -------------------------------------------------------------------------------------------

    def final_guard(self, action: dict) -> Optional[str]:
        kind = action.get("kind")
        if kind == "goto":
            return GOTO_BLOCK
        if kind in ("fill", "type_text", "press"):
            return "final audit is read-only"
        if kind == "click":
            label = self.browser.label(action.get("ref"))
            if (is_commit(action.get("ref"), label) or EDIT_RE.search(label)) and not re.search(r"\b(view|back|tab)\b", label,
                                                                                     re.I):
                return f"final audit is read-only: {label!r}"
        return None

    def final_audit(self) -> list[dict]:
        t0 = time.monotonic()
        notes: list[str] = []
        verdicts: list[dict] = []
        budget = max(0, min(12, self.cap - self.steps))
        start_steps = self.steps
        for _ in range(20):
            obs = self.observe("verify")
            force = self.steps - start_steps >= budget or self.steps >= self.cap or self.out_of_time()
            blocks = [text_block(f"TASK:\n{self.instruction}\n\nWORK ORDER:\n{dumps(self.work_order)}", cache=True),
                      text_block(f"OPERATOR LEDGER:\n{dumps(self.ledger)}\n\nCOMMIT LOG (audited commits, with the page "
                                 f"text right after each):\n{dumps(self.commits)}\n\nYOUR NOTES SO FAR:\n" +
                                 ("\n".join(notes) or "(none)") +
                                 ("\n\nNo more navigation is possible: give your verdicts now (done=true)."
                                  if force else "")),
                      *self.page_blocks(obs)]
            r = self.model_for("final_audit").respond("final_audit", P.FINAL_AUDIT_SYSTEM, blocks, "final_audit_step",
                                 "Read-only navigation, or the verdicts.", P.FINAL_AUDIT_SCHEMA,
                                 self.a.efforts["audit"])
            turn = {"phase": "verify", "step": self.steps, "url": obs["url"], "reply": r, "screenshot": obs.get("shot")}
            self.turns.append(turn)
            if r.get("done") or force:
                verdicts = r.get("verdicts") or []
                break
            results = self.act("verify", r.get("actions"), self.final_guard)
            turn["results"] = results
            notes.append(f"[{obs['url']}] {r.get('observation', '')} -> " + ("; ".join(results) or "no action"))
            if not results:
                notes.append("(no navigation taken; give verdicts when ready)")
        self.final_audits.append({"step": self.steps, "verdicts": verdicts, "notes": notes})
        self.phase_seconds["verify"] = self.phase_seconds.get("verify", 0) + time.monotonic() - t0
        return verdicts

    # -- the episode -----------------------------------------------------------------------------------------

    def run(self):
        try:
            self.harvest()
            self.decide()
            logger.info(f"=== WORK ORDER ===\n{dumps(self.work_order)[:4000]}")
            self.execute()
            for round_ in range(self.a.repair_rounds + 1):
                if self.stopped_by in ("step_limit", "wall_time"):
                    break
                verdicts = self.final_audit()
                failed = [v for v in verdicts if not v.get("ok")]
                if not failed and verdicts:
                    self.outcome = "verified"
                    break
                if round_ == self.a.repair_rounds or not verdicts:
                    self.outcome = "unverified" if not verdicts else "failed_audit"
                    break
                fixes = "\n".join(f"- {v.get('id')}: {v.get('fix') or v.get('evidence')}" for v in failed)
                for entry in self.ledger:
                    if any(entry.get("id") == v.get("id") for v in failed):
                        entry["status"] = "in_progress"
                self.stopped_by = None
                self.execute(feedback=(
                    "FINAL AUDIT FOUND PROBLEMS:\n" + fixes + "\n\nBefore redoing any commit, check in the app "
                    "(in-page navigation only) whether it was in fact saved — e.g. the note/disposition/confirmation "
                    "is visible in the record's history. Never commit the same deliverable twice: if it is saved, "
                    "record the evidence in the ledger and finish."))
            if self.stopped_by is None:
                self.stopped_by = "finished"
            if self.outcome == "unknown":
                self.outcome = self.stopped_by
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            self.stopped_by = "error"
            self.outcome = "error"
            logger.exception("casefile episode failed")
            raise

    def save(self):
        if not self.out:
            return
        seconds = time.monotonic() - self.start
        flagged = (any(not a.get("approve") for a in self.audits)
                   or any(not v.get("ok") for fa in self.final_audits for v in fa["verdicts"])
                   or self.outcome in ("failed_audit", "unverified"))
        report = {
            "arm": "casefile", "benchmark": "healthadminbench", "task_id": self.task_id, "model": self.a.model,
            "executor_model": self.a.executor_model or self.a.model,
            "open_roles": list(OPEN_ROLES) if self.open_llm is not None else [],
            "efforts": self.a.efforts, "drafts_k": self.a.drafts, "instruction": self.instruction,
            "planner_layout": self.a.planner_layout, "evidence_diff": self.a.evidence_diff,
            "draft_model": (self.a.executor_model if self.open_planner else self.a.draft_model or self.a.model),
            "planner": self.a.planner,
            "step_limit": self.cap, "steps": self.steps, "seconds": seconds, "phase_seconds": self.phase_seconds,
            "stopped_by": self.stopped_by, "outcome": self.outcome, "error": self.error,
            "flagged": flagged, "unresolved_at_end": self.outcome in ("failed_audit", "unverified"),
            "precommit_audits": len(self.audits), "precommit_rejections": sum(not a.get("approve")
                                                                              for a in self.audits),
            "final_audit_rounds": len(self.final_audits), "overrides": self.overrides, "blocked": self.blocked,
            "evidence_screens": len(self.evidence), "work_order": self.work_order, "drafts": self.drafts,
            "review_issues": self.review_issues, "work_order_before_review": self.work_order_before_review,
            "ledger": self.ledger, "commits": self.commits, "audits": self.audits, "final_audits": self.final_audits,
            "usage": self.llm.totals(), "claude_calls": self.llm.calls,
            "executor_usage": self.open_llm.totals() if self.open_llm is not None else None,
            "executor_calls": self.open_llm.calls if self.open_llm is not None else None,
            "action_log": self.browser.log,
        }
        (self.out / "casefile.json").write_text(json.dumps(report, indent=1, default=str))
        (self.out / "evidence.json").write_text(json.dumps(list(self.evidence.values()), indent=1))
        with open(self.out / "turns.jsonl", "w") as f:
            for t in self.turns:
                f.write(json.dumps(t, default=str) + "\n")
        (self.out / "status.json").write_text(json.dumps({"seconds": seconds, "steps": self.steps,
                                                          "stopped_by": self.stopped_by, "outcome": self.outcome,
                                                          "error": self.error}, indent=1))


AGENT_SPECS = [
    AgentSpec("casefile", "hab_casefile.agent:CasefileHABAgent", model_id=None, transport="bedrock-opus-planner+vllm",
              forced_observation_mode=ObservationMode.BOTH, forced_action_space=ActionSpace.DOM),
]
