"""Collect every saved OSWorld trajectory into one per-step table (no model calls)."""
import json, os, glob, re, hashlib, csv, sys
ROOT = os.path.join(os.path.dirname(__file__), '..', 'testing_results')
rows, eps = [], []
for traj in glob.glob(os.path.join(ROOT, '**', 'traj.jsonl'), recursive=True):
    d = os.path.dirname(traj)
    if '/smoke' in d or '/host-' in d and os.path.islink(d): pass
    rel = os.path.relpath(d, ROOT).split('/')
    run = rel[0]
    st = os.path.join(d, 'status.json')
    if not os.path.exists(st): continue
    s = json.load(open(st))
    if s.get('status') != 'evaluated' or s.get('score') is None: continue
    arm = 'baseline' if run.startswith('baseline') else run.split('-')[0]
    steps = []
    for line in open(traj):
        try: steps.append(json.loads(line))
        except Exception: pass
    inf = s.get('inference', [])
    key = (run, arm, s['model'], s['task_id'])
    eps.append(dict(run=run, arm=arm, model=s['model'], task=s['task_id'], score=float(s['score']),
                    n_steps=len(steps), n_calls=len(inf)))
    for i, stp in enumerate(steps):
        pt = inf[i]['usage']['prompt_tokens'] if i < len(inf) and inf[i].get('usage') else None
        rows.append(dict(run=run, arm=arm, model=s['model'], task=s['task_id'], score=float(s['score']),
                         step=stp.get('step_num', i+1), prompt_tokens=pt,
                         action=(stp.get('action') or '')[:400], response=(stp.get('response') or '')))
# dedupe symlinked copies
seen=set(); E=[]
for e in eps:
    k=(e['run'],e['model'],e['task'])
    if k in seen: continue
    seen.add(k); E.append(e)
seen=set(); R=[]
for r in rows:
    k=(r['run'],r['model'],r['task'],r['step'])
    if k in seen: continue
    seen.add(k); R.append(r)
out=os.path.join(os.path.dirname(__file__),'data'); os.makedirs(out,exist_ok=True)
json.dump(E, open(f'{out}/episodes.json','w'))
with open(f'{out}/steps.jsonl','w') as f:
    for r in R: f.write(json.dumps(r)+'\n')
print(len(E),'episodes',len(R),'steps')
