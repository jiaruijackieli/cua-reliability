"""Pointer's computer-use harness (https://www.pointer.ai/blog/sota) with an open-model executor.

Feasibility gate and milestone planner on Claude (claude_agents.py), one executor with every tool on an
OpenAI-compatible endpoint (executor.py), orchestrated for the OSWorld harness by agent.PointerAgent.
Upstream prompts, tool schemas, plan types and VM functions are vendored in research/vendor/pointer.
"""
