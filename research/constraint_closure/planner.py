"""LLM stages: (1) planner -> constraints + actions, (2) dependency graph generator -> prerequisites + D(a, c)."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Optional

from .graph import COMMIT, EDIT, STEP_KINDS, VERIFY, Action, Constraint, TaskGraph

PLANNER_SYSTEM_PROMPT = """You plan computer-use tasks for an agent operating an Ubuntu desktop. You do not act; you output a JSON plan.

1. CONSTRAINTS: every condition the final result must satisfy, explicit or implied by the task
   (values, formats, names, recipients, file location/name, "file saved as final version", "nothing else changed").
   Each must be checkable by looking at the screen. weight is its importance: 3 = task fails without it,
   2 = important, 1 = minor. required_for lists ids of kind "commit" actions (below) that must not happen until it
   is verified; never list edit/navigate/read actions there.
2. ACTIONS: 3-12 coarse actions (each a few GUI operations), in the order you would do them.
   kind is one of: navigate (open/switch/scroll, changes nothing the task cares about), edit (changes state),
   read (only looks), commit (irreversible or finalizing: send, submit, delete, purchase, upload, final save/export).
   Do NOT add actions that check or verify constraints; verification is scheduled automatically.
   Do NOT list dependencies; a separate step derives them.

Output ONLY a JSON object, no prose:
{
  "constraints": [{"id": "C1", "description": "...", "weight": 3, "check": "how to confirm on screen", "required_for": ["A7"]}],
  "actions": [{"id": "A1", "description": "...", "kind": "edit"}]
}

Example task: "Edit the spreadsheet, keep total under $10,000, and email Alice the PDF."
{
  "constraints": [
    {"id": "C1", "description": "Total < $10,000", "weight": 3, "check": "read the total cell", "required_for": ["A7"]},
    {"id": "C2", "description": "Attached PDF represents the final spreadsheet", "weight": 2, "check": "attachment is the latest export", "required_for": ["A7"]},
    {"id": "C3", "description": "Recipient = Alice", "weight": 3, "check": "To field shows Alice's address", "required_for": ["A7"]}
  ],
  "actions": [
    {"id": "A1", "description": "Edit item A", "kind": "edit"},
    {"id": "A2", "description": "Edit item B", "kind": "edit"},
    {"id": "A3", "description": "Recalculate the total", "kind": "edit"},
    {"id": "A4", "description": "Export the sheet as PDF", "kind": "edit"},
    {"id": "A5", "description": "Attach the PDF to a new email", "kind": "edit"},
    {"id": "A6", "description": "Enter Alice as recipient", "kind": "edit"},
    {"id": "A7", "description": "Send the email", "kind": "commit"}
  ]
}"""

GRAPH_SYSTEM_PROMPT = """You build dependency graphs for computer-use plans. Given a task, its constraints and its actions, output two graphs.

requires (action prerequisite graph): the actions that MUST be finished before this one can be done correctly
  (the PDF must be exported before it is attached; the app must be open before editing in it).
  List only real necessities, not the order the plan happens to use. No cycles.
affects (action-constraint dependency graph): the constraints whose truth this action CAN change if done
  (or done wrongly). Include indirect effects: editing a spreadsheet affects "Total < $10,000" and also
  "PDF represents the final spreadsheet" (the PDF no longer matches); exporting the PDF affects the PDF constraint;
  entering the recipient affects the recipient constraint. Pure navigation or reading affects nothing.
  Irreversible actions affect only constraints about their own result (e.g. "email was sent").

Output ONLY a JSON object, no prose, with one entry per action:
{"actions": [{"id": "A1", "requires": [], "affects": ["C1", "C2"]}]}

