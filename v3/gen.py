"""Part 3 generator: v1's prompts, sent to claude-opus-5-6 (v3/DECLARATION.md). Resumable; every call is logged.

  uv run python -m v3.gen run [--limit K] [--workers 4]
  uv run python -m v3.gen status

Prompts, retry prompt, job order, command line and validation come from v1's scripts/generate.py and onemind/validate.py.
Differences: the model name; a separate log (v3/generation/raw) and bot folder (v3/bots); a cap of 100 calls; the reported
model of every output must be exactly the requested one; a usage-limit reply stops the run (exit 3) so that no more of
the cap is spent, and the slot is redone on the next run.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from multiprocessing import get_context
from pathlib import Path

from onemind.validate import extract_code, validate_source

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("onemind_v1_generate", ROOT / "scripts" / "generate.py")
V1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V1)

MODEL = "claude-opus-5-6"
HARD_CAP = 100
POOL_OF = {"P": "P56", "N": "N56"}  # v1 pool -> part 3 pool
RAW = ROOT / "v3" / "generation" / "raw"
BOTS = ROOT / "v3" / "bots"
LOCK = threading.Lock()
STOP = threading.Event()


class Stop(Exception):
    """Ends the run; code 3 = usage limit (resume later), 4 = wrong model, 5 = cap reached."""

    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def cap() -> int:
    return min(HARD_CAP, int(os.environ.get("ONE_MIND_V3_MAX_CALLS", HARD_CAP)))


def read_calls() -> list[dict]:
    f = RAW / "calls.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.exists() else []


def load_status() -> dict:
    f = RAW / "status.json"
    return json.loads(f.read_text()) if f.exists() else {}


def save_slot(key: str, entry: dict) -> None:
    with LOCK:
        st = load_status()
        st[key] = entry
        tmp = RAW / "status.json.tmp"
        tmp.write_text(json.dumps(st, indent=2, sort_keys=True) + "\n")
        tmp.replace(RAW / "status.json")


def jobs() -> list[dict]:
    out = []
    for pool, bot, persona in V1.jobs(["P", "N"]):
        out.append({"pool": POOL_OF[pool], "v1_pool": pool, "bot_id": bot, "persona_id": persona["id"] if persona else None,
                    "prompt": V1.build_prompt(pool, persona)})
    return out


def check_prompts(js: list[dict]) -> None:
    """Every first-attempt prompt must equal the one v1 sent for the same bot (sha256 in v1's call log)."""
    v1 = {(c["pool"], c["bot_id"]): c["prompt_sha256"] for c in
          (json.loads(x) for x in V1.CALLS.read_text().splitlines() if x.strip()) if c["attempt"] == 1}
    bad = [j["bot_id"] for j in js if v1.get((j["v1_pool"], j["bot_id"])) != hashlib.sha256(j["prompt"].encode()).hexdigest()]
    if bad or len(js) != 80:
        raise SystemExit(f"prompts differ from v1 for {bad} ({len(js)} jobs)")


_next = {"n": None}


def reserve_call() -> int:
    """Call numbers are reserved before the call is made, so parallel workers cannot pass the cap together."""
    with LOCK:
        if _next["n"] is None:
            _next["n"] = len(read_calls())
        if _next["n"] >= cap():
            raise Stop(5, f"cap of {cap()} calls reached")
        _next["n"] += 1
        return _next["n"]


def call(prompt: str, job: dict, attempt: int) -> tuple[dict, str]:
    n = reserve_call()
    d = RAW / job["pool"]
    d.mkdir(parents=True, exist_ok=True)
    stem = f"{job['bot_id']}_a{attempt}_call{n:03d}"
    (d / f"{stem}.prompt.txt").write_text(prompt)
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    cmd = V1.claude_cmd(MODEL)
    started, t0 = V1.now(), time.time()
    with tempfile.TemporaryDirectory(prefix="onemind_v3_") as td:
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=td, env=env, timeout=900)
            rc, so, se = r.returncode, r.stdout, r.stderr
        except subprocess.TimeoutExpired as e:
            rc, so, se = -9, e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), "TIMEOUT"
    (d / f"{stem}.stdout.json").write_text(so)
    (d / f"{stem}.stderr.txt").write_text(se)
    try:
        o = json.loads(so)
        text, models = o.get("result") or "", sorted((o.get("modelUsage") or {}).keys())
        err = bool(o.get("is_error")) or rc != 0
    except json.JSONDecodeError:
        o, text, models, err = {}, so, [], True
    rec = {"call": n, "pool": job["pool"], "bot_id": job["bot_id"], "attempt": attempt, "persona_id": job["persona_id"],
           "model_requested": MODEL, "models_reported": models, "started_at": started,
           "duration_s": round(time.time() - t0, 2), "exit_code": rc, "is_error": err,
           "rate_limited": bool(err and V1.RATE_RE.search(text + " " + se)),
           "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
           "effort_env": env.get("CLAUDE_EFFORT"), "cli_version": CLI["version"],
           "usage": {k: (o.get("usage") or {}).get(k) for k in ("input_tokens", "output_tokens", "output_tokens_details")},
           "total_cost_usd_reported": o.get("total_cost_usd"), "session_id": o.get("session_id"),
           "num_turns": o.get("num_turns"), "cmd": cmd,
           **{f"{k}_file": f"v3/generation/raw/{job['pool']}/{stem}.{x}" for k, x in
              (("prompt", "prompt.txt"), ("stdout", "stdout.json"), ("stderr", "stderr.txt"))}}
    with LOCK, (RAW / "calls.jsonl").open("a") as f:
        f.write(json.dumps(rec) + "\n")
    return rec, text


