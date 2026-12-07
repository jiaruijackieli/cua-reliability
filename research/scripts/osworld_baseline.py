"""Baseline-only matched OSWorld evaluation using the pinned UI-Mate GUI harness.

All checkpoints receive the same prompt, screenshot history, action protocol and
generation settings. No demonstrations, planner, graph, ledger, or closure policy.
--prompt bare (default, the policy-none arm): no system prompt or harness text at all, only the
benchmark's instruction and screenshots; the tool schema goes through the API's tools field.
--prompt harness: the UI-Mate system prompt (what the closure arms build on).
Infrastructure errors have no score and remain separate from evaluated failures.
"""
import argparse
import concurrent.futures
import hashlib
import json
import logging
import multiprocessing
import os
from pathlib import Path
import re
import signal
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "OSWorld"), str(ROOT / "research/vendor")]


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n")
    temp.replace(path)


# OSWorld marks tasks that need a residential proxy "proxy": true (Google Scholar and other sites block AWS
# addresses, and the grader reads the same sites). There is no proxy here, so those tasks are never run
# (user, 2026-10-26): they are removed from every task list (56 of 369). pilot_multi30's 7 were replaced by
# the next non-proxy tasks of its own seeded draw (Random(0).sample of test_nogdrive multi_apps), so it is
# 30 tasks again. This filter also drops any passed by id.
def proxy_task(domain, task_id):
    example = ROOT / "OSWorld/evaluation_examples/examples" / domain / (task_id + ".json")
    return bool(json.loads(example.read_text()).get("proxy"))


def drop_proxy_tasks(tasks):
    skipped = [t for d, t in tasks if proxy_task(d, t)]
    if skipped:
        print(f"Skipping {len(skipped)} proxy-tagged task(s): {' '.join(skipped)}", flush=True)
    return [(d, t) for d, t in tasks if t not in skipped]


# Qwen-native computer_use action names the pinned parser does not know, mapped
# to the UI-Mate equivalent. Unknown actions parse to FAIL and end the episode.
# Qwen's `key` presses its keys together, which is UI-Mate's `hotkey`.
ACTION_ALIASES = {"key": "hotkey", "key_press": "hotkey", "left_click_drag": "drag",
                  "hscroll": "scroll", "terminate": "finished", "screenshot": "wait"}
KNOWN_ACTIONS = {"left_click", "click", "right_click", "middle_click", "double_click",
                 "triple_click", "drag", "mouse_move", "type", "hotkey", "press", "key_down",
                 "key_up", "scroll", "wait", "call_user", "finished", *ACTION_ALIASES}


