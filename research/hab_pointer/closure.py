"""Constraint Closure planning for HealthAdminBench: the closurefirst arm's planning module, ported from OSWorld.

The arm is PointerHABAgent unchanged (gate, executor, tools, prompts, environment notes); only the planner is swapped
for pointer_harness.closure_planner.ClosurePlanner (planner -> dependency graph -> ClosureFirst schedule -> one Pointer
milestone per action, one checkpoint milestone per run of VERIFY steps), with three HAB-specific parts:

- stage-1 prompt (HAB_PLANNER_PROMPT): the OSWorld prompt describes an Ubuntu VM and file-on-disk checks. Here the
  executor works in one browser tab of healthcare portals and the work is judged on the portals' saved state and on
  which records were opened. The planner sees only the starting screen, so constraints name where each fact comes
  from instead of its value, one constraint per list (every code, every document), per note element and per decision.
  The date line is HAB's benchmark date (HAB's own agents are told "Treat the current benchmark date as ...").
- checkpoints (HAB_CHECKPOINT_TEXT): read back on the live page (screenshot or read-only JavaScript), compare with the
  source; never leave a page with an unsaved form (HAB portals drop unsaved input on navigation).
- case file (CASE_FILE_SUFFIX, appended to every read milestone): before a read milestone is marked done, the executor
  rewrites it with update_milestone (an existing Pointer tool) so it lists the values read, exactly as displayed. A
  completed milestone stays in the plan shown at every step, so the facts survive until the form or note is filled
  (root cause on the pointer run 11-12: emr-hard-2 entered 1 of 2 ICD and 1 of 4 CPT codes).

Tuned on the dev split research/hab_dev8.json (seed 20261115, disjoint from the test draw hab_pointer10.json): plan
audits (scripts/hab_closure_plan_audit.py) and a dev run. The agent never sees task eval files.
"""
from __future__ import annotations

from typing import Optional

from constraint_closure.graph import COMMIT, EDIT, NAVIGATE, READ, TaskGraph
from constraint_closure.planner import _extract_json
from harness.benchmark_clock import BENCHMARK_DATE_LONG
from pointer_harness.closure_planner import ClosurePlanner

