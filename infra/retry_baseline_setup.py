"""Run on the GPU host: retry infrastructure errors after the primary suite.

Never repeat evaluated model failures. Preserve each failed infrastructure attempt.
The independent EventBridge cutoff remains in force throughout this follow-up.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import psutil
import requests
from dotenv import load_dotenv

ROOT = Path.home()
BENCH = ROOT / "OSWorld"
OUT = BENCH / "results/baseline-multi30-20261022"
PY = BENCH / ".venv/bin/python"
SERVE = ROOT / "baseline-serving/bin/vllm"
SCRIPT = ROOT / "research/scripts/osworld_baseline.py"
load_dotenv(BENCH / ".env")
os.chdir(BENCH)
os.environ.update(OMP_NUM_THREADS="1", TOKENIZERS_PARALLELISM="false",
                  DEFAULT_TTL_MINUTES="60", PYTHONPATH=f"{BENCH}:{ROOT / 'research/vendor'}")


def stop_tree(pid):
    try:
        parent = psutil.Process(pid)
        procs = [parent, *parent.children(recursive=True)]
    except psutil.NoSuchProcess:
        return
    for p in procs:
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(procs, timeout=30)
    for p in alive:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(alive, timeout=10)


def main():
    primary = psutil.Process(int(sys.argv[1]))
    print("Waiting for primary coordinator", primary.pid, flush=True)
    while primary.is_running() and primary.status() != psutil.STATUS_ZOMBIE:
        time.sleep(5)

    # Cancel only the primary suite's verified transient shutdown timer. The
    # separately configured AWS stop at 04:40 Pacific is never changed here.
    log = (ROOT / "baseline-run.log").read_text()
    timers = re.findall(r"Running timer as unit:\s*(\S+\.timer)", log)
    for unit in timers[-1:]:
        service = unit.removesuffix(".timer") + ".service"
        cmd = subprocess.run(["systemctl", "show", service, "-p", "ExecStart", "--value"],
                             capture_output=True, text=True, check=True).stdout
        if "/usr/sbin/shutdown" in cmd and "-h now" in cmd:
            subprocess.run(["sudo", "systemctl", "stop", unit], check=True)
            print("Deferred finish shutdown for infrastructure retries:", unit, flush=True)

    manifest = json.loads((OUT / "manifest.json").read_text())
    model_ids = {m.split("/")[-1]: (m, rev) for m, rev in manifest["models"].items()}
    code = (
        "import sys,json; from pathlib import Path; "
        "sys.path.insert(0,str(Path.home()/'research/scripts')); "
        "from osworld_baseline import one_task; "
        "a=json.load(open(sys.argv[1])); r=one_task(a,sys.argv[2],sys.argv[3]); "
        "sys.exit(0 if r['status']=='evaluated' else 2)"
    )
    for model in ("Qwen3.8-27B", "Qwen3.5-9B", "UI-Mate-9B"):
        errors = [p for p in (OUT / model).glob("multi_apps/*/status.json")
                  if json.loads(p.read_text())["status"] == "infrastructure_error"]
        if not errors:
            continue
        config_path = OUT / model / "config.json"
        config = json.loads(config_path.read_text())
        port = 8001 if model == "UI-Mate-9B" else 8000
        repo, revision = model_ids[model]
        command = [str(SERVE), "serve", repo, "--revision", revision,
                   "--served-model-name", model, "--host", "127.0.0.1", "--port", str(port),
                   "--dtype", "bfloat16", "--tensor-parallel-size", "1",
                   "--gpu-memory-utilization", "0.90" if "27B" in model else "0.44",
                   "--max-model-len", "131072", "--max-num-seqs", "3",
                   "--max-num-batched-tokens", "4096", "--limit-mm-per-prompt", '{"image":6,"video":0}',
                   "--mm-encoder-tp-mode", "data", "--chat-template-content-format", "openai", "--enforce-eager"]
        with (OUT / f"retry-serve-{model}.log").open("w") as log_file:
            server = subprocess.Popen(command, stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                for _ in range(240):
                    if server.poll() is not None:
                        raise RuntimeError(f"Retry server failed for {model}")
                    try:
                        if requests.get(f"http://127.0.0.1:{port}/v1/models", timeout=3).ok:
                            break
                    except requests.RequestException:
                        pass
                    time.sleep(5)
                else:
                    raise TimeoutError("Retry server readiness timed out")
                for status_path in errors:
                    task_dir = status_path.parent
                    # If evaluation succeeded and only artifact recording failed,
                    # retain that score instead of repeating model execution.
                    if (task_dir / "result.txt").exists():
                        status = json.loads(status_path.read_text())
                        status.update(status="evaluated", score=float((task_dir / "result.txt").read_text()),
                                      artifact_error=status.get("error"))
                        status_path.write_text(json.dumps(status, indent=2) + "\n")
                        continue
                    archive = OUT / "_infrastructure_attempts" / model / task_dir.name / str(time.time_ns())
                    archive.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(task_dir), archive)
                    print("Retrying setup error:", model, task_dir.name, flush=True)
                    subprocess.run([str(PY), "-c", code, str(config_path), "multi_apps", task_dir.name], check=False)
            finally:
                stop_tree(server.pid)
        subprocess.run([str(PY), str(ROOT / "research/scripts/baseline_report.py"), str(OUT)], check=True)

    subprocess.run([str(PY), str(ROOT / "research/scripts/baseline_report.py"), str(OUT)], check=True)
    (OUT / "pending-infrastructure-retries").unlink(missing_ok=True)
    (OUT / "finished-at.txt").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + "\n")
    subprocess.run(["sudo", "systemd-run", "--on-active=2min", "/usr/sbin/shutdown", "-h", "now"], check=True)


if __name__ == "__main__":
    main()
