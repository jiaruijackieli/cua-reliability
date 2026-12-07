"""Pointer harness port (research/pointer_harness): parsing, GUI code, executor loop, orchestrator, wrapper.
No endpoint, VM or Claude calls: the executor's client and the VM tools are mocked."""
import io
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from pointer.types import AgentState, ExecutorAction, ExecutorDecision, FeasibilityResult, Milestone, Plan
from pointer.utils import ToolResult
from pointer_harness import executor as ex
from pointer_harness.agent import PointerAgent
from pointer_harness import claude_agents as ca
from pointer_harness.gui import gui_code, scaler
from pointer_harness import plan_view as pv


def png(color="white"):
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), color).save(buf, format="PNG")
    return buf.getvalue()


def call(name, **params):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in params.items())
    return f"<tool_call>\n<function={name}>\n{body}</function>\n</tool_call>"


def reply(*calls, think="thinking"):
    return f"{think}\n</think>\n\n" + "\n".join(calls)


class FakeEndpoint:
    """chat.completions.create returning scripted replies; records the messages it was sent."""

    def __init__(self, replies, prompt_tokens=1000):
        self.replies, self.sent, self.prompt_tokens = list(replies), [], prompt_tokens
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.sent.append(kwargs)
        usage = types.SimpleNamespace(prompt_tokens=self.prompt_tokens,
                                      model_dump=lambda: {"prompt_tokens": self.prompt_tokens, "completion_tokens": 10})
        return types.SimpleNamespace(choices=[types.SimpleNamespace(
            message=types.SimpleNamespace(content=self.replies.pop(0)), finish_reason="stop")], usage=usage)


def executor_with(replies, **kwargs):
    executor = ex.OpenExecutor("Qwen3.8-27B", "http://endpoint/v1", **kwargs)
    fake = FakeEndpoint(replies)
    executor._client = lambda: fake
    return executor, fake


def plan_state(*milestones):
    return AgentState(plan=Plan("task", [Milestone(m) for m in milestones or ("The task is done.",)]))


class TestParsing(unittest.TestCase):
    def setUp(self):
        self.functions = ex.tool_functions()

    def test_typed_parameters_and_thinking_ignored(self):
        text = ("I could " + call("click", coordinate="[1, 2]") + "\n</think>\n" +
                call("click", coordinate="[500, 300]", num_clicks="2", hold_keys='["ctrl"]') +
                call("type", text="hello", enter="true"))
        calls = ex.parse_tool_calls(text, self.functions)
        self.assertEqual([c["name"] for c in calls], ["click", "type"])
        self.assertEqual(calls[0]["input"], {"coordinate": [500, 300], "num_clicks": 2, "hold_keys": ["ctrl"]})
        self.assertEqual(calls[1]["input"], {"text": "hello", "enter": True})

    def test_string_values_keep_their_own_whitespace(self):
        calls = ex.parse_tool_calls("<tool_call>\n<function=type>\n<parameter=text>\n  a\tb\n\n</parameter>\n"
                                    "</function>\n</tool_call>", self.functions)
        self.assertEqual(calls[0]["input"]["text"], "  a\tb\n")
        code = "[x for x in range(3)]"  # a string parameter that looks like JSON stays a string
        self.assertEqual(ex.parse_tool_calls(call("run_python", code=code), self.functions)[0]["input"]["code"], code)

    def test_missing_wrapper_unquoted_list_and_bad_value(self):
        calls = ex.parse_tool_calls("<function=click>\n<parameter=coordinate>\n500, 300\n</parameter>\n</function>\n"
                                    + call("scroll", coordinate="[1, 1]", clicks="lots"), self.functions)
        self.assertEqual(calls[0]["input"]["coordinate"], [500, 300])
        self.assertIsNone(calls[0]["error"])
        self.assertIn("clicks", calls[1]["error"])

    def test_coordinate_space_and_prompt_edits(self):
        click = next(f for f in self.functions if f["function"]["name"] == "click")["function"]
        self.assertIn("0-999 relative space", click["description"])
        prompt = ex.system_prompt(self.functions)
        self.assertNotIn("1280x720", prompt)
        self.assertIn("Two failed attempts at the same mechanism", prompt)  # upstream's two-strikes rule

    def test_gate_has_upstreams_tools_and_web_search(self):
        names = [t.schema["name"] for t in ca.GATE_TOOLS]
        self.assertEqual(names, ["probe_bash", "probe_python", "probe_chrome_cdp", "read_file", "list_windows",
                                 "screenshot", "web_search", "web_fetch", "click", "type", "scroll", "hotkey",
                                 "hold_and_press", "wait", "open", "switch_applications", "report_feasible",
                                 "report_infeasible"])
        gate = ca.FeasibilityGate(env=None, knowledge=None, client=object())
        with mock.patch.object(ca.ptools, "web_search", return_value=ToolResult(output="[]")) as search, \
                mock.patch.object(ca.ptools, "web_extract", return_value=ToolResult(output="[]")) as fetch:
            gate._dispatch("web_search", {"query": "vlc ambient light"})
            gate._dispatch("web_fetch", {"urls": ["https://wiki.videolan.org"]})
        search.assert_called_once_with("vlc ambient light", 5)
        fetch.assert_called_once_with(["https://wiki.videolan.org"], 8000)