HAB_PLANNER_PROMPT = """You plan healthcare administration tasks for an executor working in a single Chromium browser tab that
shows web portals: an EHR (worklists, referrals, denials, clinical documents, notes), payer portals and a fax portal.
You do not act; you output a JSON plan of CONSTRAINTS (what the finished work must satisfy) and ACTIONS (milestones).
The executor has GUI tools (click, type, scroll, keys), screenshots and read-only JavaScript on the current page, and
decides the "how" itself.

The work is audited like a real case: a reviewer checks the portals' saved state (form fields, selections, attached
documents, submissions, dispositions, notes) and which records, tabs and documents were opened. You see only the
starting screen, so you do not know the case's facts yet (codes, IDs, amounts, dates, names, phone/fax numbers, which
document is missing): describe each fact by where it comes from and never guess a value.

## Constraints
Every condition the finished work must satisfy, explicit or implied by the task and its workflow guidance:
- Review: each record, tab, sub-tab or document the task or guidance says to review, open, or marks [EVALUATED] has
  been opened in the portal (the system records navigation; seeing the same fact elsewhere does not count).
- Data entry: each value typed or selected in a form matches its source exactly, character by character (member,
  claim, referral and authorization IDs, NPI, ICD-10 and CPT/HCPCS codes, modifiers, units, dates of service, names,
  fax numbers including any prefix). For a list, ALL of its items are entered, each in its own field or row: one
  constraint per list ("every ICD-10 code on the order is entered", "every CPT/HCPCS code with its units"). When the
  form's unit differs from the source's (visits vs cycles, days vs months), say which unit the form needs.
  Every field the form offers that the case can fill is set, including dropdowns and radio choices (request type,
  case type, setting, urgency) chosen to match the service. A date field takes the date the record gives for it
  (date of service = the scheduled or planned service date); never today's date unless the record says so.
- Documents: exactly the required documents are downloaded and attached, no others.
- Decision: the disposition, determination or next action is the one the case's evidence supports. Name the deciding
  evidence (denial reason and CARC/RARC codes and payer remarks, documentation completeness and signatures, coverage,
  eligibility, timely-filing deadlines). Dates and deadlines are judged against the portal's current date,
  {date}, never against any other date. Even when the task says to submit, send or clear, a careful
  administrator first confirms the request is valid: the diagnosis supports the ordered service, coverage is
  active, the documents are complete, signed, current and for this patient. When the records show a clear problem,
  the right outcome is not to submit (or not to clear) and to document the problem and the fix needed; otherwise
  proceed as the task asks. Plan this as a decision milestone with both outcomes.
  For a disposition or status chosen from a list: the decision milestone has the executor read every option first,
  then pick the one that puts the next step with whoever must act, as standard denial management does (the
  provider fixes and resubmits, the payer is appealed, the patient is billed, the balance is written off, another
  team is routed to). An option that names an action ("Appeal Filed", "Sent") is chosen only when that action was
  actually done in this case.
- Documentation: the note (triage note, progress note, case note) states the case's key facts. Give one constraint
  per group of elements: who and which case (patient name, claim/denial/referral/authorization number, payer);
  the evidence (codes, amounts, documents reviewed and their status); the decision and its reason; what was filed or
  sent, to whom, and its confirmation or reference number. Every specific fact read for the case belongs in the note.
- Submission: each submission is made exactly once, to the right portal or recipient, and its confirmation is shown.
- description: one concrete, checkable condition naming where it holds (portal, page, form, field, note).
- check: how to confirm it on the live page without changing anything: read the field values or the saved record on
  screen, or with read-only JavaScript (input values, page text), and compare with the source record.
- weight: 3 = the task fails without it, 2 = important, 1 = minor.
- required_for: ids of "commit" actions that must not happen until it is confirmed (a form's values before its
  Submit or Send; a note's content before Sign or Submit Disposition); never edit/navigate/read ones.

## Actions (milestones)
Milestones are checkpoints, not click-by-click instructions. Each describes a STATE the portals should be in.
- Describe an outcome and name the record, portal, form or tab: "The Payer A prior-auth form lists every ICD-10 and
  CPT code from the referral" -- not "click the Diagnosis field and type". Keep the order the workflow guidance
  marks as mandatory, and the guidance's specific instructions (which button opens a portal, what not to click).
- Gathering comes first: read milestones open every record, tab and document the work needs, before any form or
  portal is started. A read milestone lists which facts to collect (e.g. "every ICD-10 and CPT/HCPCS code with its
  description and units, the member ID, the ordering provider's NPI").
- When the right action depends on facts not yet seen (complete vs deficient documentation, appeal vs corrected claim
  vs write-off), give one milestone that states the decision with the criteria for each outcome and what each
  outcome requires.
- Text typed into a form is lost when the page changes: a form or note is filled and submitted in one stay on its
  page, with nothing in between that opens another tab or page. Still give filling (edit) and submitting (commit)
  as two milestones: checks that only read the page are scheduled between them.
- As many milestones as the work needs: usually 4-7. Do not pad with UI states ("the dropdown is open"), and do not
  merge distinct outcomes.
- kind: navigate (opens or finds things, changes nothing the task cares about), read (gathers information, including
  opening records, tabs and documents that must be reviewed), edit (fills or changes state), commit (finalizing:
  submit, send, sign, submit disposition, clear from worklist, any final save). A commit milestone is ONLY the
  finalizing click and its confirmation; opening the form, filling it, attaching documents or typing the note is the
  edit milestone right before it.
- Do NOT add milestones that check or verify constraints: checkpoints are scheduled automatically.
- Do NOT list dependencies: a separate step derives them.

## Feasibility
If the task clearly cannot be done in these portals, set infeasible_reason to a brief reason and still give your best
plan. Leave it out when the task looks doable.

Output ONLY a JSON object, no prose:
{{
  "constraints": [{{"id": "C1", "description": "...", "weight": 3, "check": "...", "required_for": ["A4"]}}],
  "actions": [{{"id": "A1", "description": "...", "kind": "read"}}],
  "infeasible_reason": null
}}

Example task: "Open the referral for Doe, Jane and submit a prior authorization for the ordered knee MRI on the Payer B
portal with the clinical notes. Document the submission in a note."
{{
  "constraints": [
    {{"id": "C1", "description": "Doe, Jane's referral, its Orders tab and the clinical notes document have been opened in the EHR", "weight": 2, "check": "the referral and the document viewer were shown", "required_for": []}},
    {{"id": "C2", "description": "The Payer B form's member ID and the patient's date of birth match the referral's coverage and demographics exactly", "weight": 3, "check": "read the two field values on the form and compare with the case file", "required_for": ["A4"]}},
    {{"id": "C3", "description": "Every ICD-10 code and every CPT code on the MRI order is entered on the Payer B form, each in its own field, character for character", "weight": 3, "check": "read every code field's value and compare with the order's code list", "required_for": ["A4"]}},
    {{"id": "C4", "description": "Only the clinical notes document is attached to the Payer B request", "weight": 2, "check": "the attachment list shows exactly that document", "required_for": ["A4"]}},
    {{"id": "C5", "description": "The Payer B request is submitted once and its confirmation number is shown", "weight": 3, "check": "the confirmation page shows a number", "required_for": []}},
    {{"id": "C6", "description": "The saved EHR note names Doe, Jane, the MRI with its CPT and ICD-10 codes, Payer B, the documents sent and the confirmation number", "weight": 3, "check": "read the note text before signing; after signing, the note appears in the Notes list", "required_for": ["A6"]}}
  ],
  "actions": [
    {{"id": "A1", "description": "Doe, Jane's referral is open, its Orders tab and clinical notes have been read: every ICD-10 and CPT code with descriptions, the member ID, date of birth and payer are collected", "kind": "read"}},
    {{"id": "A2", "description": "The clinical notes document has been downloaded in the EHR (View, Download, one Back)", "kind": "edit"}},
    {{"id": "A3", "description": "The Payer B prior-auth form, opened from the referral, holds the patient, member ID, every ICD-10 and CPT code, and the clinical notes attached", "kind": "edit"}},
    {{"id": "A4", "description": "The Payer B request has been submitted and its confirmation number is shown", "kind": "commit"}},
    {{"id": "A5", "description": "Back in the EHR via Return to EMR, a note with all the case facts and the confirmation number is typed in the Notes tab", "kind": "edit"}},
    {{"id": "A6", "description": "The note is signed and appears in the Notes list", "kind": "commit"}}
  ]
}}"""

