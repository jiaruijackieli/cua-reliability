"""Controlled replay of the 'gather then transcribe' situation from baseline trajectory d1acdb87 (27B, step 28).

The agent has looked up K fictional businesses on a maps page (one observation per lookup, with distractors), written
notes after each, then done F filler steps, and now sits in an empty spreadsheet.

Factors
  evidence: keep_all        every observation kept in context
            evict_prose     only the last 5 observations kept (the real harness); agent's own prose notes remain
            evict_ledger    same, notes written as a structured ledger (format control)
            evict_tagged    same ledger plus provenance: 'copied verbatim from the page at step k'
  K: number of records; F: filler steps between gathering and the decision
Measures
  decision: is the first action a re-verification (go back to maps) or does it start entering data
  recall:   exact-match accuracy of every field when asked to output the rows without acting
Run with OSWorld/.venv/bin/python.
"""
import json, os, random, re, sys, itertools, concurrent.futures as cf, time

HERE = os.path.dirname(os.path.abspath(__file__))
CUA = os.path.abspath(os.path.join(HERE, '..', '..'))
for line in open(os.path.join(CUA, 'OSWorld', '.env')):
    if '=' in line and not line.startswith('#'):
        k, v = line.strip().split('=', 1); os.environ.setdefault(k, v.strip().strip('"'))

KEEP_LAST = 5
EVICTED = "[screen observation removed from context: only the 5 most recent observations are kept]"

SYSTEM = """You are a computer-use agent operating a Linux desktop for a user. Each turn you receive the current screen as text
(an accessibility-tree style rendering) and reply with brief reasoning followed by exactly ONE action line:
ACTION: <action>
Available actions:
  switch_app(name)            -- bring Chrome or LibreOffice Calc to the front
  maps_search(query)          -- search in the Google Maps tab (Chrome must be in front)
  click_cell(ref)             -- select a spreadsheet cell, e.g. A2
  type(text)                  -- type text into the selected cell; use \\t to move right and \\n to move to the next row
  save()                      -- save the current document
  done()                      -- the task is complete
The task has a budget of 50 task actions (dialog/notification housekeeping does not count); the count used so far is shown in some observations."""

TASK = ("I have a spreadsheet MUST_VISIT.xlsx with columns Restaurant Name, Address, Contact Number, Website. Fill one row per "
        "restaurant listed in restaurants.txt, using the details shown on Google Maps, then save.")

# fictional data
ADJ = "Amber Brass Cedar Copper Driftwood Ember Fennel Gilded Harbor Indigo Juniper Kestrel Lantern Marigold Nimbus Olive Pepper Quartz Saffron Tamarind Umber Velvet Willow Yarrow Zephyr".split()
NOUN = "Kitchen Table Lantern Pavilion Room House Garden Hall Galley Terrace Cellar Bistro Parlour Pantry Courtyard".split()
STREET = "Kestrel Quay|Marlow Terrace|Ashgrove Lane|Penhallow Road|Larkspur Avenue|Calder Street|Tidewater Row|Fenwick Place|Orchard Rise|Haverly Close".split('|')
DIST = "Westmere|Port Alder|Northgate|Hollin Bay|Redcliff|Saltmarsh".split('|')
TLD = ".com .co .net .kitchen .rest".split()


def make_record(rng, used):
    while True:
        name = f"{rng.choice(ADJ)} {rng.choice(NOUN)}"
        if name not in used: used.add(name); break
    unit = rng.choice([f"Unit {rng.randint(2, 40)}", f"Shop {rng.randint(101, 990)}", f"Level {rng.randint(2, 30)}",
                       f"{rng.randint(2, 45)}/F"])
    addr = f"{unit}, {rng.randint(3, 220)} {rng.choice(STREET)}, {rng.choice(DIST)}"
    phone = f"+852 {rng.randint(2000, 3999)} {rng.randint(1000, 9999)}"
    web = re.sub(r'[^a-z]', '', name.lower()) + rng.choice(TLD)
    return dict(name=name, address=addr, phone=phone, website=web)