def normalize_response(content):
    """Repair the format slips seen on 2026-10-22/24; return (content, repairs).

    Qwen3.8-27B wrote its <action> description as plain text before a well-formed
    <tool_call>; Qwen3.5-9B also dropped the opening <tool_call> tag, or fused
    <action> with the call (`<action>left_click\\n</parameter>...</tool_call>`).
    Both Qwen models use native action names (ACTION_ALIASES). The pinned parser
    turns each into FAIL at that step. Responses with no recognisable
    computer_use call are left unchanged, so genuine non-answers still fail.
    """
    from agents.ui_mate_agent import extract_action_text, extract_xml_tool_calls
    repairs = []
    head, sep, body = content.rpartition("</think>")
    head += sep
    fused = re.search(r"<action>\s*(\w+)[ \t]*(\[[^\]\n]*\])?\s*</parameter>(.*?)</function>\s*(?:</tool_call>)?",
                      body, re.DOTALL)
    if "<function=computer_use>" not in body and fused and fused.group(1) in KNOWN_ACTIONS:
        name, coordinate, rest = fused.groups()
        params = f"<parameter=action>\n{name}\n</parameter>"
        if coordinate:
            params += f"\n<parameter=coordinate>\n{coordinate}\n</parameter>"
        body = (body[:fused.start()] + f"<action>{name} {coordinate or ''}".rstrip() + "</action>\n"
                f"<tool_call>\n<function=computer_use>\n{params}{rest}</function>\n</tool_call>"
                + body[fused.end():])
        repairs.append("fused_action_tool_call")
    if body.count("<tool_call>") < body.count("<function=computer_use>"):
        body = re.sub(r"</?tool_call>", "", body)
        body = re.sub(r"(<function=computer_use>.*?</function>)", r"<tool_call>\n\1\n</tool_call>",
                      body, flags=re.DOTALL)
        repairs.append("tool_call_tag")
    content = head + body
    calls = extract_xml_tool_calls(content)
    if calls and not extract_action_text(content):
        prose = " ".join(body[:body.find("<tool_call>")].split())
        if not prose:
            target = calls[0].get("coordinate") or calls[0].get("text") or ""
            prose = f"{calls[0].get('action', 'act')} {target}".strip()
        body = body.replace("<tool_call>", f"<action>{prose}</action>\n<tool_call>", 1)
        content = head + body
        repairs.append("action_block")

    def alias(match):
        name = match.group(1)
        repairs.append("action_alias:" + name)
        extra = "\n<parameter=direction>\nhorizontal\n</parameter>" if name == "hscroll" else ""
        return f"<parameter=action>\n{ACTION_ALIASES[name]}\n</parameter>{extra}"

    body = re.sub(r"<parameter=action>\s*(%s)\s*</parameter>" % "|".join(ACTION_ALIASES), alias, body)

    # The pinned parser strips every parameter value, so `type` loses a trailing
    # "\n" (run the command) or "\t" (next cell), and a lone " " becomes an empty
    # call that parses to FAIL. Values sit between one wrapper newline on each side;
    # edge whitespace inside them is re-expressed as key presses around the typing.
    def type_edges(match):
        block = match.group(0)
        if not re.search(r"<parameter=action>\s*type\s*</parameter>", block):
            return block
        text = re.search(r"<parameter=text>(.*?)</parameter>", block, re.DOTALL)
        if not text:
            return block
        value = text.group(1)
        value = value[1:] if value.startswith("\n") else value
        value = value[:-1] if value.endswith("\n") else value
        core = value.strip()
        lead = value[:len(value) - len(value.lstrip())]
        trail = value[len(value.rstrip()):] if core else ""
        if not lead and not trail:
            return block
        keys = {"\n": "enter", "\t": "tab", " ": "space"}

        def press(chars):
            names = [keys[c] for c in chars if c in keys]
            return (f"<tool_call>\n<function=computer_use>\n<parameter=action>\npress\n</parameter>\n"
                    f"<parameter=keys>\n{json.dumps(names)}\n</parameter>\n</function>\n</tool_call>") if names else ""

        typed = block[:text.start(1)] + f"\n{core}\n" + block[text.end(1):] if core else ""
        repairs.append("type_edge_whitespace")
        return "\n".join(part for part in (press(lead), typed, press(trail)) if part)

    body = re.sub(r"<tool_call>.*?</tool_call>", type_edges, body, flags=re.DOTALL)
    return head + body, repairs


# The prompt's only ways to end a task are computer_use `finished` and `call_user`. The pinned
# parser also ends it (FAIL/DONE) on a response it cannot execute: prose with no tool call,
# an <action> without a call, an unknown action. On 2026-10-26 such slips ended episodes
# mid-task, so they are re-asked (same screenshot, with a note) up to FORMAT_RETRIES times
# per step before the parser's FAIL/DONE stands. The note is needed: sampling is seeded, so
# an identical request would return the identical response.
FORMAT_RETRIES = 2
ENDING_ACTIONS = ("finished", "call_user")
FORMAT_NOTE = ("[harness] Nothing from your previous response was executed: {error}. Reply again with "
               "one <action> description and its <tool_call> for computer_use. To end the task, call "
               "computer_use with action=finished and status=success or failure; a reply without a "
               "computer_use call ends nothing and is not executed.")