HAB_CHECKPOINT_TEXT = (
    "Checkpoint: confirm that {items}. Read it on the live page without changing anything (screenshot, or chrome_cdp "
    "for field values and page text) and compare character by character with the case file or the source record. "
    "Stay on a page whose form or note is not submitted yet. Fix anything that does not hold before going on.")

CASE_FILE_SUFFIX = (
    "Before marking this done, use update_milestone to append 'Case file:' to it, listing every value read, exactly "
    "as displayed (prefer the page text from chrome_cdp over reading the screenshot): codes with descriptions, IDs, "
    "names, dates, amounts, units, fax numbers, documents and their status.")


def hab_planner_prompt() -> str:
    return HAB_PLANNER_PROMPT.format(date=BENCHMARK_DATE_LONG) + f"\n\nToday is {BENCHMARK_DATE_LONG}"


HAB_GRAPH_PROMPT = """You build dependency graphs for healthcare-administration plans carried out in web portals (EHR, payer
portals, fax portal). Given a task, its constraints and its actions (milestones), output the graphs below. The work is
judged on the portals' RECORDED state: which records, tabs and documents were opened (navigation is recorded),
downloads, form fields, attachments, selections, submissions, notes, dispositions, cleared referrals.

type (one per constraint):
  review    only says a record, tab, sub-tab or document was opened or reviewed, or that its facts were read,
            collected, recorded or noted (what the executor reads is kept in its own notes, not in the portals)
  data      the content of something the executor enters in a portal: form fields, attachments, downloads, note
            text, selected options, follow-up tasks, the chosen disposition
  decision  the case facts justify an outcome (valid before submitting, the request is supported, coverage active):
            a fact of the records, not something an action enters
  result    the outcome of a finalizing action itself: submitted or sent exactly once, a confirmation shown, the note
            signed or saved, the referral cleared
  A constraint that mixes types: anything entered or downloaded makes it data ("the tab was opened and the documents
  downloaded" is data; "the note names the patient and codes and is saved" is data); otherwise review + result is
  result.

requires (action prerequisite graph): the actions that MUST be finished before this one can be done correctly (a
  document must be downloaded before it is attached; the form must be filled before it is submitted). Only real
  necessities, not the order the plan happens to use. No cycles.

affects (action-constraint graph): the constraints whose truth this action CAN change in the recorded state if done,
  or done wrongly:
  - opening a record, tab or document affects the review constraints about it, and nothing else; reading or deciding
    changes nothing else, even when what is read later goes into a form or note
  - downloading documents affects the download constraints, whatever the action's kind
  - filling or typing affects the data constraints about what it enters (fields, attachments, note text, selections)
  - a finalizing action (submit, send, sign, save, clear) affects only the result constraints about itself, not the
    content it finalizes, unless the same milestone also types or selects that content
  - decision constraints are affected by nothing
  When one milestone does several of these (opens a tab and downloads; types the note and submits), it affects each.

Output ONLY a JSON object, no prose, with one entry per action and one per constraint:
{"actions": [{"id": "A1", "requires": [], "affects": ["C1"]}], "constraints": [{"id": "C1", "type": "review"}]}

Example (task: open the denial, review its remittance image, decide the disposition and document it in a triage note;
C1 the Remittance Image tab was opened, C2 the disposition chosen matches the evidence, C3 the note names the patient,
the CARC codes and the decision, C4 the disposition is submitted once, C5 the denial is still within the appeal
deadline; A1 [read] open the denial and read the header, A2 [read] open the Remittance Image tab and read the codes,
A3 [read] decide the disposition, A4 [edit] select the disposition and type the note, A5 [commit] Submit Disposition):
{"actions": [
  {"id": "A1", "requires": [], "affects": []},
  {"id": "A2", "requires": ["A1"], "affects": ["C1"]},
  {"id": "A3", "requires": ["A2"], "affects": []},
  {"id": "A4", "requires": ["A3"], "affects": ["C2", "C3"]},
  {"id": "A5", "requires": ["A4"], "affects": ["C4"]}
],
 "constraints": [{"id": "C1", "type": "review"}, {"id": "C2", "type": "data"}, {"id": "C3", "type": "data"},
                 {"id": "C4", "type": "result"}, {"id": "C5", "type": "decision"}]}"""

