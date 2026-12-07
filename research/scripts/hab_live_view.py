#!/usr/bin/env python3
"""Live view of a HealthAdminBench run: what each task's browser looked like at its latest agent step.

Runs ON the GPU host next to a run, read-only. Both HAB arms already write every screenshot the agent receives into
the run directory while the task runs (hab_pointer: step_NNN.png, hab_casefile: step_NNN_<phase>.png). This serves a
page that shows the newest one per task and refreshes. A task directory is any directory with step_*.png in it, so
pointer, closurefirst and casefile runs all work, and several arms in one run show side by side.
State per task: running (no status.json yet), finished (status.json; outcome and steps), scored (result.txt; score).

Binds 127.0.0.1 only; reach it over an SSH tunnel (infra/hab_live_view.sh does push + start + tunnel).
Usage: python3 hab_live_view.py [--root ~/hab-results] [--exp EXP] [--port 8765]
  --exp omitted: the run directory under --root modified most recently. Stdlib only, no venv needed.
"""
import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>HAB live</title><style>
body{margin:0;font:13px -apple-system,system-ui,sans-serif;background:#111;color:#ddd}
header{padding:8px 12px;background:#1b1b1b;display:flex;gap:16px;align-items:baseline;position:sticky;top:0;z-index:2}
header b{font-size:15px;color:#fff} .muted{color:#888}
#grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(var(--w,460px),1fr));gap:10px;padding:10px}
.tile{background:#1b1b1b;border:2px solid #333;border-radius:6px;overflow:hidden;cursor:pointer}
.tile.running{border-color:#2e7d32} .tile.finished{border-color:#8d6e00} .tile.scored{border-color:#444}
.tile img{width:100%;display:block;background:#000;aspect-ratio:16/9;object-fit:contain}
.cap{padding:5px 8px;display:flex;justify-content:space-between;gap:8px;white-space:nowrap;overflow:hidden}
.badge{padding:0 6px;border-radius:3px;background:#333} .running .badge{background:#2e7d32;color:#fff}
.finished .badge{background:#8d6e00;color:#fff}
#modal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.92);z-index:5;flex-direction:column}
#modal img{flex:1;min-height:0;object-fit:contain;width:100%}
#bar{padding:8px 12px;display:flex;gap:12px;align-items:center} #bar input{flex:1}
button,select{background:#333;color:#ddd;border:1px solid #555;border-radius:4px;padding:2px 8px}
</style></head><body>
<header><b>HAB live</b><span id="exp"></span><span id="sum" class="muted"></span>
<label class="muted">show <select id="flt"><option value="all">all</option><option value="running">running</option>
</select></label><label class="muted">size <input id="size" type="range" min="280" max="1000" value="460"></label>
<span id="err" style="color:#e57373"></span></header>
<div id="grid"></div>
<div id="modal"><div id="bar"><b id="mt"></b><button id="prev">&larr;</button><input id="scrub" type="range" min="0" value="0">
<button id="next">&rarr;</button><span id="ms" class="muted"></span><label class="muted"><input id="follow" type="checkbox" checked> follow</label>
<button id="close">close (esc)</button></div><img id="mimg"></div>
<script>
const $=id=>document.getElementById(id); let state={tasks:[]}, open=null, steps=[];
const ago=s=>s<60?Math.round(s)+'s':s<3600?Math.round(s/60)+'m':(s/3600).toFixed(1)+'h';
const img=p=>'img?p='+encodeURIComponent(p);
// swap only after the new image has loaded, so a PNG still being written never shows as broken
function swap(el,src){ if(el.dataset.src===src) return; const i=new Image(); i.onload=()=>{el.src=src;el.dataset.src=src}; i.src=src; }
function tile(t){
  let d=document.getElementById('t:'+t.id);
  if(!d){ d=document.createElement('div'); d.id='t:'+t.id; d.innerHTML='<img><div class="cap"><span class="n"></span><span class="s"></span></div>';
    d.onclick=()=>openTask(t.id); $('grid').appendChild(d); }
  d.className='tile '+t.state; d.style.display=($('flt').value==='running'&&t.state!=='running')?'none':'';
  d.querySelector('.n').textContent=t.id;
  const st=t.state==='scored'?'score '+t.score:t.state==='finished'?(t.outcome||'finished'):'running';
  d.querySelector('.s').innerHTML=`<span class="badge">${st}</span> ${t.n} shots · ${t.last_name.replace('.png','')} · ${ago(t.age)} ago`;
  if(t.last) swap(d.querySelector('img'),img(t.last)+'&m='+t.mtime);
}
async function poll(){
  try{ const r=await fetch('api/state'); state=await r.json(); $('err').textContent='';
    $('exp').textContent=state.exp; const c={running:0,finished:0,scored:0}; state.tasks.forEach(t=>c[t.state]++);
    $('sum').textContent=`${c.running} running · ${c.finished} finished · ${c.scored} scored`;
    state.tasks.forEach(tile); if(open) await refreshOpen();
  }catch(e){ $('err').textContent='lost connection (tunnel down?)'; }
}
async function openTask(id){ open=id; $('modal').style.display='flex'; $('mt').textContent=id; $('follow').checked=true; await refreshOpen(); }
async function refreshOpen(){
  const r=await fetch('api/steps?id='+encodeURIComponent(open)); steps=(await r.json()).steps;
  const s=$('scrub'), atEnd=$('follow').checked; s.max=Math.max(0,steps.length-1); if(atEnd) s.value=s.max; show();
}
function show(){ const i=+$('scrub').value, p=steps[i]; if(!p) return; swap($('mimg'),img(p.path)+'&m='+p.mtime);
  $('ms').textContent=`${i+1}/${steps.length} · ${p.name}`; }
$('scrub').oninput=()=>{ $('follow').checked=(+$('scrub').value===+$('scrub').max); show(); };
$('prev').onclick=()=>{ $('scrub').value=+$('scrub').value-1; $('scrub').oninput(); };
$('next').onclick=()=>{ $('scrub').value=+$('scrub').value+1; $('scrub').oninput(); };
const close=()=>{ open=null; $('modal').style.display='none'; }; $('close').onclick=close;
document.onkeydown=e=>{ if(!open) return; if(e.key==='Escape') close(); if(e.key==='ArrowLeft') $('prev').onclick(); if(e.key==='ArrowRight') $('next').onclick(); };
$('flt').onchange=()=>state.tasks.forEach(tile);
$('size').oninput=()=>document.documentElement.style.setProperty('--w',$('size').value+'px');
poll(); setInterval(poll,1500);
</script></body></html>"""


def pick_run(root: Path, exp: str | None) -> Path:
    if exp:
        return root / exp
    runs = [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
    if not runs:
        raise SystemExit(f"no run directories under {root}")
    return max(runs, key=lambda p: p.stat().st_mtime)


def shots(d: Path) -> list[os.DirEntry]:
    """Step screenshots in the order they were taken: step number, then mtime (casefile writes two files for the
    step where one phase hands over to the next, e.g. step_009_harvest then step_009_execute)."""
    def step(name: str) -> int:
        n = name[5:].split("_", 1)[0].split(".", 1)[0]
        return int(n) if n.isdigit() else -1
    with os.scandir(d) as it:
        files = [e for e in it if e.name.startswith("step_") and e.name.endswith(".png") and e.is_file()]
    return sorted(files, key=lambda e: (step(e.name), e.stat().st_mtime, e.name))


def task_dirs(run: Path) -> list[Path]:
    found = []
    for dirpath, dirnames, filenames in os.walk(run):
        dirnames[:] = [n for n in dirnames if n not in ("traces", "logs", "hab", "smoke", "__pycache__")]
        if any(f.startswith("step_") and f.endswith(".png") for f in filenames):
            found.append(Path(dirpath))
            dirnames[:] = []
    return found


def task_state(run: Path, d: Path) -> dict:
    files = shots(d)
    last = files[-1] if files else None
    rec = {"id": str(d.relative_to(run)), "n": len(files), "state": "running", "score": None, "outcome": None,
           "last": str(Path(last.path).relative_to(run)) if last else None, "last_name": last.name if last else "",
           "mtime": last.stat().st_mtime if last else 0, "age": time.time() - last.stat().st_mtime if last else 0}
    if (d / "result.txt").exists():
        rec["state"] = "scored"
        try:
            rec["score"] = round(float((d / "result.txt").read_text().split()[0]), 3)
        except (ValueError, IndexError):
            rec["score"] = "?"
    elif (d / "status.json").exists():
        rec["state"] = "finished"
        try:
            s = json.loads((d / "status.json").read_text())
            rec["outcome"] = s.get("outcome") or s.get("stopped_by")
        except (ValueError, OSError):
            pass
    return rec


def make_handler(run: Path):
    run = run.resolve()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store" if ctype != "image/png" else "max-age=3600")
            self.end_headers()
            self.wfile.write(body)

        def inside(self, rel: str) -> Path | None:
            p = (run / rel).resolve()
            return p if p.is_relative_to(run) else None

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                return self.send(200, PAGE.encode(), "text/html; charset=utf-8")
            if u.path == "/api/state":
                tasks = sorted((task_state(run, d) for d in task_dirs(run)),
                               key=lambda t: ({"running": 0, "finished": 1, "scored": 2}[t["state"]], t["id"]))
                return self.send(200, json.dumps({"exp": run.name, "tasks": tasks}).encode(), "application/json")
            if u.path == "/api/steps":
                d = self.inside(q.get("id", [""])[0])
                if not d or not d.is_dir():
                    return self.send(404, b"{}", "application/json")
                steps = [{"name": e.name, "path": str(Path(e.path).relative_to(run)), "mtime": e.stat().st_mtime}
                         for e in shots(d)]
                return self.send(200, json.dumps({"steps": steps}).encode(), "application/json")
            if u.path == "/img":
                p = self.inside(q.get("p", [""])[0])
                if not p or p.suffix != ".png" or not p.is_file():
                    return self.send(404, b"", "text/plain")
                return self.send(200, p.read_bytes(), "image/png")
            self.send(404, b"", "text/plain")

    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.path.expanduser("~/hab-results"))
    ap.add_argument("--exp")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    run = pick_run(Path(a.root), a.exp)
    print(f"serving {run} on http://127.0.0.1:{a.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(run)).serve_forever()


if __name__ == "__main__":
    main()
