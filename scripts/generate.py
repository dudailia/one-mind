"""Generate strategy pools with fresh, independent headless Claude sessions. Every call is logged.

Usage:
  uv run python scripts/generate.py smoke            # one neutral call, logged, counts toward the cap
  uv run python scripts/generate.py run --pools P N  # generate (resumable)
  uv run python scripts/generate.py status

Each call: `claude -p --safe-mode --tools "" --output-format json --no-session-persistence --model M`
in a fresh empty temp directory, prompt on stdin, ANTHROPIC_API_KEY removed from the environment
(so the call runs on the logged-in subscription). `--safe-mode` disables CLAUDE.md, skills, plugins,
hooks and MCP servers, so no project or user context reaches the session.

Recorded per call (generation/raw/calls.jsonl): call number, pool, bot id, attempt, persona id,
prompt sha256 and file, raw stdout/stderr files, model name(s) reported in the JSON output,
timestamps, duration, exit code, rate-limit flag. The extracted code of a valid bot is written
byte-for-byte to bots/<pool>/<bot_id>.py and never edited.

Pre-registered validation rule: one automated retry (fresh session) that includes the error message
and the failed code; if that also fails the bot is marked failed and stays in the counts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.validate import extract_code, validate_source  # noqa: E402

GEN = ROOT / "generation"
RAW = GEN / "raw"
BOTS = ROOT / "bots"
CALLS = RAW / "calls.jsonl"
STATUS = RAW / "status.json"
PERSONA_FIELDS = ["archetype", "era", "venue", "horizon", "risk_appetite", "beliefs", "voice"]
RATE_RE = re.compile(r"rate.?limit|usage limit|limit reached|overloaded|429|quota|too many requests|"
                     r"resets? at|hit your limit", re.I)
ORDER_SEED = 20261216


def now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def max_calls() -> int:
    return int(os.environ.get("ONE_MIND_MAX_CALLS", "120"))


def model_alias(pool: str | None = None) -> str:
    if pool and pool in POOLS and POOLS[pool][1]:
        return POOLS[pool][1]
    return os.environ.get("ONE_MIND_MODEL", "opus")


def calls_used() -> int:
    if not CALLS.exists():
        return 0
    return sum(1 for line in CALLS.read_text().splitlines() if line.strip())


def load_status() -> dict:
    return json.loads(STATUS.read_text()) if STATUS.exists() else {}


def save_status(st: dict) -> None:
    STATUS.write_text(json.dumps(st, indent=2, sort_keys=True) + "\n")


def interface() -> str:
    return (GEN / "prompts" / "interface.txt").read_text().strip()


def persona_text(p: dict) -> str:
    return "\n".join(f"  {k.replace('_', ' ')}: {p[k]}" for k in PERSONA_FIELDS)


# Pool -> (prompt template, model alias, n bots). Core pools: P, N. Stretch pools (Phase 7, exploratory/replication):
# P2 replication; PS/PH/PF persona pools with other models; A1 one-line persona, A2 card + "be original",
# A3 neutral + "be original" (20 bots each).
POOLS = {
    "P": ("persona.txt", None, 40), "N": ("neutral.txt", None, 40), "smoke": ("neutral.txt", None, 1),
    "P2": ("persona.txt", None, 40),
    # D9: model pools use the same 20 personas as the ablations (P01-P20) to fit the 250-call stretch cap.
    "PS": ("persona.txt", "claude-sonnet-5-5", 20), "PH": ("persona.txt", "claude-haiku-5-5", 20),
    # D10: PF requested claude-fable-5-2 but every call (86, 87, 94) was served by claude-opus-5-5; retired after 3 bots.
    "PF": ("persona.txt", "claude-fable-5-2", 20),
    "A1": ("persona_oneline.txt", None, 20), "A2": ("persona_original.txt", None, 20), "A3": ("neutral_original.txt", None, 20),
}


def pool_uses_persona(pool: str) -> bool:
    return "{persona}" in (GEN / "prompts" / POOLS[pool][0]).read_text() or \
        "{oneline}" in (GEN / "prompts" / POOLS[pool][0]).read_text()


def build_prompt(pool: str, persona: dict | None) -> str:
    t = (GEN / "prompts" / POOLS[pool][0]).read_text()
    fields = {"interface": interface()}
    if "{persona}" in t:
        fields["persona"] = persona_text(persona)
    if "{oneline}" in t:
        fields["oneline"] = f"{persona['archetype']} ({persona['era']}, {persona['venue']})"
    return t.format(**fields).strip() + "\n"


def build_retry(original: str, code: str | None, error: str) -> str:
    t = (GEN / "prompts" / "retry.txt").read_text()
    return t.format(original_prompt=original.strip(), error=error, code=code or "(no code block found)").strip() + "\n"


def claude_cmd(model: str) -> list[str]:
    return ["claude", "-p", "--safe-mode", "--tools", "", "--output-format", "json",
            "--no-session-persistence", "--disable-slash-commands", "--strict-mcp-config", "--model", model]


def call_claude(prompt: str, tag: str, meta: dict) -> dict:
    """One logged call. Returns the call record (including parsed result text)."""
    if calls_used() >= max_calls():
        raise SystemExit(f"ONE_MIND_MAX_CALLS={max_calls()} reached; refusing to call.")
    n = calls_used() + 1
    model = model_alias(meta["pool"])
    out_dir = RAW / meta["pool"]
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{tag}_call{n:03d}"
    (out_dir / f"{stem}.prompt.txt").write_text(prompt)
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    started = now()
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="onemind_gen_") as td:
        try:
            proc = subprocess.run(claude_cmd(model), input=prompt, capture_output=True, text=True,
                                  cwd=td, env=env, timeout=900)
            rc, so, se = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as e:
            rc, so, se = -9, (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), "TIMEOUT"
    dur = round(time.time() - t0, 2)
    (out_dir / f"{stem}.stdout.json").write_text(so)
    (out_dir / f"{stem}.stderr.txt").write_text(se)
    parsed, result_text, models, is_error = {}, "", [], True
    try:
        parsed = json.loads(so)
        result_text = parsed.get("result", "") or ""
        models = sorted((parsed.get("modelUsage") or {}).keys())
        is_error = bool(parsed.get("is_error", False)) or rc != 0
    except json.JSONDecodeError:
        result_text = so
    rate_limited = bool(is_error and RATE_RE.search(result_text + " " + se))
    rec = {
        "call": n, "pool": meta["pool"], "bot_id": meta["bot_id"], "attempt": meta["attempt"],
        "persona_id": meta.get("persona_id"), "model_alias": model, "models_reported": models,
        "started_at": started, "duration_s": dur, "exit_code": rc, "is_error": is_error,
        "rate_limited": rate_limited, "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "prompt_file": str((out_dir / f"{stem}.prompt.txt").relative_to(ROOT)),
        "stdout_file": str((out_dir / f"{stem}.stdout.json").relative_to(ROOT)),
        "stderr_file": str((out_dir / f"{stem}.stderr.txt").relative_to(ROOT)),
        "session_id": parsed.get("session_id"), "num_turns": parsed.get("num_turns"),
        "total_cost_usd_reported": parsed.get("total_cost_usd"), "cmd": claude_cmd(model),
    }
    with CALLS.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    rec["_result_text"] = result_text
    return rec


def call_with_backoff(prompt: str, tag: str, meta: dict, sleep_s: float) -> dict | None:
    waits = [120, 300, 600, 1200, 1800, 1800, 3600, 3600, 3600]
    for w in [*waits, None]:
        rec = call_claude(prompt, tag, meta)
        if not rec["rate_limited"] and not (rec["is_error"] and not rec["_result_text"]):
            time.sleep(sleep_s)
            return rec
        if w is None:
            return None
        print(f"  [{now()}] rate/usage limit or empty error on {tag}; backing off {w}s", flush=True)
        time.sleep(w)
    return None


def generate_one(pool: str, bot_id: str, persona: dict | None, st: dict, sleep_s: float) -> None:
    key = f"{pool}/{bot_id}"
    entry = st.get(key, {"pool": pool, "bot_id": bot_id, "persona_id": persona["id"] if persona else None,
                         "attempts": []})
    if entry.get("final"):
        return
    prompt = build_prompt(pool, persona)
    meta = {"pool": pool, "bot_id": bot_id, "persona_id": entry["persona_id"]}
    att = len(entry["attempts"]) + 1
    while att <= 2:
        if att == 1:
            p = prompt
        else:
            prev = entry["attempts"][-1]
            prev_code = (ROOT / prev["code_file"]).read_text() if prev.get("code_file") else None
            p = build_retry(prompt, prev_code, prev["error"])
        rec = call_with_backoff(p, f"{bot_id}_a{att}", {**meta, "attempt": att}, sleep_s)
        if rec is None:
            print(f"  giving up on {key} for now (limits); resume later", flush=True)
            save_status(st)
            raise SystemExit(3)
        want = POOLS.get(pool, (None, None))[1]
        if want and rec["models_reported"] and want not in rec["models_reported"]:
            # D10: the CLI can silently serve a different model. Stop rather than mislabel a model pool.
            print(f"  MODEL MISMATCH on {key}: requested {want}, served {rec['models_reported']}; stopping", flush=True)
            save_status(st)
            raise SystemExit(4)
        code = extract_code(rec["_result_text"])
        code_file = None
        if code is not None:
            cf = RAW / pool / f"{bot_id}_a{att}_call{rec['call']:03d}.code.py"
            cf.write_bytes(code.encode())
            code_file = str(cf.relative_to(ROOT))
        v = validate_source(code)
        entry["attempts"].append({"attempt": att, "call": rec["call"], "code_file": code_file,
                                  "valid": v.ok, "error": v.error, "models_reported": rec["models_reported"]})
        print(f"  [{now()}] {key} attempt {att}: {'VALID' if v.ok else 'invalid: ' + v.error[:120]}"
              f" ({rec['duration_s']}s, {rec['models_reported']})", flush=True)
        if v.ok:
            (BOTS / pool).mkdir(parents=True, exist_ok=True)
            (BOTS / pool / f"{bot_id}.py").write_bytes(code.encode())
            entry.update(final=True, valid=True, bot_file=f"bots/{pool}/{bot_id}.py",
                         source_code_file=code_file)
            break
        att += 1
    else:
        entry.update(final=True, valid=False)
    st[key] = entry
    save_status(st)


def jobs(pools: list[str]) -> list[tuple[str, str, dict | None]]:
    personas = yaml.safe_load((GEN / "personas.yaml").read_text())
    js: list[tuple[str, str, dict | None]] = []
    for pool in pools:
        n = POOLS[pool][2]
        if pool_uses_persona(pool):
            js += [(pool, p["id"], p) for p in personas[:n]]
        else:
            js += [(pool, f"{pool}{i:02d}" if pool != "N" else f"N{i:02d}", None) for i in range(1, n + 1)]
    random.Random(ORDER_SEED).shuffle(js)  # interleave pools so time-of-generation is balanced
    return js


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["smoke", "run", "status"])
    ap.add_argument("--pools", nargs="+", default=["P", "N"])
    ap.add_argument("--sleep", type=float, default=8.0)
    a = ap.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    if a.cmd == "status":
        st = load_status()
        for pool in sorted({v["pool"] for v in st.values()}):
            vs = [v for v in st.values() if v["pool"] == pool]
            print(pool, "final", sum(bool(v.get("final")) for v in vs), "valid", sum(bool(v.get("valid")) for v in vs),
                  "failed", sum(v.get("final") and not v.get("valid") for v in vs))
        print("calls used", calls_used(), "of", max_calls())
        return
    if a.cmd == "smoke":
        prompt = build_prompt("smoke", None)
        rec = call_claude(prompt, "smoke", {"pool": "smoke", "bot_id": "smoke", "attempt": 1})
        code = extract_code(rec["_result_text"])
        v = validate_source(code)
        print(json.dumps({k: v_ for k, v_ in rec.items() if k != "_result_text"}, indent=1))
        print("validation:", v)
        return
    st = load_status()
    if "PF" in a.pools:
        raise SystemExit("PF is retired (D10): claude-fable-5-2 was served by claude-opus-5-5")
    todo = [j for j in jobs(a.pools) if not st.get(f"{j[0]}/{j[1]}", {}).get("final")]
    print(f"[{now()}] {len(todo)} bots to generate; calls used {calls_used()}/{max_calls()}", flush=True)
    for pool, bot_id, persona in todo:
        generate_one(pool, bot_id, persona, st, a.sleep)
    print(f"[{now()}] done; calls used {calls_used()}/{max_calls()}", flush=True)


if __name__ == "__main__":
    main()