GRAPH_MODES = ("base", "typed")
# where a result constraint's check goes ("submitted once, confirmation shown"): its own checkpoint milestone after
# the commit, or appended to the commit milestone (typed graphs only: needs the constraint types)
RESULT_CHECKS = ("milestone", "inline")


def constraint_types(graph_raw: str) -> dict[str, str]:
    """Constraint id -> type from the typed stage-2 reply(s) (several samples: the first type given wins)."""
    types: dict[str, str] = {}
    for part in (graph_raw or "").split("\n\n---\n\n"):
        try:
            data = _extract_json(part)
        except ValueError:
            continue
        for e in data.get("constraints") or []:
            if isinstance(e, dict) and str(e.get("type", "")).lower() in ("review", "data", "decision", "result"):
                types.setdefault(str(e.get("id")), str(e["type"]).lower())
    return types


class HABClosurePlanner(ClosurePlanner):
    checkpoint = HAB_CHECKPOINT_TEXT
    read_suffix = CASE_FILE_SUFFIX

    def __init__(self, *args, graph_mode: str = "base", result_checks: str = "milestone", **kw):
        if graph_mode not in GRAPH_MODES:
            raise ValueError(f"graph_mode {graph_mode!r} not in {GRAPH_MODES}")
        if result_checks not in RESULT_CHECKS:
            raise ValueError(f"result_checks {result_checks!r} not in {RESULT_CHECKS}")
        super().__init__(*args, **kw)
        self.graph_mode, self.result_checks = graph_mode, result_checks

    def inline_results(self, adjust: dict) -> frozenset:
        if self.result_checks != "inline":
            return frozenset()
        return frozenset(c for c, t in (adjust.get("types") or {}).items() if t == "result")

    def planner_system(self) -> str:
        return hab_planner_prompt()

    def run(self, instruction: str, screenshot_png):
        plan = super().run(instruction, screenshot_png)
        self.info["graph_mode"], self.info["result_checks"] = self.graph_mode, self.result_checks
        return plan

    def graph_system(self) -> Optional[str]:
        return HAB_GRAPH_PROMPT if self.graph_mode == "typed" else None

    def adjust_graph(self, graph: TaskGraph, graph_raw: str = "") -> tuple[TaskGraph, dict]:
        if self.graph_mode == "typed":
            return adjust_typed(graph, constraint_types(graph_raw))
        return adjust_graph(graph)