def unexecutable(response, codes):
    """Why the parser would end the episode although the model never asked to, else None."""
    from agents.ui_mate_agent import extract_xml_tool_calls
    if codes not in (["FAIL"], ["DONE"]):
        return None
    calls = extract_xml_tool_calls(response)
    if any(call.get("action") in ENDING_ACTIONS for call in calls):
        return None
    if not calls:
        return "it had no computer_use tool call"
    return "unusable computer_use call (action " + ", ".join(repr(c.get("action")) for c in calls) + ")"


# Harness prompt (closure arms): the pinned UI-Mate prompt's planning, progress-assessment and
# self-verification instructions are taken out (user, 2026-10-26), so the only planning and
# verification comes from the closure layer. Each edit asserts its text is present, so a
# changed vendor prompt fails loudly instead of silently keeping them.
EXECUTOR_PROMPT_EDITS = (
    ("* Before starting a task, consider whether it is achievable with the designated application's native "
     "GUI features. If the app fundamentally lacks the requested capability, declare it infeasible (finish "
     "with status=failure) instead of using CLI tools, Python scripts, or other applications as workarounds.",
     "* If the designated application cannot do what the task asks, finish with status=failure instead of "
     "using CLI tools, Python scripts, or other applications as workarounds."),
    ("\n* After completing a task, verify the visible or functional result. If your actions had no real "
     "effect, reconsider whether the task is feasible.", ""),
    ("containing step by step progress assessment and next action analysis.",
     "containing your reasoning for the next action."),
    ("- From a first-person perspective, systematically assess progress and errors, evaluate potential next "
     "steps, and precisely plan text inputs (cursor position and expected outcomes)\n", ""),
)


def executor_prompt(system):
    for old, new in EXECUTOR_PROMPT_EDITS:
        assert old in system, f"executor prompt edit not found: {old[:60]!r}"
        system = system.replace(old, new)
    return system


# Bare prompt (policy none, user 2026-10-26): the model sees only what the benchmark gives, the
# instruction and the screenshots. It still needs the action interface, so the computer_use schema
# is sent in the API's tools field (rendered by the model's own chat template; tool_choice none
# because the server has no tool parser and replies are parsed as text), with the usage advice
# stripped from its descriptions.
BARE_TOOL_DESCRIPTION = "Use a mouse and keyboard to interact with a computer."
BARE_ACTION_EDITS = (
    (" Use this for stateful holds like holding Shift while clicking.", ""),
    (" Use this when you genuinely need user input, or when the task cannot be completed (in that "
     "case clearly state why it is infeasible).", ""),
)


def bare_tool():
    from agents.ui_mate_agent import build_action_description, build_tools_def
    actions = build_action_description()
    for old, new in BARE_ACTION_EDITS:
        assert old in actions, f"bare tool edit not found: {old[:60]!r}"
        actions = actions.replace(old, new)
    tool = build_tools_def(BARE_TOOL_DESCRIPTION)
    tool["function"]["parameters"]["properties"]["action"]["description"] = actions
    return tool