Example (task: edit the spreadsheet, keep total under $10,000, email Alice the PDF;
C1 total < $10,000, C2 PDF represents final spreadsheet, C3 recipient = Alice;
A1 edit item A, A2 edit item B, A3 recalculate total, A4 export PDF, A5 attach PDF, A6 enter Alice as recipient, A7 send):
{"actions": [
  {"id": "A1", "requires": [], "affects": ["C1", "C2"]},
  {"id": "A2", "requires": [], "affects": ["C1", "C2"]},
  {"id": "A3", "requires": ["A1", "A2"], "affects": ["C1", "C2"]},
  {"id": "A4", "requires": ["A3"], "affects": ["C2"]},
  {"id": "A5", "requires": ["A4"], "affects": ["C2"]},
  {"id": "A6", "requires": [], "affects": ["C3"]},
  {"id": "A7", "requires": ["A5", "A6"], "affects": []}
]}"""


GRAPH_REVIEW_PROMPT = """You review the action-constraint graph of a computer-use plan for MISSING effects. A missing effect is
dangerous: the constraint gets verified too early and a later action silently breaks it. An extra effect only
costs one more check. When unsure, add it.

For every (action, constraint) pair NOT already listed, ask: if this action is done, or done slightly wrong,
can the constraint go from true to false (or false to true)? Look in particular for:
  * derived copies: saved files, exports, attachments, uploads, calendar entries or messages that copy earlier
    content go stale when that content changes after them, and are affected by every action that changes it
  * aggregate or layout properties: totals, counts, page/slide counts, tables of contents, sort order, length
    limits change when any part they summarize changes
  * upstream choices: selecting, searching, filtering or choosing an option changes every value downstream of
    the selection (price, dates, the item that ends up chosen)
  * global constraints ("nothing else changed", "file saved", "no errors") are affected by every edit

Output ONLY a JSON object listing additions (an empty list if nothing is missing):
{"add": [{"id": "A2", "affects": ["C4"]}]}"""


GRAPH_DERIVED_ADDENDUM = """

Also list DERIVED constraints. Constraint X is derived from constraint Y when X is about a copy, export, record,
attachment or summary of the thing Y is about, so X goes stale whenever Y's subject changes after the copy was made:
"PDF matches the final document" is derived from every constraint on the document's content; "calendar event matches
the booked flight" from the constraints on which flight is booked; "total < $10,000" from the line items it sums.
Only list real copy/summary relations, not constraints that merely concern the same app.
Add them to the same JSON object (an empty list if there are none):
{"actions": [...], "derived": [{"id": "C2", "from": ["C1"]}]}"""


def apply_derived(text: str, graph: TaskGraph) -> tuple[TaskGraph, list[tuple[str, str]]]:
    """Every non-commit action that can change a source constraint can also change the constraints derived from it
    (transitively). Returns the graph with those D edges added, and the added edges."""
    data = _extract_json(text)
    cids = set(graph.constraint_ids())
    sources: dict[str, set[str]] = {}
    for e in data.get("derived") or []:
        if isinstance(e, dict) and str(e.get("id")) in cids:
            sources.setdefault(str(e["id"]), set()).update(c for c in _str_list(e.get("from")) if c in cids)
    g = graph.copy()
    added = []
    changed = True
    while changed:
        changed = False
        for a in g.actions:
            if a.kind == COMMIT:
                continue
            for x, ys in sources.items():
                if x not in a.affects and x not in ys and set(a.affects) & ys:
                    a.affects.append(x)
                    added.append((a.id, x))
                    changed = True
    for a in g.actions:
        a.affects = [c for c in g.constraint_ids() if c in a.affects]
    return g, added


def build_planner_request(instruction: str) -> str:
    return f"Task: {instruction}\n\nThe screenshot (if any) shows the current desktop. Output the JSON plan."


def build_graph_request(task: str, constraints: list[Constraint], actions: list[Action]) -> str:
    lines = [f"Task: {task}", "", "Constraints:"]
    lines += [f"  {c.id}: {c.description}" for c in constraints]
    lines += ["", "Actions (planned order):"]
    lines += [f"  {a.id} [{a.kind}]: {a.description}" for a in actions]
    lines += ["", "Output the JSON dependency graph."]
    return "\n".join(lines)


def _extract_json(text: str) -> dict:
    """The JSON object in an LLM reply. Several top-level objects one after another (e.g. a graph, then its
    "derived" list as a second object) are merged, later keys winning."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in LLM output")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as first:
        decoder, merged, pos = json.JSONDecoder(), {}, start
        while pos <= end:
            try:
                obj, pos = decoder.raw_decode(text, pos)
            except json.JSONDecodeError:
                raise first from None
            if isinstance(obj, dict):
                merged.update(obj)
            nxt = text.find("{", pos)
            if nxt < 0:
                break
            pos = nxt
        if not merged:
            raise first
        return merged