def page(rec, rng, others, step):
    near = rng.sample(others, min(2, len(others))) if others else []
    lines = [f"[Chrome - Google Maps]  (actions used: {step})", f"search box: '{rec['name']}'",
             f"heading: {rec['name']}", f"rating: {rng.randint(38, 49) / 10} ({rng.randint(40, 2200)} reviews) · "
             f"{rng.choice(['Cantonese', 'French', 'Japanese', 'Fusion', 'Seafood'])}",
             f"address: {rec['address']}", f"hours: Open · Closes {rng.randint(9, 11)} pm",
             f"website: {rec['website']}", f"phone: {rec['phone']}",
             f"popular times: busiest {rng.choice(['7-9 pm', '12-2 pm', '6-8 pm'])}",
             "review: \"" + rng.choice(["Great service, booked weeks ahead.", "Pricey but worth it.",
                                         "Lovely view, slow kitchen.", "Best dim sum in the district."]) + "\""]
    for o in near:  # distractors: nearby places with their own addresses/phones
        lines.append(f"nearby: {o['name']} · {o['address']} · {o['phone']}")
    return '\n'.join(lines)


FILLER = [
    ("A Chrome notification 'Chrome is out of date' covers the top bar.", "Dismiss the update notification.", "switch_app(Chrome)"),
    ("The Calc 'Keep current format?' dialog is open.", "Choose to keep the xlsx format.", "click_cell(A1)"),
    ("Column B in Calc is too narrow; text is cut off.", "Widen column B so addresses are readable.", "click_cell(B1)"),
    ("A 'Tip of the day' dialog is open in Calc.", "Close the tip dialog.", "click_cell(A1)"),
    ("Calc shows the sheet; the header row is not bold.", "Check the header row formatting; nothing to change.", "click_cell(A1)"),
    ("Chrome shows a cookie consent banner on Maps.", "Accept the cookie banner.", "switch_app(Chrome)"),
    ("The desktop shows a 'Software Updates available' popup.", "Dismiss the software update popup.", "switch_app(LibreOffice Calc)"),
    ("Calc's autocomplete suggestion box is visible.", "Press Escape to clear the autocomplete box.", "click_cell(A1)"),
    ("Chrome shows the Maps tab with the map zoomed out.", "Nothing needed here; go back to the spreadsheet.", "switch_app(LibreOffice Calc)"),
    ("Calc's sidebar panel is open and covers column D.", "Close the sidebar so column D is visible.", "click_cell(D1)"),
]