def make_agent(args):
    from agents.ui_mate_agent import UIMateAgent
    from openai import OpenAI

    class BaselineAgent(UIMateAgent):
        def build_messages(self, instruction, obs=None):
            messages = super().build_messages(instruction, obs)
            if self.bare_prompt:
                # No system message; the first user turn is the screenshot and the instruction verbatim
                messages = messages[1:]
                for block in messages[0]["content"]:
                    if block.get("type") == "text":
                        block["text"] = instruction
                return messages
            system = messages[0]["content"][0]
            system["text"] = executor_prompt(system["text"])
            # A concrete syntax example avoids confusing the action-description
            # wrapper with the function's action parameter. It is identical for
            # every checkpoint and contains no evaluation-task demonstration.
            messages[0]["content"].append({"type": "text", "text": (
                "Complete output syntax example (coordinates are illustrative; "
                "choose the actual target from the current screenshot):\n"
                "<think>I will click the target.</think>\n"
                "<action>Click the target.</action>\n"
                "<tool_call>\n<function=computer_use>\n"
                "<parameter=action>left_click</parameter>\n"
                "<parameter=coordinate>[100, 200]</parameter>\n"
                "</function>\n</tool_call>\n"
                "Include every opening and closing tag. The <action> description "
                "and the <parameter=action> function argument are separate fields."
            )})
            if self.format_notes:
                total = len(self.screenshots)
                first = max(1, total - self.history_n)
                users = [m for m in messages if m["role"] == "user"]
                # User message of step s follows response s - 1 (index s - 2); the first one is the instruction
                for step, msg in zip(range(first + 1, total + 1), users[1:]):
                    note = self.format_notes.get(step - 2)
                    if note:
                        msg["content"].insert(1, {"type": "text", "text": note + "\n"})
            return messages

        def handled_without_computer_call(self, response):
            """True when a response with no computer_use call is still a valid turn (closure ledger)."""
            return False

        def predict(self, instruction, obs):
            for attempt in range(FORMAT_RETRIES + 1):
                # The bare prompt adds no note, so its re-ask samples again with another seed instead
                self.seed = 42 + attempt if self.bare_prompt else 42
                response, codes = super().predict(instruction, obs)
                error = unexecutable(response, codes)
                if not error or attempt == FORMAT_RETRIES or self.handled_without_computer_call(response):
                    return response, codes
                if not self.bare_prompt:
                    self.format_notes[len(self.responses) - 1] = FORMAT_NOTE.format(error=error)
                self.inference_stats[-1]["format_retry"] = error
                self.logger.warning("Re-asking after an unexecutable response (%s)", error)

        # The reference agent converts endpoint errors into FAIL. Preserve them as
        # infrastructure errors instead, so an unavailable model is never scored.
        def call_llm(self, payload, model=None):
            # Under 10+ concurrent requests a long thinking turn decodes for minutes.
            client = OpenAI(base_url=self.base_url, api_key="EMPTY", timeout=1800, max_retries=2)
            start = time.monotonic()
            tools = {"tools": [bare_tool()], "tool_choice": "none"} if self.bare_prompt else {}
            response = client.chat.completions.create(
                model=self.model, messages=payload["messages"],
                max_tokens=self.max_tokens, temperature=self.temperature,
                top_p=self.top_p, seed=self.seed,
                extra_body={"chat_template_kwargs": {"enable_thinking": True}}, **tools,
            )
            message = response.choices[0].message
            content = self._extract_content_text(message.content)
            if not content:
                raise RuntimeError("Endpoint returned no action content")
            content, repairs = normalize_response(content)
            entry = {"seconds": time.monotonic() - start,
                     "finish_reason": response.choices[0].finish_reason,
                     "usage": response.usage.model_dump() if response.usage else None,
                     "format_repairs": repairs}
            self.inference_stats.append(entry)
            return content

        def reset(self, *pos, **kwargs):
            super().reset(*pos, **kwargs)
            self.inference_stats = []
            self.format_notes = {}  # response index -> note shown with the next screenshot

    agent = BaselineAgent(model=args.model, base_url=args.base_url,
                          max_tokens=args.max_tokens, temperature=0.6, top_p=0.95,
                          images_to_keep=5, history_n=100, demo=None,
                          enable_traj_slice=False, request_timeout=300)
    agent.inference_stats = []
    agent.format_notes = {}
    agent.seed = 42
    agent.bare_prompt = getattr(args, "prompt", "harness") == "bare"
    if agent.bare_prompt:
        agent.collapse_text = ""  # a dropped old screenshot leaves an empty <tool_response>, no harness text
    return agent


