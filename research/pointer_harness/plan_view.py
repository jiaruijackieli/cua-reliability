"""What the executor sees of the plan (11-26).

full     upstream Pointer: every milestone with [X] / [>] / [ ] markers (Plan.format()), at every step.
current  the closurefirst arm's default: only the current milestone (with its sub-milestones) and its position,
         plus the case-file values recorded in completed milestones. The values are data the later milestones
         need (the HAB closure planner has each read milestone record them; emr-hard-2, 11-12, entered 1 of 2
         ICD codes after losing them), not work to do, so they stay visible; nothing else from the plan does.

In the current view the plan tools act on the visible milestone only: update_milestone edits the current one,
add_milestone inserts right after it (an unseen plan has no position to choose), delete_milestone is not
available (the current milestone cannot be deleted upstream either; every other one is out of view).
"""
from __future__ import annotations

import re

PLAN_VIEWS = ("full", "current")

VIEW_NOTE = """

#### Plan view: current milestone only
You see only the current milestone, not the whole plan; the next one is shown after you call `mark_milestone_done`.
Do the current milestone's work and nothing beyond it: do not submit, send, sign, save or finalize anything unless
the current milestone asks for it, since a later milestone may first check the work. `update_milestone` works on the
current milestone only, `add_milestone` inserts a milestone right after the current one, and `delete_milestone` is
not available. Values recorded under "Case file" in completed milestones are listed with the current milestone.
Call `done` only once the plan says all milestones are completed."""

# "Case file:" / "Case file (Retest tab, page text):" -- but not the read-milestone instruction that quotes it
# ("... append 'Case file:' to it ...").
_CASE_FILE = re.compile(r"(?<!['\"])Case file\b[^:\n]{0,80}:")


def view_note(view: str) -> str:
    return VIEW_NOTE if view == "current" else ""


def case_file(description: str) -> str:
    """The values a milestone recorded after its last "Case file:" label, or "" if it recorded none."""
    found = list(_CASE_FILE.finditer(description))
    return description[found[-1].end():].strip() if found else ""


def render(plan, view: str = "full") -> str:
    if view not in PLAN_VIEWS:
        raise ValueError(f"plan view must be one of {PLAN_VIEWS}, got {view!r}")
    if plan is None:
        return "(no plan)"
    if view == "full" or not plan.milestones:
        return plan.format()
    n, i = len(plan.milestones), plan.current_milestone_idx
    lines: list[str] = []
    facts = [(k + 1, case_file(m.description)) for k, m in enumerate(plan.milestones[:i])]
    facts = [(k, f) for k, f in facts if f]
    if facts:
        lines.append("Case file (values recorded in completed milestones):")
        lines += [f"- from milestone {k}: {f}" for k, f in facts]
        lines.append("")
    if i >= n:
        lines.append(f"All {n} milestones completed.")
    else:
        m = plan.milestones[i]
        lines.append(f"Current milestone ({i + 1} of {n}):")
        lines.append(f"[>] {i + 1}. {m.description}")
        for j, sm in enumerate(m.sub_milestones):
            lines.append(f"     {'[x]' if sm.done else '[ ]'} {j + 1}. {sm.description}")
    if plan.infeasible_reason:
        lines.append(
            f"\nWARNING: The planner suggests this might be infeasible."
            f"\nREASON: {plan.infeasible_reason}"
            f"\nHOWEVER: Try to work through the milestones and declare the"
            " task infeasible if the task does happen to be infeasible.")
    return "\n".join(lines)


def restrict(plan, name: str, inp: dict, view: str) -> tuple[dict, str]:
    """(tool input to run, error) for a plan tool under `view`; the current view keeps tools on the visible
    milestone. Error "" means run the tool with the returned input."""
    if view != "current" or plan is None:
        return inp, ""
    current = plan.current_milestone_idx + 1  # 1-based, as the tools count
    if name == "update_milestone" and inp.get("milestone_idx") is not None and inp["milestone_idx"] != current:
        return inp, f"Only the current milestone ({current}) can be updated: the rest of the plan is not shown."
    if name == "delete_milestone":
        return inp, "delete_milestone is not available: only the current milestone is shown."
    if name == "add_milestone":
        return {**inp, "idx": min(current + 1, len(plan.milestones) + 1)}, ""
    return inp, ""
