import pytest

from ega.cli import _check_resets, _needs_reset, aggregate, build_parser, summarize


def _args(*extra):
    return build_parser().parse_args(["sweep", "--env", "miniwob.click-test", *extra])


def _row(env, policy, success, reward, termination="claimed_complete"):
    return {"model": "m", "env": env, "policy": policy, "success": success, "false_completion": False,
            "termination": termination, "env_steps": 10, "epochs": 2, "input_tokens": 1000,
            "output_tokens": 0, "progress": {"reward": reward}}


def test_aggregate_by_task_and_by_benchmark():
    rows = [_row("webarena.1", "ega", True, 1.0), _row("webarena.2", "ega", False, 0.0),
            _row("miniwob.click-test", "ega", True, 1.0, "env_done")]
    by_task = aggregate(rows)
    assert [(r["task"], r["n"]) for r in by_task] == [("miniwob.click-test", 1), ("webarena.1", 1), ("webarena.2", 1)]
    by_bench = {r["benchmark"]: r for r in aggregate(rows, by="benchmark")}
    assert by_bench["webarena"]["n"] == 2 and by_bench["webarena"]["success"] == 0.5
    assert "## By benchmark" in summarize(rows) and "## By task" in summarize(rows)


def test_webarena_resets_only_where_state_is_graded(monkeypatch):
    pytest.importorskip("webarena")
    from ega.envs.browser import benchmarks

    ids = benchmarks.task_ids("webarena")
    state = next(t for t in ids if benchmarks.webarena_changes_state(t))
    answer = next(t for t in ids if not benchmarks.webarena_changes_state(t))
    auto = _args()
    assert _needs_reset(auto, state) and not _needs_reset(auto, answer)
    assert not _needs_reset(auto, "miniwob.click-test")
    assert _needs_reset(_args("--webarena-reset", "always"), answer)
    assert not _needs_reset(_args("--webarena-reset", "never"), state)

    monkeypatch.delenv("WA_FULL_RESET", raising=False)
    with pytest.raises(SystemExit, match="WA_FULL_RESET"):
        _check_resets(auto, [state])
    _check_resets(auto, [answer], workers=4)  # nothing to reset: parallel is fine
    monkeypatch.setenv("WA_FULL_RESET", "http://reset")
    with pytest.raises(SystemExit, match="--workers 1"):
        _check_resets(auto, [state], workers=2)
    _check_resets(auto, [state])


def test_env_is_required():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run"])