class TestGuiCode(unittest.TestCase):
    def test_click_scaling_and_hold_keys(self):
        code = gui_code("click", {"coordinate": [999, 0], "num_clicks": 2, "hold_keys": ["ctrl"]}, scaler((999, 999)))
        self.assertIn("pyautogui.keyDown('ctrl'); pyautogui.click(x=1920, y=0, clicks=2, button='left'); "
                      "pyautogui.keyUp('ctrl')", code)
        self.assertIn("x=960, y=540", gui_code("click", {"coordinate": [640, 360]}, scaler((1280, 720))))

    def test_type_and_keys(self):
        self.assertIn("pyautogui.write('hi', interval=0.05); pyautogui.press('enter')",
                      gui_code("type", {"text": "hi", "enter": True}, scaler((999, 999))))
        self.assertIn("pyperclip.copy('café')", gui_code("type", {"text": "café"}, scaler((999, 999))))
        self.assertIn("pyautogui.hotkey('ctrl', 'pagedown')",
                      gui_code("hotkey", {"keys": ["Ctrl", "page_down"]}, scaler((999, 999))))
        self.assertIsNone(gui_code("run_bash", {}, scaler((999, 999))))
        compile(gui_code("switch_applications", {"app_code": "gimp"}, scaler((999, 999))), "<gui>", "exec")


