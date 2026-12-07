#!/usr/bin/env python3
"""OneBitOS desktop app: the one-bit channel in your browser.

A tiny local web UI (stdlib only, bound to 127.0.0.1) over the same agent:
giant YES/NO buttons, keyboard (j/f, arrow keys, space), and a single-
switch mode where pressing anything = YES and silence = NO. Live actions
by default — the agent opens apps/files and prepares drafts on this Mac,
risk-gated exactly as in onebit.py (ceiling: DRAFT; you press Send).

    .venv/bin/python onebit_app.py            # opens http://127.0.0.1:8741
    .venv/bin/python onebit_app.py --no-open  # don't auto-open the browser
"""

import argparse
import json
import queue
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from onebitos import agent, collectors
from onebitos.bitio import BitIO

PORT = 8741


class SessionAbort(Exception):
    pass


class App:
    """Shared state between the HTTP handlers and the agent thread."""

    def __init__(self):
        self.lock = threading.Lock()
        self.answers = queue.Queue()
        self.worker = None
        self.reset_state()

    def reset_state(self):
        with self.lock:
            self.answered_qid = 0
            self.state = {
                "phase": "idle",          # idle | running | done
                "question": None,         # {text, kind, typed, candidates, qid}
                "log": [],
                "bits": 0,
                "result": None,
                "qid": 0,
            }

    # state updates (called from the agent thread)

    def log(self, text):
        with self.lock:
            self.state["log"].append(text)

    def set_question(self, text, kind, typed, candidates):
        with self.lock:
            self.state["qid"] += 1
            self.state["question"] = {
                "text": text, "kind": kind, "typed": typed,
                "candidates": candidates, "qid": self.state["qid"],
            }

    def question_answered(self):
        with self.lock:
            self.state["question"] = None
            self.state["bits"] += 1

    def finish(self, result_text):
        with self.lock:
            self.state["phase"] = "done"
            self.state["question"] = None
            self.state["result"] = result_text

    # session control (called from HTTP handlers)

    def start(self, dry_run):
        with self.lock:
            if self.state["phase"] == "running":
                return False
        self.reset_state()
        with self.lock:
            self.state["phase"] = "running"
        while not self.answers.empty():  # drop stale clicks
            self.answers.get_nowait()
        self.worker = threading.Thread(target=self._run, args=(dry_run,),
                                       daemon=True)
        self.worker.start()
        return True

    def abort(self):
        self.answers.put(None)

    def answer(self, bit, qid):
        with self.lock:
            q = self.state["question"]
            if q is None or q["qid"] != qid or qid == self.answered_qid:
                return False  # stale/duplicate click — one bit per question
            self.answered_qid = qid
        self.answers.put(int(bit))
        return True

    # the agent session

    def _run(self, dry_run):
        try:
            self.log("reading context (screen, recent files, calendar)…")
            ctx = collectors.collect()
            io = BitIO(WebChannel(self))
            io.say = self.log
            result = agent.run(io=io, ctx=ctx, dry_run=dry_run)
            if result is not None:
                h, success = result
                self.finish(("✓ " if success else "✗ ") + h.name
                            + (" (rehearsal — nothing executed)" if dry_run
                               else ""))
            else:
                self.finish("no action taken")
        except SessionAbort:
            self.log("session cancelled")
            self.finish("cancelled — nothing was executed")
        except Exception as e:  # surface, never hang the UI
            self.log(f"error: {e!r}")
            self.finish("error — see log")


class WebChannel:
    """BitChannel whose bits are button presses in the web UI."""

    eps = 0.0

    def __init__(self, app):
        self.app = app

    def read(self, query):
        payload = query.payload or {}
        self.app.set_question(
            query.text, query.kind, payload.get("typed"),
            list(payload.get("candidates", [])) or None)
        bit = self.app.answers.get()
        if bit is None:
            raise SessionAbort
        self.app.question_answered()
        return bit


APP = App()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # keep the terminal quiet

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/state":
            with APP.lock:
                self._json(APP.state)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        data = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/start":
            self._json({"ok": APP.start(bool(data.get("dry_run")))})
        elif self.path == "/answer":
            self._json({"ok": APP.answer(data["bit"], data["qid"])})
        elif self.path == "/abort":
            APP.abort()
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)


PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>OneBitOS</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root { color-scheme: dark; }
* { box-sizing: border-box; margin: 0; }
body { font-family: -apple-system, "SF Pro", Helvetica, sans-serif;
       background: #101418; color: #e8ecf1; min-height: 100vh;
       display: flex; flex-direction: column; align-items: center; }
header { width: 100%; max-width: 780px; display: flex; align-items: baseline;
         gap: 14px; padding: 18px 20px 6px; }
h1 { font-size: 20px; letter-spacing: .5px; }
h1 span { color: #57b6ff; }
#bits { margin-left: auto; font-variant-numeric: tabular-nums; color: #8aa0b4; }
main { width: 100%; max-width: 780px; padding: 8px 20px 30px; }
#card { background: #1a2027; border: 1px solid #2a323c; border-radius: 16px;
        padding: 28px 24px; min-height: 200px; display: flex;
        flex-direction: column; gap: 18px; }
#question { font-size: 27px; line-height: 1.35; font-weight: 600;
            min-height: 74px; }
#typed { font-family: ui-monospace, Menlo, monospace; font-size: 22px;
         color: #ffd479; min-height: 28px; display: none; }
#chips { display: none; flex-wrap: wrap; gap: 8px; }
#chips b { background: #26303b; border: 1px solid #3a4652; border-radius: 8px;
           padding: 6px 12px; font-size: 20px; font-weight: 600; }
#buttons { display: flex; gap: 14px; }
button { font: inherit; cursor: pointer; border: none; border-radius: 12px; }
.bit { flex: 1; padding: 26px 0; font-size: 26px; font-weight: 700;
       color: #fff; transition: transform .06s; }
.bit:active { transform: scale(.97); }
#no  { background: #7c3438; }
#yes { background: #2e7d4f; }
.bit small { display: block; font-size: 13px; font-weight: 400; opacity: .75;
             margin-top: 4px; }
#countdown { height: 6px; background: #26303b; border-radius: 3px;
             overflow: hidden; display: none; }
#countdown div { height: 100%; width: 100%; background: #57b6ff; }
#idle { display: flex; flex-direction: column; gap: 16px; align-items: start; }
#idle p { color: #8aa0b4; line-height: 1.5; }
.go { background: #57b6ff; color: #0b1017; padding: 14px 26px;
      font-size: 19px; font-weight: 700; }
label { color: #8aa0b4; font-size: 14px; display: flex; gap: 7px;
        align-items: center; user-select: none; }
#result { font-size: 22px; font-weight: 600; color: #7fd6a1; }
#log { margin-top: 16px; background: #151a20; border: 1px solid #232b34;
       border-radius: 12px; padding: 12px 16px; font-family: ui-monospace,
       Menlo, monospace; font-size: 13px; color: #9db1c3; max-height: 220px;
       overflow-y: auto; white-space: pre-wrap; }
#abort { background: none; color: #66788a; font-size: 13px;
         text-decoration: underline; align-self: center; }
footer { color: #4d5c6b; font-size: 12px; padding: 10px 20px 24px;
         max-width: 780px; }
kbd { background: #26303b; border-radius: 4px; padding: 1px 6px;
      font-size: 12px; }
</style></head><body>
<header><h1>One<span>Bit</span>OS</h1><div id="bits"></div></header>
<main>
 <div id="card">
  <div id="idle">
   <p>Think of what you want to do on this Mac. I'll figure it out with
      yes/no questions and handle the clicks, menus and typing — you only
      ever answer one bit at a time. Drafts are always confirmed and
      nothing is ever sent or deleted by me.</p>
   <label><input type="checkbox" id="dry"> rehearsal mode (decide
      everything, execute nothing)</label>
   <label><input type="checkbox" id="switch"> single-switch mode: any key =
      YES, silence for <input type="range" id="win" min="2" max="6"
      value="3" style="width:90px"> <span id="winv">3</span>s = NO</label>
   <button class="go" id="start">Start</button>
  </div>
  <div id="ask" style="display:none">
   <div id="question"></div>
   <div id="typed"></div>
   <div id="chips"></div>
   <div id="countdown"><div></div></div>
   <div id="buttons">
    <button class="bit" id="no">NO<small>F · ← · (silence)</small></button>
    <button class="bit" id="yes">YES<small>J · → · space · enter</small></button>
   </div>
   <button id="abort">cancel this session</button>
  </div>
  <div id="doneBox" style="display:none">
   <div id="result"></div>
   <div style="margin-top:16px"><button class="go" id="again">Start another task</button></div>
  </div>
 </div>
 <div id="log" style="display:none"></div>