def adjust_typed(graph: TaskGraph, types: dict[str, str], commit_rule: bool = True) -> tuple[TaskGraph, dict]:
    """Rules on the typed graph (graph_mode "typed", 2026-12-01):
    - review constraints are dropped (as in adjust_graph: the read milestone is the review, recorded navigation
      cannot be undone, so a checkpoint only spends steps);
    - read/navigate actions keep no edges to data constraints (reading what later goes into the note does not change
      the note) -- they matter only when the graph generator also misses the edit, and then the check would land
      before the edit;
    - a commit keeps no edge to a data constraint that an edit action writes (Submit/Sign finalizes what the
      edit typed; the check belongs before it);
    - decision constraints lose all writers and are gated on the plan's first commit: they are facts of the record
      and must hold before anything is finalized (the planner often gates them on the last commit only, so the check
      came after the appeal or fax had already gone out; dev graphs 12-01);
    Untyped constraints are left as they are."""
    g = graph.copy()
    kinds = {a.id: a.kind for a in g.actions}
    info: dict = {"types": {c.id: types.get(c.id, "?") for c in g.constraints}}
    removed = []
    for a in g.actions:
        keep = []
        for cid in a.affects:
            t = types.get(cid)
            writers = [b for b in g.actions if cid in b.affects]
            drop = (t == "decision"
                    or (t == "data" and a.kind in (READ, NAVIGATE)
                        and any(kinds[b.id] in (EDIT, COMMIT) for b in writers))
                    or (commit_rule and t == "data" and a.kind == COMMIT
                        and any(kinds[b.id] == EDIT for b in writers)))
            (removed if drop else keep).append((a.id, cid) if drop else cid)
        a.affects = keep
    first_commit = next((a.id for a in g.actions if a.kind == COMMIT), None)
    for c in g.constraints:
        if types.get(c.id) == "decision" and first_commit:
            c.required_for = [first_commit]
    dropped = [c.id for c in g.constraints if types.get(c.id) == "review"]
    g.constraints = [c for c in g.constraints if c.id not in dropped]
    for a in g.actions:
        a.affects = [c for c in a.affects if c not in dropped]
    if removed:
        info["edges_removed"] = removed
    if dropped:
        info["review_constraints_dropped"] = dropped
    return g, info


def adjust_graph(graph: TaskGraph) -> tuple[TaskGraph, dict]:
    """HAB graph post-processing (dev audit 2026-11-15):
    - a commit gated on a constraint (required_for) that some edit action also writes does not change it: Submit/Sign
      finalizes what the edit typed. Without this, the graph generator often lets the commit "affect" the note's or form's
      content constraints, and build_schedule drops the gate, so the content is checked only after it is submitted.
    - review constraints (written only by read/navigate actions: "the Remittance Image tab was opened") are dropped.
      Their read milestone is the review itself and nothing later can undo the recorded navigation, so a checkpoint
      re-confirming them only spends steps."""
    g = graph.copy()
    kinds = {a.id: a.kind for a in g.actions}
    writers = g.writers()
    ungated = []
    for c in g.constraints:
        if any(kinds.get(w) == EDIT for w in writers.get(c.id, [])):
            for a in g.actions:
                if a.kind == COMMIT and a.id in c.required_for and c.id in a.affects:
                    a.affects.remove(c.id)
                    ungated.append((a.id, c.id))
    writers = g.writers()
    dropped = [c.id for c in g.constraints
               if writers.get(c.id) and all(kinds.get(w) in (READ, NAVIGATE) for w in writers[c.id])]
    g.constraints = [c for c in g.constraints if c.id not in dropped]
    for a in g.actions:
        a.affects = [c for c in a.affects if c not in dropped]
    info = {}
    if ungated:
        info["commit_edges_removed"] = ungated
    if dropped:
        info["review_constraints_dropped"] = dropped
    return g, info