def _str_list(v) -> list[str]:
    if isinstance(v, str):
        v = [v]
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def _weight(v) -> float:
    try:
        return min(max(float(v), 0.1), 10.0)
    except (TypeError, ValueError):
        return 1.0


def parse_plan(text: str) -> tuple[list[Constraint], list[Action], list[str]]:
    """Stage 1 output -> constraints, actions (planner order, no dependencies yet), repair notes."""
    data = _extract_json(text)
    notes: list[str] = []
    actions: list[Action] = []
    for i, raw in enumerate(data.get("actions") or data.get("steps") or [], 1):
        aid = str(raw.get("id") or f"A{i}")
        if any(a.id == aid for a in actions) or aid.startswith("V:"):
            notes.append(f"renamed action id {aid} -> A{i}")
            aid = f"A{i}"
        kind = str(raw.get("kind") or EDIT).lower()
        if kind not in STEP_KINDS or kind == VERIFY:
            notes.append(f"{aid}: kind {kind!r} -> edit")
            kind = EDIT
        actions.append(Action(id=aid, description=str(raw.get("description", "")), kind=kind))
    if not actions:
        raise ValueError("planner returned no actions")
    commits = {a.id for a in actions if a.kind == COMMIT}
    constraints: list[Constraint] = []
    for i, raw in enumerate(data.get("constraints") or [], 1):
        cid = str(raw.get("id") or f"C{i}")
        if any(c.id == cid for c in constraints):
            cid = f"C{i}"
        required = _str_list(raw.get("required_for"))
        bad = [r for r in required if r not in commits]
        if bad:
            notes.append(f"{cid}: required_for {bad} are not irreversible actions; dropped")
        constraints.append(Constraint(id=cid, description=str(raw.get("description", "")),
                                      weight=_weight(raw.get("weight", 1)), check=str(raw.get("check", "")),
                                      required_for=[r for r in required if r in commits]))
    return constraints, actions, notes


def parse_graph(text: str, constraints: list[Constraint], actions: list[Action]) -> tuple[TaskGraph, list[str]]:
    """Stage 2 output -> TaskGraph with requires/affects filled in (unknown ids dropped)."""
    data = _extract_json(text)
    notes: list[str] = []
    entries = {str(e.get("id")): e for e in data.get("actions") or [] if isinstance(e, dict)}
    aids = {a.id for a in actions}
    cids = {c.id for c in constraints}
    out: list[Action] = []
    for a in actions:
        e = entries.get(a.id)
        if e is None:
            notes.append(f"{a.id}: missing from dependency graph; no prerequisites or effects")
            e = {}
        req = _str_list(e.get("requires") or e.get("depends_on"))
        aff = _str_list(e.get("affects"))
        if [r for r in req if r not in aids or r == a.id]:
            notes.append(f"{a.id}: dropped unknown requires {[r for r in req if r not in aids or r == a.id]}")
        if [c for c in aff if c not in cids]:
            notes.append(f"{a.id}: dropped unknown affects {[c for c in aff if c not in cids]}")
        out.append(Action(id=a.id, description=a.description, kind=a.kind,
                          requires=[r for r in req if r in aids and r != a.id],
                          affects=[c for c in dict.fromkeys(aff) if c in cids]))
    # Ungated constraints are still gated on the final irreversible action (send/submit), unless it produces them
    final = out[-1] if out and out[-1].kind == COMMIT else None
    if final:
        for c in constraints:
            if not c.required_for and c.id not in final.affects:
                c.required_for = [final.id]
                notes.append(f"{c.id}: gated on final irreversible action {final.id}")
    return TaskGraph(constraints=constraints, actions=out), notes


