"""Label memory-related events in saved OSWorld trajectories with Sonnet 5.5 (Bedrock).

One call per episode. The taxonomy deliberately gives "retrieval failure" and "redundant re-verification" equal
standing with non-memory causes so the labeler is not steered toward either memory account.
Run with OSWorld/.venv/bin/python (anthropic SDK); creds from OSWorld/.env.
"""
import json, os, sys, glob, collections, concurrent.futures as cf, time

HERE = os.path.dirname(os.path.abspath(__file__))
CUA = os.path.abspath(os.path.join(HERE, '..', '..'))
for line in open(os.path.join(CUA, 'OSWorld', '.env')):
    if '=' in line and not line.startswith('#'):
        k, v = line.strip().split('=', 1)
        os.environ.setdefault(k, v.strip().strip('"'))
from anthropic import AnthropicBedrock

MODEL = 'global.anthropic.claude-sonnet-5-5'
RUNS = {'baseline-multi30-20261025-fixed', 'pointer-multi30-20261027', 'closurefirst-multi30-20261102',
        'pointer-v2-10task-20261109', 'closurefirst-v2-10task-20261110'}

SYSTEM = """You audit trajectories of computer-use agents (OSWorld desktop tasks). You see the task instruction, the final score
(1.0 = success), and every step: the agent's own written reasoning/notes and the executed action. You do NOT see screenshots.

Context facts about the harness: the agent's prompt keeps ALL of its own past text, but only the most recent 5
screenshots; older screenshots are removed from its context.

Report memory-related EVENTS anywhere in the trajectory (successful or not), using exactly these types:
- retrieval_miss: a task-relevant fact or state the agent had already written in its own earlier text is later NOT used
  when needed: it is misrecalled (a different value), ignored, or the agent acts as if it never learned it, and the agent
  does NOT express doubt about it. (Example: noted 'header is in row 3' at step 5, then at step 30 writes to row 1.)
- redundant_reverify: the agent goes back to re-observe or re-collect information it had ALREADY written down in its own
  earlier text, because it doubts or does not trust that record (not because the environment changed or the earlier
  attempt failed). Note whether the re-collected values matched the earlier record.
- trusted_false_claim: the agent relies on its own earlier claim about the state of the task/environment (e.g. 'saved',
  'done', 'value entered') that was in fact false or unverified, and this matters.
- lost_progress_state: the agent loses track of which sub-steps are done (repeats completed work, or skips pending work)
  WITHOUT expressing doubt.
Only report events supported by the text. Do not report retries after an action visibly failed, or re-checks after the
environment changed; those are not memory events.

For failed episodes (score < 1) also give the single DECISIVE cause, one of:
retrieval_miss | redundant_reverify | trusted_false_claim | lost_progress_state | perception (misread the screen) |
execution_obstacle (UI/app/env did not cooperate, agent fought it) | plan_or_knowledge (wrong approach/understanding of the task) |
premature_or_wrong_done (declared done/fail without a memory cause above) | other.
And the step where the episode first went irrecoverably wrong.
Use the tool to answer."""

TOOL = {"name": "report", "description": "Report events and decisive cause.",
        "input_schema": {"type": "object", "properties": {
            "events": {"type": "array", "items": {"type": "object", "properties": {
                "type": {"type": "string", "enum": ["retrieval_miss", "redundant_reverify", "trusted_false_claim",
                                                    "lost_progress_state"]},
                "step": {"type": "integer", "description": "step where the event happens"},
                "source_step": {"type": "integer", "description": "step where the fact/claim was first written (0 if n/a)"},
                "steps_spent": {"type": "integer", "description": "steps consumed by the event (re-collection length etc.)"},
                "values_matched": {"type": "string", "enum": ["yes", "no", "partly", "n/a"]},
                "evidence": {"type": "string", "description": "short quote(s) from the agent text"}},
                "required": ["type", "step", "source_step", "steps_spent", "values_matched", "evidence"]}},
            "decisive_cause": {"type": "string", "enum": ["retrieval_miss", "redundant_reverify", "trusted_false_claim",
                                                          "lost_progress_state", "perception", "execution_obstacle",
                                                          "plan_or_knowledge", "premature_or_wrong_done", "other",
                                                          "n/a (success)"]},
            "decisive_step": {"type": "integer"},
            "explanation": {"type": "string", "description": "2-3 sentences"}},
            "required": ["events", "decisive_cause", "decisive_step", "explanation"]}}


def instruction(task):
    for base in ('OSWorld', 'OSWorld-V2'):
        for p in glob.glob(os.path.join(CUA, base, 'evaluation_examples', 'examples', '*', task + '.json')):
            return json.load(open(p)).get('instruction', '')
    return '(instruction not found)'


def render(ep, steps):
    out = [f"TASK: {instruction(ep['task'])}", f"FINAL SCORE: {ep['score']}", f"STEPS: {len(steps)}", ""]
    for r in steps:
        resp = r['response']
        if len(resp) > 6000:
            resp = resp[:3000] + '\n[...]\n' + resp[-3000:]
        out.append(f"=== STEP {r['step']} ===\n{resp}\nACTION: {r['action'][:300]}")
    return '\n'.join(out)


def label(client, ep, steps):
    msg = render(ep, steps)
    for a in range(4):
        try:
            r = client.messages.create(model=MODEL, max_tokens=8000, system=SYSTEM, tools=[TOOL],
                                       messages=[{"role": "user", "content": msg + "\n\nAnswer by calling the report tool."}])
            out = next(b.input for b in r.content if b.type == 'tool_use')
            out['usage'] = r.usage.model_dump()
            return out
        except Exception as e:
            print('retry', ep['task'], e, file=sys.stderr); time.sleep(5 * (a + 1))
    return None


def main():
    E = json.load(open(os.path.join(HERE, 'data', 'episodes.json')))
    by = collections.defaultdict(list)
    for l in open(os.path.join(HERE, 'data', 'steps.jsonl')):
        r = json.loads(l); by[(r['run'], r['model'], r['task'])].append(r)
    outp = os.path.join(HERE, 'data', 'labels.jsonl')
    done = set()
    if os.path.exists(outp):
        for l in open(outp):
            d = json.loads(l); done.add((d['run'], d['model'], d['task']))
    todo = [e for e in E if e['run'] in RUNS and (e['run'], e['model'], e['task']) not in done and e['n_steps'] > 0]
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else len(todo)
    todo = todo[:limit]
    print(len(todo), 'to label')
    client = AnthropicBedrock(aws_access_key=os.environ['AWS_ACCESS_KEY_ID'], aws_secret_key=os.environ['AWS_SECRET_ACCESS_KEY'],
                              aws_region=os.environ.get('AWS_REGION', 'us-east-1'), max_retries=4)
    with cf.ThreadPoolExecutor(8) as ex, open(outp, 'a') as f:
        futs = {ex.submit(label, client, e, sorted(by[(e['run'], e['model'], e['task'])], key=lambda r: r['step'])): e
                for e in todo}
        for fu in cf.as_completed(futs):
            e, res = futs[fu], fu.result()
            if res is None: continue
            f.write(json.dumps({**e, **res}) + '\n'); f.flush()
            print(e['run'][:20], e['model'], e['task'][:8], e['score'], res['decisive_cause'], len(res['events']))


if __name__ == '__main__':
    main()