class TestExecutor(unittest.TestCase):
    def test_code_tools_stay_inside_one_step_until_a_gui_action(self):
        executor, fake = executor_with([reply(call("run_bash", script="ls ~/Desktop")),
                                        reply(call("click", coordinate="[500, 500]"), call("type", text="never"))])
        with mock.patch.object(ex, "run_tool", return_value=ToolResult(output="cola.png")) as run_tool:
            action, _ = executor.run("Crop it", plan_state(), "SHOT")
        self.assertIn("pyautogui.click(x=960, y=540", action)
        run_tool.assert_called_once()
        self.assertEqual(len(executor.stats), 2)
        second = fake.sent[1]["messages"]
        self.assertIn("cola.png", second[-1]["content"][0]["text"])  # tool output reached the model
        self.assertEqual(executor.tool_counts, {"run_bash": 1, "click": 1})
        # The skipped call and the GUI result wait for the next step's turn, before its screenshot
        self.assertEqual([b["type"] for b in executor.pending].count("text"), 4)
        self.assertIn(ex.NOT_EXECUTED_TEXT, executor.pending[2]["text"])

    def test_milestones_done_and_no_tool_reply(self):
        executor, fake = executor_with(["I am done.", reply(call("mark_milestone_done"), call("done", summary="ok"))])
        state = plan_state("A is true.", "B is true.")
        action, state = executor.run("task", state, "SHOT")
        self.assertEqual(action.decision, ExecutorDecision.DONE)
        self.assertEqual(state.plan.current_milestone_idx, 1)
        self.assertEqual(fake.sent[1]["messages"][-1]["content"][-1]["text"], ex.NO_TOOL_TEXT)

    def test_budget_exhausted_and_phantom_tools(self):
        executor, _ = executor_with([reply(call("triple_click", coordinate="[1, 1]"))] * 3, inner_budget=3)
        action, _ = executor.run("task", plan_state(), "SHOT")
        self.assertIsNone(action)
        self.assertEqual(executor.unknown_tools, ["triple_click"] * 3)

    def test_image_window_and_thinking_history(self):
        executor, fake = executor_with([reply(call("wait", seconds="1"), think=f"secret{i}") for i in range(7)])
        for i in range(7):
            executor.run("task", plan_state(), f"SHOT{i}")
        messages = executor.build_messages()
        urls = [b["image_url"]["url"] for m in messages[1:] if m["role"] == "user" for b in m["content"]
                if b["type"] == "image_url"]
        self.assertEqual(urls, [f"data:image/png;base64,SHOT{i}" for i in range(2, 7)])
        assistant = [m["content"] for m in messages if m["role"] == "assistant"]
        # Only the reply after the newest screenshot keeps its thinking
        self.assertEqual([a.startswith("secret") for a in assistant], [False] * 6 + [True])
        self.assertIn(ex.REMOVED_IMAGE_TEXT, str(messages))
        self.assertTrue(all(len([b for m in s["messages"] for b in (m["content"] if isinstance(m["content"], list)
                                                                     else []) if b.get("type") == "image_url"]) <= 5
                            for s in fake.sent))

    def test_thinking_kept_within_the_current_step(self):
        executor, fake = executor_with([reply(call("list_windows"), think="plan A"), reply(call("wait", seconds="1"))])
        with mock.patch.object(ex, "run_tool", return_value=ToolResult(output="win")):
            executor.run("task", plan_state(), "SHOT")
        self.assertIn("plan A", fake.sent[1]["messages"][-2]["content"])

    def test_compaction_keeps_a_user_first_tail(self):
        replies = [reply(call("wait", seconds="1"))] * 12 + ["## Task\nx\n## State\ny"] + [reply(call("wait", seconds="1"))]
        executor, fake = executor_with(replies, context_tokens=1000)
        fake.prompt_tokens = 10
        for i in range(12):
            executor.run("task", plan_state(), f"S{i}")
        fake.prompt_tokens = 900
        executor.last_prompt_tokens = 900
        executor.run("task", plan_state(), "S12")
        self.assertEqual(len(executor.compactions), 1)
        self.assertEqual(executor.history[0]["role"], "user")
        self.assertIn("<CONTEXT_SUMMARY>", executor.history[0]["content"][0]["text"])
        self.assertFalse(fake.sent[12]["extra_body"]["chat_template_kwargs"]["enable_thinking"])


class TestPointerAgent(unittest.TestCase):
    def make(self, infeasible):
        agent = PointerAgent("Qwen3.8-27B", "http://endpoint/v1")
        patches = [mock.patch("pointer_harness.agent.KnowledgeBank"),
                   mock.patch("pointer_harness.agent.FeasibilityGate"),
                   mock.patch("pointer_harness.agent.Planner")]
        kb, gate, planner = (p.start() for p in patches)
        for p in patches:
            self.addCleanup(p.stop)
        gate.return_value.run.return_value = FeasibilityResult(infeasible, "probed")
        planner.return_value.run.return_value = Plan("t", [Milestone("Done.")])
        agent.reset(vm_ip="10.0.0.1")
        return agent, gate, planner

    def test_infeasible_gate_fails_without_planning(self):
        agent, gate, planner = self.make(infeasible=True)
        self.assertEqual(agent.predict("task", {"screenshot": png()})[1], ["FAIL"])
        planner.assert_not_called()
        self.assertEqual(agent.report["decision"]["by"], "gate")

    def test_feasible_runs_planner_then_executor(self):
        agent, gate, planner = self.make(infeasible=False)
        agent.executor.run = mock.Mock(side_effect=[("pyautogui.click(1, 2)", agent.state), (None, agent.state),
                                                    (ExecutorAction(ExecutorDecision.FAIL, "stuck"), agent.state)])
        self.assertEqual(agent.predict("task", {"screenshot": png()})[1], ["pyautogui.click(1, 2)"])
        self.assertEqual(agent.predict("task", {"screenshot": png()})[1], ["WAIT"])
        self.assertEqual(agent.predict("task", {"screenshot": png()})[1], ["FAIL"])
        gate.return_value.run.assert_called_once()
        planner.return_value.run.assert_called_once()
        self.assertEqual(agent.env.vm_ip, "10.0.0.1")
        self.assertEqual(agent.report["decision"], {"by": "executor", "action": "FAIL", "reason": "stuck"})