# LLM client helpers (shared by the agent and the benchmark)

OPENAI_PROVIDER = "openai"  # any OpenAI-compatible endpoint, e.g. vLLM serving an open model on EC2


class OpenAICompatClient:
    """Chat completions against an OpenAI-compatible endpoint. Thinking models (Qwen) get
    `thinking_tokens` on top of each call's answer budget, and the <think> part is dropped from the
    reply. No fixed seed: graph sampling (--closure_graph_samples) needs independent samples."""

    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None, enable_thinking: bool = True,
                 thinking_tokens: int = 12288, temperature: float = 0.6, top_p: float = 0.95, timeout: float = 1800):
        from openai import OpenAI
        self.client = OpenAI(base_url=base_url or os.getenv("OPENAI_BASE_URL", "http://127.0.0.1:8000/v1"),
                             api_key=api_key or os.getenv("OPENAI_API_KEY", "EMPTY"), timeout=timeout, max_retries=2)
        self.enable_thinking = enable_thinking
        self.thinking_tokens = thinking_tokens
        self.temperature, self.top_p = temperature, top_p
        self.usage: list[dict] = []  # per call, for cost reporting

    def complete(self, model_id: str, system: str, content: list, max_tokens: int,
                 temperature: Optional[float] = None) -> str:
        resp = self.client.chat.completions.create(
            model=model_id, max_tokens=max_tokens + (self.thinking_tokens if self.enable_thinking else 0),
            temperature=self.temperature if temperature is None else temperature, top_p=self.top_p,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": [_openai_block(b) for b in content]}],
            extra_body={"chat_template_kwargs": {"enable_thinking": self.enable_thinking}})
        if resp.usage is not None:
            self.usage.append(resp.usage.model_dump())
        choice = resp.choices[0]
        if choice.finish_reason == "length":
            raise RuntimeError(f"{model_id} hit the token limit before answering")
        return (choice.message.content or "").rpartition("</think>")[2]


class ClaudeClient:
    """Messages API (Bedrock / Anthropic / Vertex) with the same complete() and usage as OpenAICompatClient.
    Adaptive thinking (always on for Sonnet / Opus 5.5) shares max_tokens with the answer, so each call gets
    `thinking_tokens` of headroom. effort=None leaves the model's default (high on Sonnet 5.5, medium on Opus 5.5); older models
    such as Haiku 4.5 reject the effort field, so only send it when asked."""

    def __init__(self, client, effort: Optional[str] = None, thinking_tokens: int = 12288):
        self.client = client
        self.effort = effort
        self.thinking_tokens = thinking_tokens
        self.usage: list[dict] = []  # per call, for cost reporting

    def complete(self, model_id: str, system: str, content: list, max_tokens: int,
                 temperature: Optional[float] = None) -> str:
        extra = {"temperature": temperature} if temperature is not None else {}
        if self.effort:
            extra["output_config"] = {"effort": self.effort}
        resp = self.client.messages.create(model=model_id, max_tokens=max_tokens + self.thinking_tokens,
                                           system=system,
                                           messages=[{"role": "user", "content": [_claude_block(b) for b in content]}],
                                           **extra)
        self.usage.append(resp.usage.model_dump())
        if resp.stop_reason in ("max_tokens", "refusal"):
            raise RuntimeError(f"{model_id} stopped with {resp.stop_reason} before answering")
        return "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")


def _claude_block(block: dict) -> dict:
    """OpenAI-style data-URL image blocks become Anthropic base64 image blocks; others pass through."""
    if block.get("type") == "image_url":
        header, _, data = block["image_url"]["url"].partition(",")
        media_type = header.removeprefix("data:").removesuffix(";base64")
        return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}
    return block


