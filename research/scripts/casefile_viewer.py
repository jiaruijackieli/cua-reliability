#!/usr/bin/env python3
"""Step-by-step HTML viewer of what a casefile HAB agent did on the screen.

    python research/scripts/casefile_viewer.py research/testing_results/<run>            # every task + index.html
    python research/scripts/casefile_viewer.py research/testing_results/<run>/casefile/prior_auth/emr-medium-3

Writes viewer.html into each task folder (images are linked, not copied) and casefile/index.html for a run.

For every model turn it shows the screenshot the model was given, what the model said (observation, ledger,
audit request / verdicts, the pre-commit auditor's answer), then each action it took: kind, target element,
typed text, result. Runs recorded with the interaction record (hab_casefile.browser shot_dir, from 11-21) also
get, per action, the screenshot taken just before it with the target's box and click point drawn on it, and the
screen after the step. Older runs have no positions: actions are listed by element, and "after" is the next
turn's screenshot. A task that hung keeps its live actions.jsonl / turns.jsonl and is viewable too.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

W, H = 1280, 720
PHASE_COLORS = {"harvest": "#2f6fbf", "execute": "#b5651d", "verify": "#2e8b57"}


def esc(x) -> str:
    return html.escape(str(x), quote=True)


def load_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass  # a line cut off by a crash
    return out


def load_task(d: Path) -> dict:
    cf = json.loads((d / "casefile.json").read_text()) if (d / "casefile.json").exists() else {}
    actions = cf.get("action_log") or load_jsonl(d / "actions.jsonl")
    hab = json.loads((d / "hab_result.json").read_text()) if (d / "hab_result.json").exists() else {}
    status = json.loads((d / "status.json").read_text()) if (d / "status.json").exists() else {}
    return {"dir": d, "cf": cf, "turns": load_jsonl(d / "turns.jsonl"), "actions": actions, "hab": hab,
            "status": status}


def turn_screenshot(d: Path, t: dict) -> str | None:
    if t.get("screenshot"):
        return t["screenshot"]
    # older runs: the screen saved by the observe() that preceded this turn. Harvest turns record the step count
    # after their actions ran, execute / verify turns the count before.
    k = t["step"] - (1 if t["phase"] == "harvest" and t.get("results") else 0)
    name = f"step_{k:03d}_{t['phase']}.png"
    return name if (d / name).exists() else None


def match_actions(turns: list[dict], log: list[dict]) -> list[list[dict]]:
    """Split the action log (one entry per attempted action, in order) over the turns that acted."""
    out, i = [], 0
    for t in turns:
        if "results" in t:
            n = sum(1 for r in t["results"] if not r.startswith("("))
        elif t["phase"] == "verify" and t["reply"].get("actions") and not t["reply"].get("done"):
            # older runs did not keep verify results: take this turn's batch (stops on failure / page change)
            n = 0
            for e in log[i:i + len(t["reply"]["actions"])]:
                if e.get("phase") != "verify" or (n and e.get("url") != t["url"]):
                    break
                n += 1
                if not str(e.get("result", "")).startswith("ok"):
                    break
        else:
            n = 0
        out.append(log[i:i + n])
        i += n
    return out


def overlay(e: dict) -> str:
    parts = []
    if e.get("box"):
        x, y, w, h = e["box"]
        parts.append(f'<div class="box" style="left:{x / W * 100:.2f}%;top:{y / H * 100:.2f}%;'
                     f'width:{max(w, 2) / W * 100:.2f}%;height:{max(h, 2) / H * 100:.2f}%"></div>')
    if e.get("point"):
        x, y = e["point"]
        parts.append(f'<div class="pt" style="left:{x / W * 100:.2f}%;top:{y / H * 100:.2f}%"></div>')
        parts.append(f'<div class="num" style="left:{x / W * 100:.2f}%;top:{y / H * 100:.2f}%">{e.get("index", "")}</div>')
    if e.get("scroll_dy"):
        parts.append(f'<div class="scroll">{"▼" if e["scroll_dy"] > 0 else "▲"} scroll {abs(e["scroll_dy"])}px</div>')
    return "".join(parts)


def describe(e: dict) -> str:
    a = e.get("action", {})
    kind = a.get("kind", "?")
    bits = [f'<b>{esc(kind)}</b>']
    if a.get("ref"):
        bits.append(f'<code>[{esc(a["ref"])}]</code>')
    if e.get("label"):
        bits.append(esc(e["label"]))
    if kind in ("fill", "type_text") and "text" in a:
        bits.append(f'⟵ <span class="typed">{esc(a["text"])}</span>')
    if kind == "press":
        bits.append(f'key <code>{esc(a.get("key") or "Enter")}</code>')
    if kind == "goto":
        bits.append(esc(a.get("url", "")))
    if kind == "click_xy":
        bits.append(f'at ({esc(a.get("x"))}, {esc(a.get("y"))})')
    if kind == "scroll":
        bits.append(esc(a.get("direction", "down")))
    if kind == "wait":
        bits.append(f'{esc(a.get("seconds", 1))}s')
    res = str(e.get("result", ""))
    cls = "ok" if res.startswith("ok") else "bad"
    where = ""
    if e.get("box"):
        where = f' <span class="where">box {e["box"]}</span>'
    elif e.get("point"):
        where = f' <span class="where">point {e["point"]}</span>'
    elif e.get("target"):
        where = f' <span class="where">{esc(e["target"])}</span>'
    nav = ""
    if e.get("url_after") and e.get("url_after") != e.get("url"):
        nav = f' <span class="where">→ {esc(e["url_after"])}</span>'
    return " ".join(bits) + f' <span class="{cls}">{esc(res)}</span>' + where + nav


def img(d: Path, name: str | None, caption: str, extra: str = "") -> str:
    if not name or not (d / name).exists():
        return f'<figure class="missing"><div>no screenshot</div><figcaption>{caption}</figcaption></figure>'
    return (f'<figure><a href="{esc(name)}" target="_blank"><div class="shot"><img loading="lazy" src="{esc(name)}">'
            f'{extra}</div></a><figcaption>{caption}</figcaption></figure>')


def reply_block(t: dict) -> str:
    r = t.get("reply") or {}
    rows = []
    if r.get("observation"):
        rows.append(f'<p class="obs">{esc(r["observation"])}</p>')
    if r.get("remaining"):
        rows.append("<details><summary>still to read</summary><ul>" +
                    "".join(f"<li>{esc(x)}</li>" for x in r["remaining"]) + "</ul></details>")
    if r.get("ledger"):
        rows.append(f'<details><summary>ledger ({len(r["ledger"])})</summary><pre>{esc(json.dumps(r["ledger"], indent=1))}</pre></details>')
    if r.get("navigation_override"):
        rows.append(f'<p><b>navigation override:</b> {esc(r["navigation_override"])}</p>')
    if r.get("request_audit"):
        rows.append(f'<p><b>asks for pre-commit audit of</b> <code>{esc(r["request_audit"])}</code></p>')
    if t.get("audit"):
        a = t["audit"]
        verdict = "APPROVED" if a.get("approve") else "REJECTED"
        rows.append(f'<div class="audit {"ok" if a.get("approve") else "bad"}"><b>auditor: {verdict}</b>' +
                    "".join(f"<div>• {esc(p)}</div>" for p in (a.get("problems") or []) + (a.get("discrepancies") or []))
                    + "</div>")
    if r.get("verdicts"):
        rows.append("<div class='audit'><b>final verdicts</b>" + "".join(
            f'<div class="{"ok" if v.get("ok") else "bad"}">{"✔" if v.get("ok") else "✘"} {esc(v.get("id", ""))} '
            f'{esc(v.get("evidence") or "")}{(" — fix: " + esc(v["fix"])) if v.get("fix") else ""}</div>' for v in r["verdicts"]) + "</div>")
    if r.get("finished") or r.get("done"):
        rows.append("<p><b>says it is done</b></p>")
    rows.append(f'<details><summary>raw reply</summary><pre>{esc(json.dumps(r, indent=1))}</pre></details>')
    return "".join(rows)


def render_task(task: dict) -> str:
    d, cf, turns = task["dir"], task["cf"], task["turns"]
    groups = match_actions(turns, task["actions"])
    positional = any("shot" in e for e in task["actions"])
    run = task["hab"].get("run", {})
    tid = cf.get("task_id") or d.name
    head = [f"<h1>{esc(tid)}</h1><div class='meta'>"]
    if run:
        head.append(f"score <b>{run.get('percentage', 0):.1f}%</b> · {'solved' if run.get('passed') else 'not solved'} · ")
    st = task["status"] or cf
    head.append(f"{esc(st.get('steps', '?'))} steps · {esc(st.get('outcome', 'no result (hung or still running)'))} · "
                f"{(st.get('seconds') or 0) / 60:.0f} min · {len(task['actions'])} actions"
                f"{'' if positional else ' · <i>positions not recorded in this run (older format)</i>'}</div>")
    if cf.get("instruction"):
        head.append(f"<details><summary>task instruction</summary><pre>{esc(cf['instruction'])}</pre></details>")
    if cf.get("work_order"):
        head.append(f"<details><summary>work order (planner)</summary><pre>{esc(json.dumps(cf['work_order'], indent=1))}</pre></details>")
    fails = [r for r in run.get("eval_results", []) if not r.get("success")]
    if fails:
        head.append("<details open><summary>failed checks</summary><ul>" + "".join(
            f"<li>{esc(r.get('description'))} — <i>{esc(r.get('message', '')[:200])}</i></li>" for r in fails) + "</ul></details>")
    body = []
    for n, (t, acts) in enumerate(zip(turns, groups)):
        shot = turn_screenshot(d, t)
        nxt = turn_screenshot(d, turns[n + 1]) if n + 1 < len(turns) else None
        color = PHASE_COLORS.get(t["phase"], "#666")
        figs = [img(d, shot, "what the model saw")]
        if positional:
            for e in acts:
                figs.append(img(d, e.get("shot"), f"{e.get('index')}. before {esc(e['action'].get('kind'))}", overlay(e)))
            if acts:
                figs.append(img(d, f"act_{acts[0].get('step', 0):03d}_after.png", "after the step"))
        elif acts and nxt:
            figs.append(img(d, nxt, "next screen (after the step)"))
        lines = "".join(f"<li>{describe(e)}</li>" for e in acts) or "<li class='none'>no screen action</li>"
        body.append(f'<section><h2 style="border-color:{color}"><span class="ph" style="background:{color}">'
                    f'{esc(t["phase"])}</span> turn {n + 1} · step {esc(t["step"])} · <span class="url">{esc(t["url"])}'
                    f'</span></h2><div class="cols"><div class="say">{reply_block(t)}<h3>actions</h3><ol>{lines}</ol>'
                    f'</div><div class="figs">{"".join(figs)}</div></div></section>')
    if not turns and task["actions"]:  # hung before turns were flushed (older runs): list the raw actions
        body.append("<section><h2>actions (no turn record)</h2><ol>" +
                    "".join(f"<li>{describe(e)}</li>" for e in task["actions"]) + "</ol></section>")
    if not turns and not task["actions"]:
        shots = sorted(p.name for p in d.glob("step_*.png"))
        body.append(f"<section><h2>no turn or action record — {len(shots)} screenshots only</h2>"
                    f"<div class='figs'>{''.join(img(d, s, esc(s)) for s in shots)}</div></section>")
    return PAGE.format(title=esc(tid), body="".join(head) + "".join(body))


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title><style>
body{{font:14px/1.45 -apple-system,system-ui,sans-serif;margin:20px;background:#fafafa;color:#222}}
h1{{margin:0 0 4px}} .meta{{color:#555;margin-bottom:10px}} pre{{white-space:pre-wrap;font-size:12px;background:#f0f0f0;padding:6px}}
section{{background:#fff;border:1px solid #ddd;border-radius:6px;margin:14px 0;padding:10px}}
h2{{font-size:15px;margin:0 0 8px;border-left:5px solid;padding-left:8px}} .ph{{color:#fff;padding:1px 6px;border-radius:3px}}
.url{{color:#777;font-weight:normal;font-size:12px}} .cols{{display:flex;gap:14px}} .say{{flex:0 0 34%;min-width:0}}
.figs{{flex:1;display:flex;flex-wrap:wrap;gap:8px;align-content:flex-start}} figure{{margin:0;width:calc(50% - 4px)}}
figure.missing div{{height:80px;display:flex;align-items:center;justify-content:center;background:#eee;color:#999}}
figcaption{{font-size:12px;color:#555}} .shot{{position:relative;line-height:0;border:1px solid #ccc}} .shot img{{width:100%}}
.box{{position:absolute;border:2px solid #e0245e;background:rgba(224,36,94,.12);box-sizing:border-box}}
.pt{{position:absolute;width:12px;height:12px;margin:-6px 0 0 -6px;border-radius:50%;background:#e0245e;border:2px solid #fff}}
.num{{position:absolute;margin:-26px 0 0 6px;background:#e0245e;color:#fff;font:bold 12px/16px sans-serif;padding:0 4px;border-radius:3px}}
.scroll{{position:absolute;right:6px;top:6px;background:#e0245e;color:#fff;font:bold 12px/18px sans-serif;padding:0 6px;border-radius:3px}}
.ok{{color:#1a7f37}} .bad{{color:#c62828}} .where{{color:#888;font-size:12px}} .typed{{background:#fff3c4;padding:0 3px}}
.audit{{border-left:3px solid #999;padding-left:6px;margin:6px 0}} .obs{{margin-top:0}} .none{{color:#999}} ol{{padding-left:20px}} li{{margin:3px 0}}
table{{border-collapse:collapse}} td,th{{border:1px solid #ddd;padding:3px 8px;text-align:left}}
</style></head><body>{body}</body></html>"""


