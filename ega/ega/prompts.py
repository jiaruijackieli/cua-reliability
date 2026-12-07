"""Prompts and runner-owned control tools."""

from __future__ import annotations

from ega.memory import EpochSeed, MemoryPolicy
from ega.types import ToolSpec

REPORT_SITUATION = "report_situation"
TASK_COMPLETE = "task_complete"
CHECKPOINT = "checkpoint"
CONTROL_TOOLS = {REPORT_SITUATION, TASK_COMPLETE, CHECKPOINT}


def control_tool_specs(policy: MemoryPolicy, answer_spec: str | None = None) -> list[ToolSpec]:
    """`answer_spec`: the environment grades a final answer (see Environment.answer_spec),
    which task_complete then carries."""
    description = ("Declare that the whole task is finished. Call only when the environment "
                   "shows that every requirement of the goal is met.")
    field = "summary"
    props: dict = {"summary": {"type": "string"}}
    if answer_spec is not None:
        description += " Your answer is graded."
        field, props = "answer", {"answer": {"type": "string", "description": answer_spec}}
    specs = [
        ToolSpec(
            TASK_COMPLETE,
            description,
            {"type": "object", "properties": props, "required": [field], "additionalProperties": False},
        )
    ]
    if policy.reconstruct:
        specs.append(ToolSpec(
            REPORT_SITUATION,
            "End the reconstruction phase by stating where the task stands. Every "
            "completed item must cite the observation that shows it is done.",
            {
                "type": "object",
                "properties": {
                    "completed": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "item": {"type": "string"},
                                "evidence": {"type": "string"},
                            },
                            "required": ["item", "evidence"],
                            "additionalProperties": False,
                        },
                    },
                    "remaining": {"type": "array", "items": {"type": "string"}},
                    "current_state": {"type": "string"},
                    "uncertainties": {"type": "array", "items": {"type": "string"}},
                    "next_step": {"type": "string"},
                },
                "required": ["completed", "remaining", "current_state", "uncertainties", "next_step"],
                "additionalProperties": False,
            },
        ))
    if policy.offers_checkpoint:
        specs.append(ToolSpec(
            CHECKPOINT,
            "Call after finishing a meaningful sub-goal. Your working memory will then be "
            "cleared and you will resume from what the environment shows.",
            {
                "type": "object",
                "properties": {"milestone": {"type": "string"}},
                "required": ["milestone"],
                "additionalProperties": False,
            },
        ))
    return specs


BASE_SYSTEM = """\
You operate a computer environment through the tools provided, working toward the goal \
you are given. The environment's current state is the ground truth about the task: \
when what you remember or expect disagrees with what you observe, the observation wins. \
When the environment shows that the goal is fully met, call task_complete."""

EGA_SYSTEM = """

Your working memory is periodically wiped. Each session starts with no record of earlier \
sessions - not even whether there were any - so anything done before is knowable only \
from the environment as it is now, and the environment may also have been changed by \
others since.

Every session opens with a reconstruction phase in which only observation tools work. \
Use it to establish, by looking, what is already done, what remains, and what state \
things are in; then call report_situation. Count an item as done only when you have \
seen evidence of it in this session, and cite that evidence. Plausibility is not \
evidence - if you have not seen it, treat it as unknown and check. After the report \
you can act normally.

A session can end at any point, so favour actions whose results are visible in the \
environment and verify important changes by observing them."""

CHECKPOINT_SYSTEM = """

When you finish a meaningful sub-goal, call checkpoint; a fresh session will pick up \
from the environment."""


def system_prompt(policy: MemoryPolicy) -> str:
    text = BASE_SYSTEM
    if policy.reconstruct:
        text += EGA_SYSTEM
    if policy.offers_checkpoint:
        text += CHECKPOINT_SYSTEM
    return text


def seed_text(seed: EpochSeed) -> str:
    """The opening user message for a context epoch (the screen is attached separately)."""
    parts = [f"<goal>\n{seed.goal}\n</goal>"]
    if seed.kind == "amnesia":
        parts.append(
            "A new session is starting. You have no memory of prior work. Reconstruct the "
            "current situation from the environment using observation tools, then call "
            "report_situation."
        )
        if seed.carried_text:
            parts.append(seed.carried_text)
    elif seed.kind == "summary":
        parts.append(
            "Your context was reset. Here is the progress summary you wrote before the reset:\n"
            f"<summary>\n{seed.carried_text}\n</summary>\nContinue the task."
        )
    elif seed.kind == "window":
        parts.append(
            "Older history has been dropped. Your most recent actions and their results:\n"
            f"<recent_actions>\n{seed.carried_text}\n</recent_actions>\nContinue the task."
        )
    else:
        parts.append("Begin the task.")
    if seed.observation.text:
        parts.append(f"<current_screen>\n{seed.observation.text}\n</current_screen>")
    elif seed.observation.image_png_b64:
        parts.append("The current screen is attached.")
    return "\n\n".join(parts)


SUMMARY_REQUEST = (
    "Your context is about to be reset. Write a progress summary for yourself to continue "
    "from: what is done, what remains, and any important details. Respond with text only "
    "and do not call any tools."
)

RECONSTRUCT_BUDGET_NOTE = (
    "Reconstruction budget reached. Call report_situation now with what you have observed."
)
RECONSTRUCT_ABANDONED_NOTE = (
    "Reconstruction phase ended without a report. All tools are now available; verify by "
    "observing before you change anything."
)
BLOCKED_IN_RECONSTRUCTION = (
    "Blocked: this session is still in its reconstruction phase, so only observation tools "
    "are available. Call report_situation first."
)
NO_TOOL_NOTE = (
    "No tool was called. Continue working with the tools, or call task_complete if the "
    "environment shows the goal is met."
)
HALTED = "Not executed: an earlier action in this turn failed."
UNVERIFIED_CLAIM = "unverified_claim"
BUDGET_EXHAUSTED = "Not executed: the episode's action budget is exhausted."
ENV_DONE = "Not executed: the environment has already ended the episode."
TRUNCATED = (
    "Not executed: your previous response was cut off (max_tokens) before it finished, so "
    "none of its tool calls were run. Re-issue the calls you still need."
)