</main>
<footer>Local only (127.0.0.1). The agent's ceiling is DRAFT: it can open
and prepare, never send, share, delete or buy. Keyboard: <kbd>J</kbd> yes ·
<kbd>F</kbd> no.</footer>
<script>
const $ = id => document.getElementById(id);
let qid = null, timer = null, deadline = null, phase = "idle";

$("win").oninput = () => $("winv").textContent = $("win").value;

async function post(path, body) {
  await fetch(path, {method: "POST", body: JSON.stringify(body || {})});
}
function sendBit(b) {
  if (qid === null) return;
  const id = qid; qid = null; stopCountdown();
  post("/answer", {bit: b, qid: id});
}
function startCountdown() {
  const secs = +$("win").value;
  $("countdown").style.display = "block";
  deadline = Date.now() + secs * 1000;
  timer = setInterval(() => {
    const left = deadline - Date.now();
    $("countdown").firstElementChild.style.width =
      Math.max(0, left / (secs * 1000) * 100) + "%";
    if (left <= 0) sendBit(0);
  }, 50);
}
function stopCountdown() {
  clearInterval(timer); timer = null;
  $("countdown").style.display = "none";
}

$("start").onclick = () => post("/start", {dry_run: $("dry").checked});
$("again").onclick = () => post("/start", {dry_run: $("dry").checked});
$("yes").onclick = () => sendBit(1);
$("no").onclick = () => sendBit(0);
$("abort").onclick = () => post("/abort");
document.addEventListener("keydown", e => {
  if (phase !== "running" || qid === null) return;
  if ($("switch").checked) { sendBit(1); return; }
  if (["j", "y", "1", "ArrowRight", " ", "Enter"].includes(e.key)) sendBit(1);
  if (["f", "n", "0", "ArrowLeft"].includes(e.key)) sendBit(0);
});

async function poll() {
  try {
    const s = await (await fetch("/state")).json();
    phase = s.phase;
    $("bits").textContent = s.bits ? s.bits + " bits" : "";
    $("idle").style.display = s.phase === "idle" ? "flex" : "none";
    $("ask").style.display =
      s.phase === "running" && s.question ? "block" : "none";
    $("doneBox").style.display = s.phase === "done" ? "block" : "none";
    if (s.phase === "done") $("result").textContent = s.result;
    $("log").style.display = s.log.length ? "block" : "none";
    const lg = $("log");
    if (lg.textContent !== s.log.join("\n")) {
      lg.textContent = s.log.join("\n"); lg.scrollTop = lg.scrollHeight;
    }
    const q = s.question;
    if (q && q.qid !== qid) {
      qid = q.qid;
      $("question").textContent = q.text;
      $("typed").style.display = q.typed != null ? "block" : "none";
      $("typed").textContent = q.typed != null ? "> " + q.typed + "_" : "";
      const chips = $("chips");
      chips.innerHTML = "";
      if (q.candidates) {
        for (const c of q.candidates) {
          const b = document.createElement("b");
          b.textContent = c === " " ? "␣" : c;
          chips.appendChild(b);
        }
      }
      chips.style.display = q.candidates ? "flex" : "none";
      stopCountdown();
      if ($("switch").checked) startCountdown();
    } else if (!q) { qid = null; stopCountdown(); }
  } catch (e) { /* server restarting; keep polling */ }
  setTimeout(poll, 200);
}
poll();
</script></body></html>
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"OneBitOS running at {url}  (ctrl-C to quit)")
    if not args.no_open:
        subprocess.run(["open", url], check=False)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