def one_task(args_dict, domain, task_id):
    args = argparse.Namespace(**args_dict)
    out = Path(args.result_dir) / args.model / domain / task_id
    out.mkdir(parents=True, exist_ok=True)
    if (out / "status.json").exists():
        previous = json.loads((out / "status.json").read_text())
        if previous["status"] == "evaluated":
            return previous
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(out / "worker.log"), logging.StreamHandler()])
    env = None
    started = time.time()
    result = {"model": args.model, "domain": domain, "task_id": task_id,
              "status": "running", "score": None, "started_at": started}
    write_json(out / "status.json", result)

    def timeout_handler(*_):
        raise TimeoutError(f"Task exceeded {args.task_timeout_min} minute wall-time limit")

    signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(60 * args.task_timeout_min)
    try:
        from desktop_env.desktop_env import DesktopEnv
        from desktop_env.providers.aws import manager as aws_manager
        from desktop_env.providers.aws.manager import IMAGE_ID_MAP
        import boto3
        import lib_run_single
        allocate = aws_manager._allocate_vm

        def tagged_allocate(*pos, **kwargs):
            # Desktops still shutting down count against the vCPU quota. Wait for
            # room instead of failing, which would drain the queue in seconds.
            for attempt in range(60):
                try:
                    instance_id = allocate(*pos, **kwargs)
                    break
                except Exception as exc:
                    if "VcpuLimitExceeded" not in str(exc) or attempt == 59:
                        raise
                    logging.warning("vCPU quota full; retrying desktop allocation in 30 s")
                    time.sleep(30)
            try:
                boto3.client("ec2", region_name=os.environ["AWS_REGION"]).create_tags(
                    Resources=[instance_id], Tags=[{"Key": "Experiment", "Value": os.environ.get(
                        "BASELINE_EXPERIMENT", "baseline-multi30-20261022")}])
            except Exception:
                logging.exception("Could not tag desktop; existing TTL still applies")
            return instance_id

        aws_manager._allocate_vm = tagged_allocate
        example = json.loads((ROOT / "OSWorld/evaluation_examples/examples" / domain / (task_id + ".json")).read_text())
        agent = make_agent(args)
        env = DesktopEnv(provider_name="aws", region=os.environ["AWS_REGION"],
                         snapshot_name=IMAGE_ID_MAP[os.environ["AWS_REGION"]][(1920, 1080)],
                         action_space="pyautogui", screen_size=(1920, 1080),
                         # The proxy pool file holds placeholder credentials, so a
                         # proxied task had no internet (ERR_PROXY_AUTH_UNSUPPORTED). The
                         # Haiku pilot (run_multienv_claude.py) also runs without it.
                         headless=True, require_a11y_tree=False, enable_proxy=False,
                         client_password="osworld-public-evaluation")
        scores = []
        lib_run_single.run_single_example(agent, env, example, args.max_steps,
                                         example["instruction"], args, str(out), scores)
        result.update(status="evaluated", score=scores[-1], inference=agent.inference_stats)
    except Exception:
        result.update(status="infrastructure_error", error=traceback.format_exc())
        logging.exception("Task could not be evaluated")
    finally:
        signal.alarm(0)
        if env is not None:
            try:
                env.close()
            except Exception:
                logging.exception("Environment cleanup failed")
        result["seconds"] = time.time() - started
        write_json(out / "status.json", result)
    return result


