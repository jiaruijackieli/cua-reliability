"""ClosureBench: a benchmark for LLM dependency-graph generation.

Given a task, its constraints and its planned actions, a model must produce the prerequisite graph
(`requires`) and the action-constraint graph D(a, c) (`affects`). Predictions are scored against
hand-labeled gold graphs (scenarios.py) by graphgen_eval.py.
"""