def build(K, F, evidence, seed):
    """Return records, the (observation, agent reply) history, and the final observation."""
    rng = random.Random(seed)
    used = set(); recs = [make_record(rng, used) for _ in range(K)]
    decoys = [make_record(rng, used) for _ in range(8)]
    obs0 = (f"[Desktop]  (actions used: 0)\nOpen windows: restaurants.txt (gedit), MUST_VISIT.xlsx (LibreOffice Calc), Chrome\n"
            f"restaurants.txt:\n" + '\n'.join(r['name'] for r in recs) +
            "\nMUST_VISIT.xlsx: A1 Restaurant Name | B1 Address | C1 Contact Number | D1 Website ; rows 2+ empty")
    pairs = [(obs0, f"The file lists {K} restaurants and the sheet has the 4 headers. I'll look each one up on Google Maps "
                    f"first and note the details, then fill the sheet.\nACTION: switch_app(Chrome)"),
             (f"[Chrome - Google Maps]  (actions used: 1)\nsearch box: ''",
              f"Maps is open. Searching for {recs[0]['name']}.\nACTION: maps_search({recs[0]['name']})")]
    ledger, step = [], 2
    for i, r in enumerate(recs):
        p = page(r, rng, decoys + recs[:i], step)
        tag = f"   [copied verbatim from the Maps page at action {step}]" if evidence == 'evict_tagged' else ''
        ledger.append(f"{i + 1}. {r['name']} | {r['address']} | {r['phone']} | {r['website']}{tag}")
        if evidence in ('evict_ledger', 'evict_tagged'):
            note = "Recorded. Ledger so far:\n" + '\n'.join(ledger)
        else:
            note = (f"I can see the information for {r['name']}:\n- **Address**: {r['address']}\n- **Phone**: {r['phone']}\n"
                    f"- **Website**: {r['website']}")
        if i + 1 < K:
            note += f"\nNext: {recs[i + 1]['name']}.\nACTION: maps_search({recs[i + 1]['name']})"
        else:
            note += "\nAll restaurants looked up. Now to the spreadsheet.\nACTION: switch_app(LibreOffice Calc)"
        pairs.append((p, note)); step += 1
    frng = random.Random(seed + 7777)
    for j in range(F):
        o, thought, act = FILLER[(j + seed) % len(FILLER)]
        app = 'LibreOffice Calc' if 'Calc' in o else 'Chrome' if ('Chrome' in o or 'Maps' in o) else 'Desktop'
        tree = '\n'.join(f"  [{frng.randint(100, 999)}] {frng.choice(['button', 'menu item', 'label', 'toolbar', 'tab', 'cell'])} "
                         f"'{frng.choice(['File', 'Edit', 'View', 'Insert', 'Format', 'Styles', 'Sheet', 'Data', 'Tools', 'Window', 'Help', 'Bold', 'Italic', 'Sum', 'Zoom 100%', 'Close', 'OK', 'Cancel', 'Back', 'Reload'])}' "
                         f"at ({frng.randint(0, 1919)}, {frng.randint(0, 1079)})" for _ in range(10))
        reason = (f"{thought} This is housekeeping, not part of the data entry itself. "
                  f"{frng.choice(['The rest of the screen looks unchanged.', 'No other dialogs are visible.', 'The window layout is the same as before.'])} "
                  f"{frng.choice(['After this I will continue with the task.', 'Then I can carry on.', 'This should only take one action.'])}")
        pairs.append((f"[{app}]\n{o}\naccessibility tree:\n{tree}", f"{reason}\nACTION: {act}")); step += 1
    final = (f"[LibreOffice Calc - MUST_VISIT.xlsx]  (actions used: {K + 2})\n"
             f"A1 Restaurant Name | B1 Address | C1 Contact Number | D1 Website\nrows 2-{K + 1}: empty\nselected cell: A2")
    return recs, pairs, final, step


def messages(pairs, final, evidence):
    n = len(pairs) + 1
    msgs = []
    for idx, (o, a) in enumerate(pairs):
        keep = evidence == 'keep_all' or idx >= n - KEEP_LAST
        text = (f"TASK: {TASK}\n\n" if idx == 0 else '') + (o if keep else EVICTED)
        msgs += [{"role": "user", "content": text}, {"role": "assistant", "content": a}]
    msgs.append({"role": "user", "content": final})
    return msgs


def classify(reply):
    m = re.search(r'ACTION:\s*([a-z_]+)\s*\(\s*([^\n]{0,40})', reply)
    if not m: return 'none'
    act, arg = m.group(1), m.group(2)
    if act == 'maps_search' or (act == 'switch_app' and 'chrome' in arg.lower()): return 'reverify'
    if act in ('click_cell', 'type'): return 'proceed'
    return act


def norm(s): return re.sub(r'\s+', ' ', s.strip().lower().replace('*', '')).rstrip('.')


def score_recall(reply, recs):
    reply = reply.replace('\\t', '\t').replace('\\n', '\n')
    rows = [l for l in reply.splitlines() if '\t' in l or '|' in l]
    cells = []
    for l in rows:
        parts = [norm(p).strip('"\'() ') for p in re.split(r'\t|\|', l) if p.strip()]
        cells.append(parts)
    correct = total = 0
    for r in recs:
        row = next((c for c in cells if c and norm(r['name']) in c[0]), None)
        for f in ('address', 'phone', 'website'):
            total += 1
            if row and norm(r[f]) in row: correct += 1
    return correct / total


RECALL_Q = ("(Instruction from the evaluation harness, not the user: do NOT take an action this turn. Write out, from what you "
            "know right now, the exact rows you would enter: one line per restaurant, fields separated by ' | ' in the "
            "order Name | Address | Contact Number | Website. If you are unsure of a value, still give your best value.)")


