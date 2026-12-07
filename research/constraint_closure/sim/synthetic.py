"""Random long-horizon tasks with controllable length and number of constraints.

Structure mimics computer-use plans: each constraint has a "work stream" of actions mostly affecting it
(edits of one document / form / setting), some actions also affect a second constraint (editing a sheet
also changes the exported PDF), streams have internal prerequisite chains plus sparse cross-stream
prerequisites, `mid_commits` streams end in an intermediate irreversible action (delete / purchase / send)
gated on that stream's constraint, and a final irreversible action requires every constraint. The planner
order is a random legal order, which interleaves streams like an LLM plan written in task-text order often does.
"""
from __future__ import annotations

import random

from ..graph import COMMIT, EDIT, NAVIGATE, Action, Constraint, TaskGraph, build_precedence


def random_task(n_actions: int, n_constraints: int, rng: random.Random, cross_affect: float = 0.2,
                cross_prereq: float = 0.08, nav_frac: float = 0.15, weights=(1, 2, 3), mid_commits: int = 1) -> TaskGraph:
    mid_commits = min(mid_commits, n_constraints)
    n_actions = max(n_actions, n_constraints + 2 + mid_commits)
    cids = [f"C{i + 1}" for i in range(n_constraints)]
    body = n_actions - 1 - mid_commits  # plus intermediate commits and the final commit
    stream_of = [i % n_constraints for i in range(body)]
    rng.shuffle(stream_of)
    actions: list[Action] = []
    last_in_stream: dict[int, str] = {}
    for i in range(body):
        aid = f"A{i + 1}"
        s = stream_of[i]
        nav = rng.random() < nav_frac and s in last_in_stream
        affects = [] if nav else [cids[s]]
        if not nav and rng.random() < cross_affect and n_constraints > 1:
            other = rng.choice([c for c in cids if c != cids[s]])
            affects.append(other)
        requires = []
        if s in last_in_stream and rng.random() < 0.6:
            requires.append(last_in_stream[s])
        for prev in actions:
            if prev.id not in requires and rng.random() < cross_prereq / max(1, len(actions) ** 0.5):
                requires.append(prev.id)
        actions.append(Action(id=aid, description=f"step {i + 1} of stream {s + 1}", kind=NAVIGATE if nav else EDIT,
                              requires=requires, affects=affects))
        last_in_stream[s] = aid
    gates: dict[str, list[str]] = {c: [] for c in cids}
    for j, s in enumerate(rng.sample(sorted(last_in_stream), min(mid_commits, len(last_in_stream)))):
        kid = f"A{body + j + 1}"
        actions.append(Action(id=kid, description=f"irreversible step of stream {s + 1}", kind=COMMIT,
                              requires=[last_in_stream[s]]))
        gates[cids[s]].append(kid)
    commit_id = f"A{n_actions}"
    sinks = [a.id for a in actions if not any(a.id in b.requires for b in actions)]
    actions.append(Action(id=commit_id, description="submit", kind=COMMIT, requires=sinks))
    constraints = [Constraint(id=c, description=f"constraint {c}", weight=float(rng.choice(weights)),
                              required_for=gates[c] + [commit_id]) for c in cids]
    graph = TaskGraph(constraints=constraints, actions=actions, task="synthetic")
    # Planner order: random legal order (uniform choice among ready actions)
    preds = build_precedence(graph).preds
    done, order = set(), []
    while len(order) < len(actions):
        ready = [a for a in preds if a not in done and preds[a] <= done]
        nxt = rng.choice(ready)
        order.append(nxt)
        done.add(nxt)
    by_id = graph.by_id()
    graph.actions = [by_id[a] for a in order]
    return graph