def task_dirs(root: Path) -> list[Path]:
    if (root / "turns.jsonl").exists() or (root / "casefile.json").exists() or list(root.glob("step_*.png")):
        return [root]
    base = root / "casefile" if (root / "casefile").is_dir() else root
    return sorted(p for p in base.glob("*/*") if p.is_dir())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", type=Path, help="run folder, its casefile/ folder, or one task folder")
    args = ap.parse_args(argv)
    dirs = task_dirs(args.path)
    if not dirs:
        print(f"no casefile task folders under {args.path}", file=sys.stderr)
        return 1
    rows = []
    for d in dirs:
        task = load_task(d)
        (d / "viewer.html").write_text(render_task(task))
        run = task["hab"].get("run", {})
        st = task["status"] or task["cf"]
        rows.append(f'<tr><td><a href="{esc(d.parent.name)}/{esc(d.name)}/viewer.html">{esc(d.name)}</a></td>'
                    f'<td>{run.get("percentage", 0):.1f}%</td><td>{"✔" if run.get("passed") else ""}</td>'
                    f'<td>{esc(st.get("steps", ""))}</td><td>{len(task["actions"])}</td>'
                    f'<td>{esc(st.get("outcome", "no result"))}</td></tr>' if run or st else
                    f'<tr><td><a href="{esc(d.parent.name)}/{esc(d.name)}/viewer.html">{esc(d.name)}</a></td>'
                    f'<td colspan=5>no result (hung)</td></tr>')
    if len(dirs) > 1:
        base = dirs[0].parent.parent
        (base / "index.html").write_text(PAGE.format(title=esc(base.parent.name), body=(
            f"<h1>{esc(base.parent.name)}</h1><table><tr><th>task</th><th>score</th><th>solved</th><th>steps</th>"
            f"<th>actions</th><th>outcome</th></tr>{''.join(rows)}</table>")))
        print(base / "index.html")
    else:
        print(dirs[0] / "viewer.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