class FakeClaude:
    """messages.stream returning scripted text replies; records each request."""

    def __init__(self, texts):
        self.texts, self.sent = list(texts), []
        self.messages = self

    def stream(self, **kw):
        self.sent.append(kw)
        text = self.texts.pop(0)
        final = types.SimpleNamespace(
            content=[types.SimpleNamespace(type="text", text=text)], stop_reason="end_turn",
            usage=types.SimpleNamespace(model_dump=lambda: {"input_tokens": 100, "output_tokens": 10}))
        cm = mock.MagicMock()
        cm.__enter__.return_value.get_final_message.return_value = final
        return cm


CLOSURE_PLAN = json.dumps({
    "constraints": [{"id": "C1", "description": "A1 holds 5", "weight": 3, "check": "read A1", "required_for": ["A3"]},
                    {"id": "C2", "description": "B1 holds 7", "weight": 2, "check": "read B1", "required_for": ["A3"]}],
    "actions": [{"id": "A1", "description": "Type 5 in A1", "kind": "edit"},
                {"id": "A2", "description": "Type 7 in B1", "kind": "edit"},
                {"id": "A3", "description": "Save as total.xlsx", "kind": "commit"}]})
CLOSURE_GRAPH = json.dumps({"actions": [{"id": "A1", "requires": [], "affects": ["C1"]},
                                        {"id": "A2", "requires": [], "affects": ["C2"]},
                                        {"id": "A3", "requires": ["A1", "A2"], "affects": []}]})