CLI = {"version": None}


def validate(code: str | None):
    """v1's validator in a fresh process: its time budgets use signals, which need a process's main thread."""
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as ex:
        return ex.submit(validate_source, code).result()


def run_slot(job: dict) -> str:
    key = f"{job['pool']}/{job['bot_id']}"
    e = load_status().get(key) or {"pool": job["pool"], "bot_id": job["bot_id"], "persona_id": job["persona_id"],
                                   "attempts": []}
    while not e.get("final"):
        if STOP.is_set():
            return f"{key}: not run (stopped)"
        att = len(e["attempts"]) + 1
        prompt = job["prompt"]
        if att == 2:
            prev = e["attempts"][0]
            code = (ROOT / prev["code_file"]).read_text() if prev["code_file"] else None
            prompt = V1.build_retry(prompt, code, prev["error"])
        rec, text = call(prompt, job, att)
        if rec["rate_limited"] or (rec["is_error"] and not text):
            raise Stop(3, f"{key}: usage limit or empty error on call {rec['call']}: {text[:120]!r}")
        if rec["models_reported"] != [MODEL]:
            raise Stop(4, f"{key}: call {rec['call']} reported {rec['models_reported']}, wanted [{MODEL!r}]")
        code = extract_code(text)
        cf = None
        if code is not None:
            p = RAW / job["pool"] / f"{job['bot_id']}_a{att}_call{rec['call']:03d}.code.py"
            p.write_bytes(code.encode())
            cf = str(p.relative_to(ROOT))
        v = validate(code)
        e["attempts"].append({"attempt": att, "call": rec["call"], "code_file": cf, "valid": v.ok, "error": v.error,
                              "models_reported": rec["models_reported"]})
        if v.ok:
            (BOTS / job["pool"]).mkdir(parents=True, exist_ok=True)
            out = BOTS / job["pool"] / f"{job['bot_id']}.py"
            out.write_bytes(code.encode())
            e.update(final=True, valid=True, bot_file=str(out.relative_to(ROOT)), source_code_file=cf)
        elif att == 2:
            e.update(final=True, valid=False)
        save_slot(key, e)
        print(f"[{V1.now()}] call {rec['call']} {key} attempt {att}: "
              f"{'VALID' if v.ok else 'invalid: ' + str(v.error)[:120]} ({rec['duration_s']}s)", flush=True)
    return f"{key}: {'valid' if e['valid'] else 'FAILED'}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "status"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    js = jobs()
    st = load_status()
    if a.cmd == "status":
        for p in POOL_OF.values():
            v = [e for e in st.values() if e["pool"] == p and e.get("final")]
            print(p, "final", len(v), "valid", sum(e["valid"] for e in v), "failed", sum(not e["valid"] for e in v))
        cs = read_calls()
        print("calls", len(cs), "of", cap(), "limited", sum(c["rate_limited"] for c in cs), "models",
              sorted({m for c in cs for m in c["models_reported"]}))
        return 0
    check_prompts(js)
    RAW.mkdir(parents=True, exist_ok=True)
    CLI["version"] = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
    todo = [j for j in js if not st.get(f"{j['pool']}/{j['bot_id']}", {}).get("final")][: a.limit]
    print(f"{len(todo)} slots to run; {len(read_calls())}/{cap()} calls used; CLI {CLI['version']}", flush=True)
    code = 0
    with ThreadPoolExecutor(a.workers) as ex:
        for f in as_completed([ex.submit(run_slot, j) for j in todo]):
            try:
                f.result()
            except Stop as s:
                STOP.set()
                code = max(code, s.code)
                print(f"STOP ({s.code}) {s}", flush=True)
            except BaseException:
                STOP.set()
                raise
    print(f"done, exit {code}; {len(read_calls())}/{cap()} calls used", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