def smoke(args):
    from PIL import Image, ImageDraw
    from io import BytesIO
    from agents.ui_mate_agent import extract_xml_tool_calls
    img = Image.new("RGB", (1920, 1080), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((800, 400, 1120, 600), fill="blue")
    draw.text((880, 480), "CLICK ME", fill="white", font_size=32)
    buf = BytesIO()
    img.save(buf, format="PNG")
    if args.prompt == "bare":
        # The server must render the tools field into the prompt; otherwise the bare model sees no action interface
        from openai import OpenAI
        client = OpenAI(base_url=args.base_url, api_key="EMPTY", timeout=300)

        def prompt_tokens(**tools):
            return client.chat.completions.create(model=args.model, messages=[{"role": "user", "content": "hi"}],
                                                  max_tokens=1, **tools).usage.prompt_tokens
        added = prompt_tokens(tools=[bare_tool()], tool_choice="none") - prompt_tokens()
        assert added > 200, f"tools field added only {added} prompt tokens"
    agent = make_agent(args)
    response, actions = agent.predict("Click the blue CLICK ME button. Do not finish yet.", {"screenshot": buf.getvalue()})
    calls = extract_xml_tool_calls(response)
    assert calls and calls[0].get("action") in ("left_click", "click"), response
    x, y = map(float, calls[0]["coordinate"])
    assert 800 <= x * 1920 / 999 <= 1120 and 400 <= y * 1080 / 999 <= 600, calls
    assert actions and "pyautogui.click(" in actions[0], actions
    write_json(Path(args.result_dir) / args.model / "smoke.json",
               {"passed": True, "response": response, "actions": actions})
    print("Screenshot and coordinate smoke test passed", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--result-dir", required=True)
    p.add_argument("--num-envs", type=int, default=3)
    p.add_argument("--max-steps", type=int, default=50)
    p.add_argument("--max-tokens", type=int, default=16384)
    p.add_argument("--task-timeout-min", type=int, default=90)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--prompt", choices=["bare", "harness"], default="bare",
                   help="bare: benchmark instruction + screenshots only (policy none); harness: UI-Mate system prompt")
    p.add_argument("--task-ids", nargs="+", help="Run only these tasks from the pilot_multi30 set")
    args = p.parse_args()
    args.sleep_after_execution = 1.0
    args.action_space = "pyautogui"
    args.observation_type = "screenshot"
    args.provider_name = "aws"
    if args.smoke:
        smoke(args)
        return
    meta_path = ROOT / "OSWorld/evaluation_examples/pilot_multi30.json"
    meta = json.loads(meta_path.read_text())
    tasks = [(d, t) for d, ids in meta.items() for t in ids]
    assert len(tasks) == 30 and len(set(tasks)) == 30
    if args.task_ids:
        domains = {t: d for d, t in tasks}
        assert set(args.task_ids) <= set(domains), args.task_ids
        # Keep the given order: the caller submits the longest tasks first.
        tasks = [(domains[t], t) for t in args.task_ids]
    tasks = drop_proxy_tasks(tasks)
    write_json(Path(args.result_dir) / args.model / "config.json",
               {**vars(args), "policy": "none", "proxy_tasks": "skipped", "task_sha256": hashlib.sha256(meta_path.read_bytes()).hexdigest(),
                "agent": "UI-Mate harness (parser, action protocol, screenshot history), identical for all checkpoints",
                "prompt": {"bare": "bare: no system message or harness text; benchmark instruction + screenshots; "
                                   "computer_use schema via the API tools field (tool_choice none)",
                           "harness": "UI-Mate system prompt without planning/verification instructions"}[args.prompt],
                "thinking": True, "format_repairs": True, "format_retries": FORMAT_RETRIES, "action_aliases": ACTION_ALIASES, "enable_proxy": False, "temperature": 0.6, "top_p": 0.95, "seed": 42,
                "demonstrations": False, "images_to_keep": 5})
    results = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.num_envs,
            mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        futures = [pool.submit(one_task, vars(args), d, t) for d, t in tasks]
        for f in concurrent.futures.as_completed(futures):
            result = f.result()
            results.append(result)
            write_json(Path(args.result_dir) / args.model / "progress.json", results)
            print(f"{args.model}: {len(results)}/{len(tasks)} {result['task_id']} {result['status']} score={result['score']}", flush=True)
    errors = sum(r["status"] != "evaluated" for r in results)
    print(f"Completed {args.model}: {len(results) - errors}/{len(tasks)} evaluated, {errors} infrastructure errors", flush=True)
    if errors:
        sys.exit(2)


if __name__ == "__main__":
    main()