class TestClosurePlanner(unittest.TestCase):
    def test_schedule_becomes_milestones_with_checks_after_closure(self):
        from pointer_harness.closure_planner import ClosurePlanner
        fake = FakeClaude([CLOSURE_PLAN, CLOSURE_GRAPH])
        kb = mock.Mock(format_for_prompt=mock.Mock(return_value="LibreOffice 7.3"))
        planner = ClosurePlanner(kb, "claude-x", "max", client=fake)
        plan = planner.run("Put 5 in A1 and 7 in B1, save as total.xlsx", png())
        texts = [m.description for m in plan.milestones]
        self.assertEqual(len(texts), 5)
        # Each check right after the step that closes its constraint, and before the commit
        self.assertEqual(texts[0], "Type 5 in A1")
        self.assertTrue(texts[1].startswith("Checkpoint: confirm that") and "A1 holds 5 (check: read A1)" in texts[1])
        self.assertEqual(texts[2], "Type 7 in B1")
        self.assertIn("B1 holds 7", texts[3])
        self.assertTrue(texts[4].endswith("(only once the checkpoints above hold)"))
        self.assertEqual(planner.info["schedule"]["steps"], ["A1", "V:C1", "A2", "V:C2", "A3"])
        # Same model / effort / max_tokens settings as Pointer's planner; knowledge and screenshot in stage 1
        first = fake.sent[0]
        self.assertEqual((first["model"], first["output_config"], first["max_tokens"]), ("claude-x", {"effort": "max"},
                                                                                         32000))
        blocks = first["messages"][0]["content"]
        self.assertEqual(blocks[0]["type"], "image")
        self.assertIn("LibreOffice 7.3", blocks[1]["text"])
        self.assertEqual(planner.usage_totals()["calls"], 2)
        self.assertEqual(planner.usage_totals()["input_tokens"], 200)

    def test_consecutive_checks_merge_and_planner_extras(self):
        from pointer_harness.closure_planner import ClosurePlanner
        plan_json = json.dumps({
            "constraints": [{"id": "C1", "description": "A1 holds 5", "weight": 3},
                            {"id": "C2", "description": "B1 holds 7", "weight": 3}],
            "actions": [{"id": "A1", "description": "A1 and B1 filled in", "kind": "edit"},
                        {"id": "A2", "description": "Calc shows the saved sheet", "kind": "navigate"}],
            "infeasible_reason": "needs Excel"})
        graph_json = json.dumps({"actions": [{"id": "A1", "requires": [], "affects": ["C1", "C2"]},
                                             {"id": "A2", "requires": ["A1"], "affects": []}], "derived": []})
        fake = FakeClaude([plan_json, graph_json])
        plan = ClosurePlanner(None, "claude-x", client=fake).run("t", None)
        texts = [m.description for m in plan.milestones]
        self.assertEqual(len(texts), 3)
        self.assertIn("(1) A1 holds 5; (2) B1 holds 7", texts[1])
        self.assertEqual(plan.infeasible_reason, "needs Excel")
        # The milestone planner prompt (with the date) and the derived-constraint graph prompt were used
        self.assertIn("outcome, not a procedure", fake.sent[0]["system"])
        self.assertIn("Today is", fake.sent[0]["system"])
        self.assertIn("DERIVED", fake.sent[1]["system"])

    def test_planning_failure_falls_back_like_pointer(self):
        from pointer_harness.closure_planner import ClosurePlanner
        planner = ClosurePlanner(None, "claude-x", client=FakeClaude(["not json"] * 3))
        plan = planner.run("do it", None)
        self.assertEqual([m.description for m in plan.milestones], ["Complete the task: do it"])
        self.assertIn("error", planner.info)

    def test_closurefirst_agent_swaps_the_planner_and_the_plan_view(self):
        pointer = PointerAgent("Qwen3.8-27B", "http://endpoint/v1")
        agent = PointerAgent("Qwen3.8-27B", "http://endpoint/v1", planning="closurefirst",
                             closure_options={"graph_samples": 3})
        # 11-26: closurefirst's executor sees only the current milestone; the prompt gains just that note
        self.assertEqual((pointer.plan_view, agent.plan_view), ("full", "current"))
        self.assertEqual(agent.executor.system, pointer.executor.system + pv.VIEW_NOTE)
        self.assertEqual(agent.executor.functions, pointer.executor.functions)
        full = PointerAgent("Qwen3.8-27B", "http://endpoint/v1", planning="closurefirst", plan_view="full")
        self.assertEqual(full.executor.system, pointer.executor.system)  # the 11-02..11-16 closurefirst arm
        patches = [mock.patch("pointer_harness.agent.KnowledgeBank"),
                   mock.patch("pointer_harness.agent.FeasibilityGate"),
                   mock.patch("pointer_harness.agent.Planner"),
                   mock.patch("pointer_harness.agent.ClosurePlanner")]
        kb, gate, planner, closure = (p.start() for p in patches)
        for p in patches:
            self.addCleanup(p.stop)
        gate.return_value.run.return_value = FeasibilityResult(False, "ok")
        closure.return_value.run.return_value = Plan("t", [Milestone("Done.")])
        agent.reset(vm_ip="10.0.0.1")
        agent.executor.run = mock.Mock(return_value=("pyautogui.click(1, 2)", agent.state))
        agent.predict("task", {"screenshot": png()})
        planner.assert_not_called()
        gate.return_value.run.assert_called_once()
        self.assertEqual(closure.call_args.kwargs, {"graph_samples": 3})
        self.assertEqual(agent.report["planning"], "closurefirst")
        with self.assertRaises(ValueError):
            PointerAgent("m", "http://e/v1", planning="periodic")