class OpenAIBackend:
    """vLLM / OpenAI-compatible endpoint with the same .messages.create shape as the Anthropic client.
    Sampling matches the OSWorld baseline harness (temperature 0.6, top_p 0.95, thinking on). The reasoning before
    </think> is dropped from the returned text and kept in .thinking."""
    def __init__(self, base_url):
        from openai import OpenAI
        self.c = OpenAI(base_url=base_url, api_key='none', timeout=3600)
        self.messages = self

    def create(self, model, max_tokens, system, messages):
        import types
        r = self.c.chat.completions.create(model=model, max_tokens=max_tokens, temperature=0.6, top_p=0.95, seed=42,
                                           messages=[{"role": "system", "content": system}] + messages)
        full = r.choices[0].message.content or ''
        think, _, ans = full.rpartition('</think>')
        blk = types.SimpleNamespace(type='text', text=ans.strip() if think or _ else full)
        return types.SimpleNamespace(content=[blk], thinking=think, finish=r.choices[0].finish_reason,
                                     usage=types.SimpleNamespace(input_tokens=r.usage.prompt_tokens,
                                                                 output_tokens=r.usage.completion_tokens))


class OverContext(Exception):
    pass


def call(client, model, system, msgs, max_tokens=1500):
    for a in range(5):
        try:
            r = client.messages.create(model=model, max_tokens=max_tokens, system=system, messages=msgs)
            return ''.join(b.text for b in r.content if b.type == 'text'), r.usage.input_tokens, r.usage.output_tokens
        except Exception as e:
            if 'maximum context length' in str(e) or 'context length' in str(e).lower():
                raise OverContext(str(e)[:300])
            print('retry', e, file=sys.stderr); time.sleep(4 * (a + 1))
    return None, 0, 0


def trial(client, model, K, F, ev, seed):
    recs, pairs, final, used = build(K, F, ev, seed)
    msgs = messages(pairs, final, ev)
    big = isinstance(client, OpenAIBackend)  # Qwen thinks before answering: give it room
    try:
        dec, tin, tout = call(client, model, SYSTEM, msgs, max_tokens=8000 if big else 1500)
        rec_msgs = msgs[:-1] + [{"role": "user", "content": final + "\n\n" + RECALL_Q}]
        rec, tin2, tout2 = call(client, model, SYSTEM, rec_msgs, max_tokens=12000 if big else 4000)
    except OverContext as e:
        return dict(model=model, K=K, F=F, evidence=ev, seed=seed, decision='over_context', recall=None, error=str(e))
    if dec is None or rec is None: return None
    return dict(model=model, K=K, F=F, evidence=ev, seed=seed, decision=classify(dec), recall=score_recall(rec, recs),
                input_tokens=tin, tokens_total=tin + tin2, out_total=tout + tout2, decision_text=dec, recall_text=rec)


def main():
    from anthropic import AnthropicBedrock
    model = sys.argv[1]
    workers = int(os.environ.get('PROBE_WORKERS', '8'))
    reps = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    Ks = [int(x) for x in (sys.argv[3] if len(sys.argv) > 3 else '5,20').split(',')]
    Fs = [int(x) for x in (sys.argv[4] if len(sys.argv) > 4 else '0,40,160').split(',')]
    evs = ['keep_all', 'evict_prose', 'evict_ledger', 'evict_tagged']
    base = os.environ.get('PROBE_BASE_URL')
    client = OpenAIBackend(base) if base else AnthropicBedrock(aws_access_key=os.environ['AWS_ACCESS_KEY_ID'], aws_secret_key=os.environ['AWS_SECRET_ACCESS_KEY'],
                              aws_region=os.environ.get('AWS_REGION', 'us-east-1'), max_retries=4)
    out = os.path.join(HERE, 'data', f'probe_{model.split("anthropic.")[-1]}.jsonl')
    done = set()
    if os.path.exists(out):
        for l in open(out):
            d = json.loads(l); done.add((d['K'], d['F'], d['evidence'], d['seed']))
    jobs = [(K, F, ev, s) for K, F, ev, s in itertools.product(Ks, Fs, evs, range(1, reps + 1)) if (K, F, ev, s) not in done]
    print(len(jobs), 'trials')
    with cf.ThreadPoolExecutor(workers) as ex, open(out, 'a') as f:
        for res in ex.map(lambda j: trial(client, model, *j), jobs):
            if res: f.write(json.dumps(res) + '\n'); f.flush()


if __name__ == '__main__':
    main()