def _openai_block(block: dict) -> dict:
    """Anthropic-style image blocks become data URLs; text and image_url blocks pass through."""
    if block.get("type") == "image" and block.get("source", {}).get("type") == "base64":
        src = block["source"]
        return {"type": "image_url", "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}}
    return block


def model_id_for(provider: str, model: str) -> str:
    """The id to send: open models use their served name; Claude goes through OSWorld's name map."""
    if provider == OPENAI_PROVIDER:
        return model
    from mm_agents.anthropic.utils import APIProvider, get_model_name
    return get_model_name(APIProvider(provider), model)


def make_client(provider: str = "bedrock", api_key: Optional[str] = None, base_url: Optional[str] = None,
                enable_thinking: bool = True, effort: Optional[str] = None):
    if provider == OPENAI_PROVIDER:
        return OpenAICompatClient(base_url=base_url, api_key=api_key, enable_thinking=enable_thinking)
    from anthropic import AnthropicBedrock, AnthropicVertex
    from mm_agents.anthropic.utils import make_anthropic_client
    if provider == "bedrock":
        client = AnthropicBedrock(aws_access_key=os.getenv("AWS_ACCESS_KEY_ID"),
                                  aws_secret_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
                                  aws_region=os.getenv("AWS_DEFAULT_REGION") or os.getenv("AWS_REGION"))
    elif provider == "vertex":
        client = AnthropicVertex()
    else:
        client = make_anthropic_client(api_key=api_key, max_retries=4)
    return ClaudeClient(client, effort=effort)


def complete(client, model_id: str, system: str, content, max_tokens: int = 4096,
             temperature: Optional[float] = None) -> str:
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    return client.complete(model_id, system, content, max_tokens, temperature)


def _retry(fn, retries: int, log=None):
    last = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as e:  # malformed JSON, API errors
            last = e
            if log:
                log(f"attempt {attempt + 1}/{retries} failed: {e}")
    raise last


def merge_graphs(graphs: list[TaskGraph], min_votes: int = 1) -> TaskGraph:
    """Combine sampled graphs of the same plan. A D edge is kept when at least `min_votes` samples have it
    (1 = union: missed edges hurt far more than spurious ones). A prerequisite is kept on a strict majority,
    since a spurious prerequisite constrains the ordering."""
    base = graphs[0].copy()
    n = len(graphs)
    for a in base.actions:
        votes_d: dict[str, int] = {}
        votes_r: dict[str, int] = {}
        for g in graphs:
            ga = g.by_id().get(a.id)
            for c in dict.fromkeys(ga.affects if ga else []):
                votes_d[c] = votes_d.get(c, 0) + 1
            for r in dict.fromkeys(ga.requires if ga else []):
                votes_r[r] = votes_r.get(r, 0) + 1
        a.affects = [c for c in base.constraint_ids() if votes_d.get(c, 0) >= min_votes]
        a.requires = [r for r in base.action_ids() if votes_r.get(r, 0) * 2 > n]
    return base


def build_review_request(graph: TaskGraph) -> str:
    lines = [f"Task: {graph.task}", "", "Constraints:"]
    lines += [f"  {c.id}: {c.description}" for c in graph.constraints]
    lines += ["", "Actions (planned order) and the constraints each is currently listed as affecting:"]
    lines += [f"  {a.id} [{a.kind}]: {a.description} -> affects {a.affects or 'nothing'}" for a in graph.actions]
    lines += ["", "Output the JSON list of missing effects."]
    return "\n".join(lines)


def apply_review(text: str, graph: TaskGraph) -> tuple[TaskGraph, list[tuple[str, str]]]:
    """Add the reviewer's missing D edges (never removes any; irreversible actions are left alone)."""
    data = _extract_json(text)
    g = graph.copy()
    by_id, cids = g.by_id(), set(g.constraint_ids())
    added = []
    for e in data.get("add") or []:
        a = by_id.get(str(e.get("id"))) if isinstance(e, dict) else None
        if a is None or a.kind == COMMIT:
            continue
        for c in _str_list(e.get("affects")):
            if c in cids and c not in a.affects:
                a.affects.append(c)
                added.append((a.id, c))
    for a in g.actions:
        a.affects = [c for c in g.constraint_ids() if c in a.affects]
    return g, added


def review_graph(client, model_id: str, graph: TaskGraph, retries: int = 3,
                 log=None) -> tuple[TaskGraph, list[tuple[str, str]], str]:
    """Second pass that only looks for missing (mostly indirect) D edges."""
    holder = {}

    def run():
        holder["raw"] = complete(client, model_id, GRAPH_REVIEW_PROMPT, build_review_request(graph), 2048)
        return apply_review(holder["raw"], graph)

    g, added = _retry(run, retries, log)
    return g, added, holder["raw"]


def generate_graph(client, model_id: str, task: str, constraints: list[Constraint], actions: list[Action],
                   retries: int = 3, log=None, samples: int = 1, min_votes: int = 1,
                   review: bool = False, derived: bool = False,
                   graph_system: Optional[str] = None) -> tuple[TaskGraph, list[str], str]:
    """Stage 2: the LLM dependency graph generator. samples > 1 draws several graphs and merges them
    (union of D edges by default); review adds a pass that looks for missing D edges; derived also asks for
    copy/summary relations between constraints and gives derived constraints their sources' writers."""
    request = build_graph_request(task, constraints, actions)
    system = (graph_system or GRAPH_SYSTEM_PROMPT) + (GRAPH_DERIVED_ADDENDUM if derived else "")
    graphs, notes, raws = [], [], []
    for _ in range(max(1, samples)):
        holder = {}

        def run():
            holder["raw"] = complete(client, model_id, system, request)
            g, n = parse_graph(holder["raw"], [Constraint(**vars(c)) for c in constraints], actions)
            if derived:
                g, added = apply_derived(holder["raw"], g)
                if added:
                    n = n + [f"derived constraints added D edges {added}"]
            return g, n

        g, n = _retry(run, retries, log)
        graphs.append(g)
        notes += n
        raws.append(holder["raw"])
    graph = merge_graphs(graphs, min_votes) if len(graphs) > 1 else graphs[0]
    graph.task = task
    if review:
        try:
            graph, added, raw = review_graph(client, model_id, graph, retries, log)
            raws.append(raw)
            if added:
                notes.append(f"graph review added D edges {added}")
        except Exception as e:  # keep the unreviewed graph
            notes.append(f"graph review failed: {e}")
    if len(graphs) > 1:
        notes.append(f"merged {len(graphs)} sampled graphs (D edge kept with >= {min_votes} votes)")
    for c in constraints:  # parse_graph's final-commit gating, applied to the caller's constraints
        c.required_for = next(gc.required_for for gc in graph.constraints if gc.id == c.id)
    graph.constraints = constraints
    return graph, notes, "\n\n---\n\n".join(raws)


def plan_task(client, model_id: str, task: str, screenshot_block: Optional[dict] = None, retries: int = 3,
              log=None, graph_samples: int = 1, graph_review: bool = False, graph_derived: bool = False,
              planner_system: str = PLANNER_SYSTEM_PROMPT,
              graph_system: Optional[str] = None) -> tuple[TaskGraph, dict]:
    """graph_system replaces the stage-2 prompt (benchmark ports; None = GRAPH_SYSTEM_PROMPT)."""
    """Stage 1 + stage 2. Returns the dependency graph and a record of raw outputs/notes/timing."""
    t0 = time.time()
    content = ([screenshot_block] if screenshot_block else []) + [{"type": "text", "text": build_planner_request(task)}]
    holder = {}

    def stage1():
        holder["raw"] = complete(client, model_id, planner_system, content)
        return parse_plan(holder["raw"])

    constraints, actions, notes = _retry(stage1, retries, log)
    t1 = time.time()
    graph, graph_notes, graph_raw = generate_graph(client, model_id, task, constraints, actions, retries, log,
                                                   samples=graph_samples, review=graph_review,
                                                   derived=graph_derived, graph_system=graph_system)
    info = {"planner_raw": holder["raw"], "graph_raw": graph_raw, "notes": notes + graph_notes,
            "planner_seconds": round(t1 - t0, 1), "graph_seconds": round(time.time() - t1, 1)}
    return graph, info