class TestProxyTasks(unittest.TestCase):
    def test_proxy_tagged_tasks_are_never_run(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import osworld_baseline
        examples = osworld_baseline.ROOT / "OSWorld/evaluation_examples"
        for name in ("pilot_multi30", "test_all", "test_nogdrive", "test_small", "test_infeasible"):
            meta = json.loads((examples / f"{name}.json").read_text())
            self.assertFalse([t for d, ids in meta.items() for t in ids if osworld_baseline.proxy_task(d, t)], name)
        multi30 = json.loads((examples / "pilot_multi30.json").read_text())["multi_apps"]
        self.assertEqual(len(set(multi30)), 30)
        order = json.loads((osworld_baseline.ROOT / "research/task_order.json").read_text())
        self.assertTrue(all(sorted(v) == sorted(multi30) for v in order.values() if isinstance(v, list)))
        # Passing a removed task by id still does not run it
        tasks = [("multi_apps", "5990457f-2adb-467b-a4af-5c857c92d762"),
                 ("multi_apps", "91190194-f406-4cd6-b3f9-c43fac942b22")]
        self.assertEqual(osworld_baseline.drop_proxy_tasks(tasks), tasks[1:])


def _claim_many(qdir, host, n, out):
    import task_queue
    out.put([task_queue.claim(qdir, host) for _ in range(n)])


class TestTaskQueue(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.qdir = self.tmp.name + "/q"

    def tearDown(self):
        self.tmp.cleanup()

    def test_claims_in_order_once_each_then_empty(self):
        import task_queue
        task_queue.init(self.qdir, ["multi_apps/a", "multi_apps/b"])
        with self.assertRaises(AssertionError):  # initialised once: a rerun can't hand out tasks again
            task_queue.init(self.qdir, ["multi_apps/a"])
        client = task_queue.Client(self.qdir, "A")
        self.assertEqual([client.claim(), client.claim(), client.claim()],
                         [("multi_apps", "a"), ("multi_apps", "b"), None])
        state = json.loads(Path(self.qdir, "queue.json").read_text())
        self.assertEqual([(c["task"], c["host"]) for c in state["claimed"]], [("multi_apps/a", "A"), ("multi_apps/b", "A")])

    def test_concurrent_claims_never_hand_out_a_task_twice(self):
        import multiprocessing
        import task_queue
        tasks = [f"multi_apps/t{i}" for i in range(40)]
        task_queue.init(self.qdir, tasks)
        ctx = multiprocessing.get_context("spawn")
        out = ctx.Queue()
        procs = [ctx.Process(target=_claim_many, args=(self.qdir, h, 12, out)) for h in "ABCD"]
        for proc in procs:
            proc.start()
        got = [t for _ in procs for t in out.get(timeout=60) if t]
        for proc in procs:
            proc.join()
        self.assertEqual(sorted(got), sorted(tasks))

    def test_run_queue_caps_slots_retries_in_place_and_skips_proxy(self):
        import concurrent.futures
        import osworld_pointer
        claims = iter([("multi_apps", f"t{i}") for i in range(5)]
                      + [("multi_apps", "5990457f-2adb-467b-a4af-5c857c92d762"), None])  # a proxy task, then empty

        class Client:
            calls = 0

            def claim(self):
                Client.calls += 1
                return next(claims)
        submitted, peak, running = [], [0], [0]

        class Pool:
            def submit(self, fn, args, domain, task_id):
                running[0] += 1
                peak[0] = max(peak[0], running[0])
                submitted.append(task_id)
                f = concurrent.futures.Future()
                status = "infrastructure_error" if task_id == "t1" and submitted.count("t1") == 1 else "evaluated"
                f.set_result({"task_id": task_id, "status": status, "score": 1.0})
                return f

        def wait(fs, return_when):
            done = {next(iter(fs))}
            running[0] -= 1
            return done, set(fs) - done
        results = []
        args = types.SimpleNamespace(num_envs=2, model="M", result_dir="R")
        proxy = lambda d, t: t.startswith("5990457f")  # noqa: E731 (the real check: TestProxyTasks)
        with mock.patch.object(osworld_pointer.concurrent.futures, "wait", wait), \
                mock.patch.object(osworld_pointer, "archive_attempt") as archive, \
                mock.patch.object(osworld_pointer.osworld_baseline, "proxy_task", proxy):
            osworld_pointer.run_queue(args, Pool(), Client(), results.append)
        self.assertEqual(peak[0], 2)  # never more desktops than --num-envs
        archive.assert_called_once_with(args, "multi_apps", "t1")
        self.assertEqual(sorted(submitted), ["t0", "t1", "t1", "t2", "t3", "t4"])  # proxy task never submitted
        self.assertEqual(sorted(r["task_id"] for r in results), ["t0", "t1", "t2", "t3", "t4"])
        self.assertTrue(all(r["status"] == "evaluated" for r in results))

    def test_unreachable_queue_stops_claiming_but_finishes_running_tasks(self):
        import concurrent.futures
        import osworld_pointer

        class Client:
            n = 0

            def claim(self):
                Client.n += 1
                if Client.n > 1:
                    raise RuntimeError("queue unreachable")
                return ("multi_apps", "t0")

        class Pool:
            def submit(self, fn, args, domain, task_id):
                f = concurrent.futures.Future()
                f.set_result({"task_id": task_id, "status": "evaluated", "score": 0})
                return f
        results = []
        with mock.patch.object(osworld_pointer.osworld_baseline, "proxy_task", lambda d, t: False):
            osworld_pointer.run_queue(types.SimpleNamespace(num_envs=8, model="M", result_dir="R"), Pool(), Client(),
                                      results.append)
        self.assertEqual([r["task_id"] for r in results], ["t0"])
        self.assertEqual(Client.n, 2)

    def test_archive_attempt_matches_the_shell_retry_layout(self):
        import osworld_pointer
        run = Path(self.tmp.name) / "run"
        task = run / "pointer/M/multi_apps/t1"
        task.mkdir(parents=True)
        (task / "status.json").write_text('{"status": "infrastructure_error"}')
        osworld_pointer.archive_attempt(types.SimpleNamespace(result_dir=str(run / "pointer"), model="M"),
                                        "multi_apps", "t1")
        self.assertFalse(task.exists())
        [kept] = (run / "_infrastructure_attempts/pointer/t1").iterdir()
        self.assertTrue((kept / "status.json").exists())
        self.assertIn("pointer t1", (run / "infrastructure-retries.log").read_text())


class TestWrapper(unittest.TestCase):
    def test_worker_patch_builds_the_pointer_agent(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import osworld_pointer
        args = types.SimpleNamespace(model="Qwen3.8-27B", base_url="http://endpoint/v1", claude_model="m",
                                     gate_effort="high", planner_effort="max", no_gate=False, max_tokens=16384,
                                     inner_budget=20, context_tokens=131072)
        original = osworld_pointer.osworld_baseline.make_agent
        try:
            with mock.patch.object(osworld_pointer.osworld_baseline, "one_task", lambda *a: None):
                osworld_pointer.one_task({}, "multi_apps", "t")
            agent = osworld_pointer.osworld_baseline.make_agent(args)
        finally:
            osworld_pointer.osworld_baseline.make_agent = original
        self.assertIsInstance(agent, PointerAgent)
        self.assertEqual(agent.claude_model, "m")
        self.assertEqual(agent.inference_stats, [])
        args.planning, args.graph_samples, args.graph_review, args.closure_rule = "closurefirst", 2, True, "gain"
        agent = osworld_pointer.make_agent(args)
        self.assertEqual(agent.planning, "closurefirst")
        self.assertEqual(agent.closure_options, {"graph_samples": 2, "graph_review": True, "rule": "gain",
                                                 "graph_derived": True})


class TestPlanView(unittest.TestCase):
    """11-26: the closurefirst arm's executor sees only the current milestone (+ the case file)."""
    INSTRUCTION = ("Before marking this done, use update_milestone to append 'Case file:' to it, listing every "
                   "value read, exactly as displayed.")

    def plan(self):
        return Plan("task", [Milestone("Referral read. " + self.INSTRUCTION),
                             Milestone("Clinical notes downloaded."),
                             Milestone("Payer B form filled with every code."),
                             Milestone("Checkpoint: confirm that every code is on the form."),
                             Milestone("Payer B request submitted.")])

    def test_full_view_is_upstream(self):
        plan = self.plan()
        self.assertEqual(pv.render(plan, "full"), plan.format())

    def test_case_file_values_but_not_the_instruction_that_quotes_it(self):
        self.assertEqual(pv.case_file("Referral read. " + self.INSTRUCTION), "")
        # real formats from closurefirst-vs-pointer-hab-10task-20261116
        self.assertEqual(pv.case_file("Read the codes. " + self.INSTRUCTION + " Case file: ICD-10 M17.11 | CPT 27447"),
                         "ICD-10 M17.11 | CPT 27447")
        self.assertEqual(pv.case_file("Read the EOB. Case file (Retest tab, page text): CO-18, N657"), "CO-18, N657")
        self.assertEqual(pv.case_file("Open REF-304. Case file:\nPATIENT: Drake, Emily"), "PATIENT: Drake, Emily")

    def test_current_view_shows_only_the_current_milestone_and_recorded_values(self):
        plan = self.plan()
        plan.update_milestone(1, "Referral read. " + self.INSTRUCTION + " Case file: ICD-10 M17.11, M25.561")
        plan.mark_current_completed()
        plan.mark_current_completed()
        plan.set_sub_milestones(["open the form", "type the codes"])
        text = pv.render(plan, "current")
        self.assertIn("Current milestone (3 of 5):\n[>] 3. Payer B form filled with every code.", text)
        self.assertIn("     [ ] 1. open the form", text)
        self.assertIn("- from milestone 1: ICD-10 M17.11, M25.561", text)
        for hidden in ("Referral read", "Clinical notes", "Checkpoint", "submitted", "update_milestone"):
            self.assertNotIn(hidden, text)
        while plan.current_milestone_idx < 5:
            plan.mark_current_completed()
        self.assertIn("All 5 milestones completed.", pv.render(plan, "current"))

    def test_plan_tools_stay_on_the_visible_milestone(self):
        plan = self.plan()
        plan.mark_current_completed()  # current = 2
        self.assertIn("Only the current milestone (2)",
                      ex.plan_tool(plan, "update_milestone", {"milestone_idx": 4, "new_description": "x"},
                                   "current").error)
        self.assertEqual(plan.milestones[3].description, "Checkpoint: confirm that every code is on the form.")
        self.assertIn("not available", ex.plan_tool(plan, "delete_milestone", {"milestone_idx": 4}, "current").error)
        self.assertEqual(len(plan.milestones), 5)
        out = ex.plan_tool(plan, "add_milestone", {"description": "Fax number confirmed.", "idx": 5}, "current")
        self.assertIsNone(out.error)
        self.assertEqual(plan.milestones[2].description, "Fax number confirmed.")  # right after the current one
        done = ex.plan_tool(plan, "mark_milestone_done", {}, "current").output
        self.assertIn("[>] 3. Fax number confirmed.", done)
        self.assertNotIn("Checkpoint", done)
        # the full view keeps upstream's behavior
        self.assertIsNone(ex.plan_tool(plan, "delete_milestone", {"milestone_idx": 5}, "full").error)

    def test_executor_prompt_shows_the_current_view(self):
        executor, fake = executor_with([reply(call("click", coordinate="[500, 500]"))], plan_view="current")
        state = AgentState(plan=self.plan())
        executor.run("Submit the prior auth", state, "SHOT")
        text = fake.sent[0]["messages"][-1]["content"][-1]["text"]
        self.assertIn("Current milestone (1 of 5)", text)
        self.assertNotIn("Payer B request submitted", text)
        self.assertIn("Plan view: current milestone only", fake.sent[0]["messages"][0]["content"])
        with self.assertRaises(ValueError):
            ex.OpenExecutor("m", "http://endpoint/v1", plan_view="next")


if __name__ == "__main__":
    unittest.main()
