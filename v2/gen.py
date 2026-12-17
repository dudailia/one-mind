"""v2 generator: run recipe batches with fresh, independent headless Claude sessions. Every call is logged.

  ONE_MIND_MAX_CALLS=700 uv run python -m v2.gen run --phase search --recipes R01_persona_active R02_taxonomy ...
  ONE_MIND_MAX_CALLS=700 uv run python -m v2.gen run --phase final --recipes <winner> --pool W --slots 40
  uv run python -m v2.gen status

Each call: v1's isolation (`claude -p --safe-mode --tools "" --output-format json --no-session-persistence
--disable-slash-commands --strict-mcp-config --model claude-opus-5-5`), a fresh empty temp directory, prompt on stdin,
ANTHROPIC_API_KEY removed. The served model is checked against the requested one; a mismatch stops the run.
Call log: v2/generation/raw/calls.jsonl (v2's own; v1's log is untouched). Caps: ONE_MIND_MAX_CALLS over the whole v2
log; at most SEARCH_MAX_CALLS calls with phase "search". A batch starts only if its worst case fits the remaining budget.
Validation: v1's rule (onemind.validate), one automated retry with the error, then failed (an idle slot).
Critic recipes: after a valid bot, replay it on the critic tapes; if it fails the recipe's checks, one revision call
(fresh session, given the prompt, the code and the feedback); the revision replaces the bot only if it is valid and its
penalty is lower. Generated code is never edited; every attempt is saved; the bot file is the chosen attempt verbatim.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import yaml

from onemind.validate import extract_code, validate_source
from v2 import metrics as M
from v2.recipe_lib import ROOT, SHARED, Recipe, build_prompt, load_recipe, summary_line

RAW = ROOT / "v2" / "generation" / "raw"
BOTS = ROOT / "v2" / "bots"
CALLS = RAW / "calls.jsonl"
MODEL = "claude-opus-5-5"
SEARCH_MAX_CALLS = 520
RATE_RE = re.compile(r"rate.?limit|usage.?limit|limit reached|overloaded|429|quota|too many requests|"
                     r"resets? at|resets \d|hit your .{0,24}limit", re.I)


def is_limit_reply(parsed: dict, text: str, stderr: str) -> bool:
    """Usage or rate limit: the CLI reports api_error_status 429 / api_error "usage_limit_reached" in its JSON
    (bug fixed after round 1: the text check alone missed "You've hit your 5-hour limit")."""
    if parsed.get("api_error_status") == 429 or "limit" in str(parsed.get("api_error") or ""):
        return True
    return bool(RATE_RE.search((text or "") + " " + (stderr or "")))
BACKOFF = [60, 300, 900, 1800]


class UsageLimitStop(RuntimeError):
    pass


class ModelMismatch(RuntimeError):
    pass


def rel(p: Path) -> str:
    try:
        return str(Path(p).relative_to(ROOT))
    except ValueError:  # outside the repository (tests)
        return str(p)


def now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def max_calls() -> int:
    return int(os.environ.get("ONE_MIND_MAX_CALLS", "120"))


class CallLog:
    """Thread-safe call numbering and logging against the caps."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        RAW.mkdir(parents=True, exist_ok=True)
        recs = [json.loads(x) for x in CALLS.read_text().splitlines() if x.strip()] if CALLS.exists() else []
        self.used = len(recs)
        self.used_search = sum(r["phase"] == "search" for r in recs)
        self.stop = threading.Event()

    def reserve(self, phase: str) -> int:
        with self.lock:
            if self.used >= max_calls():
                raise SystemExit(f"ONE_MIND_MAX_CALLS={max_calls()} reached; refusing to call.")
            if phase == "search" and self.used_search >= SEARCH_MAX_CALLS:
                raise SystemExit(f"search cap {SEARCH_MAX_CALLS} reached; refusing to call.")
            self.used += 1
            self.used_search += phase == "search"
            return self.used

    def write(self, rec: dict) -> None:
        with self.lock:
            with CALLS.open("a") as f:
                f.write(json.dumps(rec) + "\n")


LOG: CallLog | None = None
# Validation and critic replays run in spawned worker processes: the sandbox's time budget uses SIGALRM, which works
# only in a process's main thread (model calls run in threads).
PROC: ProcessPoolExecutor | None = None


def _validate_job(code: str | None) -> tuple[bool, str]:
    v = validate_source(code)
    return v.ok, v.error


def in_proc(fn, *args):
    assert PROC is not None
    return PROC.submit(fn, *args).result()


def claude_cmd() -> list[str]:
    return ["claude", "-p", "--safe-mode", "--tools", "", "--output-format", "json", "--no-session-persistence",
            "--disable-slash-commands", "--strict-mcp-config", "--model", MODEL]


def call_claude(prompt: str, out_dir: Path, stem: str, meta: dict) -> dict:
    assert LOG is not None
    if LOG.stop.is_set():
        raise UsageLimitStop("stop flag set")
    n = LOG.reserve(meta["phase"])
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{stem}_call{n:03d}"
    (out_dir / f"{stem}.prompt.txt").write_text(prompt)
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    started, t0 = now(), time.time()
    with tempfile.TemporaryDirectory(prefix="onemind_v2_gen_") as td:
        try:
            proc = subprocess.run(claude_cmd(), input=prompt, capture_output=True, text=True, cwd=td, env=env,
                                  timeout=900)
            rc, so, se = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as e:
            rc, so, se = -9, (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), "TIMEOUT"
    dur = round(time.time() - t0, 2)
    (out_dir / f"{stem}.stdout.json").write_text(so)
    (out_dir / f"{stem}.stderr.txt").write_text(se)
    parsed, text, models, is_error = {}, "", [], True
    try:
        parsed = json.loads(so)
        text = parsed.get("result", "") or ""
        models = sorted((parsed.get("modelUsage") or {}).keys())
        is_error = bool(parsed.get("is_error", False)) or rc != 0
    except json.JSONDecodeError:
        text = so
    rec = {"call": n, **meta, "model_requested": MODEL, "models_reported": models, "started_at": started,
           "duration_s": dur, "exit_code": rc, "is_error": is_error,
           "rate_limited": bool(is_error and is_limit_reply(parsed, text, se)),
           "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
           "prompt_file": rel(out_dir / f"{stem}.prompt.txt"),
           "stdout_file": rel(out_dir / f"{stem}.stdout.json"),
           "stderr_file": rel(out_dir / f"{stem}.stderr.txt"),
           "session_id": parsed.get("session_id"), "num_turns": parsed.get("num_turns"), "cmd": claude_cmd()}
    LOG.write(rec)
    rec["_text"] = text
    rec["_stem"] = stem
    return rec


def call_with_backoff(prompt: str, out_dir: Path, stem: str, meta: dict, sleep_s: float = 4.0) -> dict:
    for w in [*BACKOFF, None]:
        rec = call_claude(prompt, out_dir, stem, meta)
        if not rec["rate_limited"] and not (rec["is_error"] and not rec["_text"]):
            if rec["models_reported"] and MODEL not in rec["models_reported"]:
                LOG.stop.set()
                raise ModelMismatch(f"requested {MODEL}, served {rec['models_reported']} (call {rec['call']})")
            time.sleep(sleep_s)
            return rec
        if w is None:
            break
        print(f"  [{now()}] rate/usage limit or empty error on {stem}; backing off {w}s", flush=True)
        time.sleep(w)
    LOG.stop.set()
    raise UsageLimitStop(f"usage limit persists after backoff ({stem})")


# ---------------------------------------------------------------------------- critic
_CRITIC: dict = {}
_CRITIC_LOCK = threading.Lock()


def critic_tapes():
    with _CRITIC_LOCK:
        if "tapes" not in _CRITIC:
            from v2.engine import V2MarketConfig
            from v2.tape import make_tape

            c = yaml.safe_load((ROOT / "v2" / "experiments" / "critic.yaml").read_text())
            cfg = V2MarketConfig(**(c.get("market") or {}))
            _CRITIC.update(cfg=cfg, conf=c, tapes=[make_tape(cfg, c["tape_seed0"] + i, c["steps"])
                                                   for i in range(c["n_tapes"])])
        return _CRITIC


def critic_profile(key: str, src: str) -> dict:
    """Behavior of one bot on the critic tapes: bins (concatenated), activity fraction, guards."""
    from v2.evalpool import replay_one

    ct = critic_tapes()
    pa = np.stack([replay_one(key, src, t, ct["cfg"])[0] for t in ct["tapes"]])[:, :, None]
    pb = np.stack([replay_one(key, src, t, ct["cfg"], "#B")[0] for t in ct["tapes"]])[:, :, None]
    beh = M.behavior(pa, ct["conf"]["bin_size"])
    sa = M.self_agreement(beh, M.behavior(pb, ct["conf"]["bin_size"]))
    idle = M.idle_mask(beh, sa)
    return {"x": np.vstack(beh)[:, 0], "activity": float(M.trade_steps(pa).mean() / ct["conf"]["steps"]),
            "reason": idle["reason"][0], "self_agreement": idle["self_agreement"][0],
            "clock_agreement": idle["clock_agreement"][0]}


def critic_check(prof: dict, accepted: list[tuple[str, dict]], crit: dict) -> dict:
    corrs = []
    for sid, other in accepted:
        a, b = prof["x"], other["x"]
        if a.std() > 0 and b.std() > 0:
            corrs.append((abs(float(np.corrcoef(a, b)[0, 1])), sid, other.get("summary", "")))
    mc = max(corrs) if corrs else (0.0, None, "")
    fb, pen = [], 0.0
    if prof["reason"] in ("zero_variance",):
        fb.append("- It never changed its position on the test market. It must trade actively.")
        pen += 2
    if prof["reason"] == "noise":
        fb.append("- Its trading is driven mostly by random numbers rather than by market data: two runs on the same "
                  "market with different random seeds traded very differently. Base decisions on market data.")
        pen += 1
    if prof["reason"] == "clock":
        fb.append("- Its trading follows the step counter (it trades the same way at the same steps on different "
                  "markets) rather than reacting to market data.")
        pen += 1
    if prof["activity"] < crit["min_activity"]:
        fb.append(f"- It changed its position in only {100 * prof['activity']:.0f}% of steps; it must trade more "
                  f"actively (change its position in at least {100 * crit['min_activity']:.0f}% of steps).")
        pen += (crit["min_activity"] - prof["activity"]) / crit["min_activity"]
    if mc[0] > crit["max_corr"]:
        fb.append(f"- Its trades are highly similar (correlation {mc[0]:.2f}) to a strategy already in this market, "
                  f"described as: \"{mc[2]}\". Make it react to different information or on a different timescale.")
        pen += mc[0] - crit["max_corr"]
    return {"penalty": round(pen, 6), "feedback": "\n".join(fb), "max_corr": mc[0], "max_corr_with": mc[1],
            "activity": prof["activity"], "reason": prof["reason"]}


# ---------------------------------------------------------------------------- batches
def batch_paths(phase: str, pool: str) -> tuple[Path, Path]:
    return RAW / phase / pool, BOTS / phase / pool


class Batch:
    def __init__(self, recipe: Recipe, phase: str, pool: str, n_slots: int) -> None:
        self.recipe, self.phase, self.pool, self.n = recipe, phase, pool, n_slots
        # recipe seed phase (PREREGISTRATION_v2.md): crc32(id:search), crc32(id:final) for W, crc32(id:final2) for the
        # replication pool W2 (DV2: added after the lock; the pre-registration specifies it, the code lacked it)
        self.seed_phase = "final2" if phase == "final" and pool == "W2" else phase
        self.raw, self.bots = batch_paths(phase, pool)
        self.raw.mkdir(parents=True, exist_ok=True)
        self.status_file = self.raw / "status.json"
        self.lock = threading.Lock()
        self.profiles: dict[str, dict] = {}
        self.st = json.loads(self.status_file.read_text()) if self.status_file.exists() else {
            "recipe": recipe.id, "phase": phase, "pool": pool, "n_slots": n_slots, "slots": {}}
        assert self.st["recipe"] == recipe.id and self.st["n_slots"] == n_slots

    def slot_id(self, k: int) -> str:
        return f"{self.pool}{k + 1:02d}" if self.phase == "final" else f"{self.pool}_s{k + 1:02d}"

    def save(self) -> None:
        with self.lock:
            self.status_file.write_text(json.dumps(self.st, indent=1, sort_keys=True) + "\n")

    def done(self, k: int) -> bool:
        return bool(self.st["slots"].get(self.slot_id(k), {}).get("final"))

    def worst_case_remaining(self) -> int:
        return sum(self.recipe.max_calls_per_slot for k in range(self.n) if not self.done(k))

    def earlier(self, k: int) -> list[str]:
        out = []
        for j in range(k):
            e = self.st["slots"].get(self.slot_id(j), {})
            if e.get("valid"):
                out.append(e["summary"])
        return out

    def accepted_profiles(self, k: int) -> list[tuple[str, dict]]:
        out = []
        for j in range(k):
            sid = self.slot_id(j)
            e = self.st["slots"].get(sid, {})
            if e.get("valid"):
                if sid not in self.profiles:
                    self.profiles[sid] = in_proc(critic_profile, f"{self.pool}/{sid}", (Path(e["bot_file"]) if Path(e["bot_file"]).is_absolute() else ROOT / e["bot_file"]).read_text())
                prof = dict(self.profiles[sid], summary=e["summary"])
                out.append((sid, prof))
        return out

    def attempt(self, prompt: str, stem: str, meta: dict) -> dict:
        rec = call_with_backoff(prompt, self.raw, stem, meta)
        code = extract_code(rec["_text"])
        cf = None
        if code is not None:
            cf = self.raw / f"{rec['_stem']}.code.py"
            cf.write_bytes(code.encode())
        ok, err = in_proc(_validate_job, code)
        return {"call": rec["call"], "kind": meta["kind"], "code_file": rel(cf) if cf else None,
                "valid": ok, "error": err, "models_reported": rec["models_reported"], "_code": code}

    def checkpoint(self, sid: str, entry: dict) -> None:
        """Save a slot's attempts so far (not final), so a stop never loses a genuine attempt (DV3)."""
        snap = {**entry, "attempts": [{x: v for x, v in a.items() if x != "_code"} for a in entry["attempts"]],
                "final": False}
        with self.lock:
            self.st["slots"][sid] = snap
        self.save()

    def run_slot(self, k: int) -> None:
        sid = self.slot_id(k)
        if self.done(k):
            return
        earlier = self.earlier(k) if "{earlier}" in self.recipe.template else None
        prompt, assign = build_prompt(self.recipe, self.seed_phase, k, earlier)
        base = {"phase": self.phase, "recipe": self.recipe.id, "pool": self.pool, "slot": sid}
        entry = {"slot": k, "assignment": assign, "attempts": [], "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()}
        prior = self.st["slots"].get(sid)  # resume a slot whose usage-limit attempts were discarded (repair-limits)
        if prior and not prior.get("final"):
            entry["attempts"] = [a for a in prior["attempts"] if a["kind"] in ("first", "retry", "revision")]
            # A genuine attempt must be continued with the same prompt. If only limit replies were discarded, the slot
            # starts fresh with the current prompt (a sequential recipe's list of earlier bots may have grown since).
            assert not entry["attempts"] or prior["prompt_sha256"] == entry["prompt_sha256"], f"{sid}: prompt changed"
            entry["discarded_usage_limit_attempts"] = prior.get("discarded_usage_limit_attempts", [])
            for a in entry["attempts"]:
                a["_code"] = (ROOT / a["code_file"]).read_text() if a.get("code_file") else None
        chosen = None
        gen_att = [a for a in entry["attempts"] if a["kind"] in ("first", "retry")]
        prior_rev = next((a for a in entry["attempts"] if a["kind"] == "revision"), None)
        for a in gen_att:  # resumed: an earlier valid first/retry attempt is the chosen one
            if a["valid"]:
                chosen = a
                break
        for att in (1, 2):
            if chosen is not None or att <= len(gen_att):
                continue
            if att == 1:
                p, kind = prompt, "first"
            else:
                prev = gen_att[-1]
                p = (SHARED / "retry.txt").read_text().format(original_prompt=prompt.strip(), error=prev["error"],
                                                               code=prev.get("_code") or "(no code block found)").strip() + "\n"
                kind = "retry"
            a = self.attempt(p, f"{sid}_a{att}", {**base, "attempt": att, "kind": kind})
            entry["attempts"].append(a)
            gen_att.append(a)
            self.checkpoint(sid, entry)
            print(f"  [{now()}] {self.pool}/{sid} attempt {att}: {'VALID' if a['valid'] else 'invalid: ' + a['error'][:100]}",
                  flush=True)
            if a["valid"]:
                chosen = a
                break
        crit = self.recipe.params.get("critic")
        if chosen is not None and crit:
            accepted = self.accepted_profiles(k)
            prof = in_proc(critic_profile, f"{self.pool}/{sid}", chosen["_code"])
            chk = critic_check(prof, accepted, crit)
            entry["critic"] = [{"attempt": chosen["kind"], **{x: chk[x] for x in chk if x != "feedback"},
                                "feedback": chk["feedback"]}]
            if chk["feedback"] and int(crit.get("revisions", 0)) >= 1:
                p = (SHARED / "revision.txt").read_text().format(original_prompt=prompt.strip(), feedback=chk["feedback"],
                                                                  code=chosen["_code"]).strip() + "\n"
                if prior_rev is not None:  # resumed after the revision call returned: reuse it, never redraw
                    r = prior_rev
                else:
                    r = self.attempt(p, f"{sid}_rev1", {**base, "attempt": len(entry["attempts"]) + 1,
                                                         "kind": "revision"})
                    entry["attempts"].append(r)
                    self.checkpoint(sid, entry)
                if r["valid"]:
                    prof2 = in_proc(critic_profile, f"{self.pool}/{sid}", r["_code"])
                    chk2 = critic_check(prof2, accepted, crit)
                    entry["critic"].append({"attempt": "revision", **{x: chk2[x] for x in chk2 if x != "feedback"},
                                            "feedback": chk2["feedback"]})
                    if chk2["penalty"] < chk["penalty"]:
                        chosen = r
                        prof = prof2
                print(f"  [{now()}] {self.pool}/{sid} revision: valid={r['valid']} chosen={chosen is r}", flush=True)
        if chosen is not None and crit:
            self.profiles[sid] = prof
        for a in entry["attempts"]:
            a.pop("_code", None)
        if chosen is not None:
            self.bots.mkdir(parents=True, exist_ok=True)
            cfp = Path(chosen["code_file"])
            code = (cfp if cfp.is_absolute() else ROOT / cfp).read_bytes()
            (self.bots / f"{sid}.py").write_bytes(code)
            entry.update(final=True, valid=True, bot_file=rel(self.bots / f"{sid}.py"),
                         chosen_call=chosen["call"], summary=summary_line(code.decode()))
        else:
            entry.update(final=True, valid=False)
        with self.lock:
            self.st["slots"][sid] = entry
        self.save()

    def run_sequential(self) -> None:
        for k in range(self.n):
            self.run_slot(k)


def run(phase: str, recipe_ids: list[str], pool: str | None, n_slots: int, workers: int) -> int:
    global LOG, PROC
    LOG = CallLog()
    PROC = ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"))
    batches = [Batch(load_recipe(r), phase, pool or r, n_slots) for r in recipe_ids]
    cap_left = max_calls() - LOG.used
    search_left = SEARCH_MAX_CALLS - LOG.used_search if phase == "search" else 10**9
    budget = min(cap_left, search_left)
    started = []
    for b in batches:
        w = b.worst_case_remaining()
        if w <= budget:
            budget -= w
            started.append(b)
        else:
            print(f"[{now()}] NOT STARTED {b.pool}: worst case {w} calls > remaining budget {budget}", flush=True)
    print(f"[{now()}] {phase}: {len(started)} batches; calls used {LOG.used}/{max_calls()} "
          f"(search {LOG.used_search}/{SEARCH_MAX_CALLS})", flush=True)
    tasks = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for b in started:
            if b.recipe.sequential:
                tasks.append(ex.submit(b.run_sequential))
            else:
                tasks += [ex.submit(b.run_slot, k) for k in range(b.n)]
        code = 0
        for f in as_completed(tasks):
            try:
                f.result()
            except UsageLimitStop as e:
                print(f"[{now()}] STOP (usage limit): {e}. State saved; resume with the same command.", flush=True)
                code = 3
            except ModelMismatch as e:
                print(f"[{now()}] STOP (model mismatch): {e}", flush=True)
                code = 4
    PROC.shutdown()
    print(f"[{now()}] done; calls used {LOG.used}/{max_calls()} (search {LOG.used_search}/{SEARCH_MAX_CALLS})",
          flush=True)
    return code


def limit_calls() -> set[int]:
    """Calls whose reply was a usage/rate limit (judged from the saved raw JSON)."""
    out = set()
    if not CALLS.exists():
        return out
    for line in CALLS.read_text().splitlines():
        r = json.loads(line)
        try:
            parsed = json.loads((ROOT / r["stdout_file"]).read_text())
        except (json.JSONDecodeError, OSError):
            parsed = {}
        if r.get("is_error") and is_limit_reply(parsed, parsed.get("result", ""), ""):
            out.add(r["call"])
    return out


def repair_limits() -> None:
    """Discard attempts whose reply was a usage limit (no model ran) and reopen those slots for regeneration.
    The calls stay in calls.jsonl and count toward the caps; the list is written to usage_limit_calls.json."""
    bad = limit_calls()
    (RAW / "usage_limit_calls.json").write_text(json.dumps(sorted(bad)) + "\n")
    for sf in sorted(RAW.glob("*/*/status.json")):
        st = json.loads(sf.read_text())
        changed = 0
        for e in st["slots"].values():
            drop = [a for a in e["attempts"] if a["call"] in bad]
            if not drop:
                continue
            assert not any(a["valid"] for a in drop)
            e["discarded_usage_limit_attempts"] = e.get("discarded_usage_limit_attempts", []) + drop
            e["attempts"] = [a for a in e["attempts"] if a["call"] not in bad]
            for k in ("final", "valid", "bot_file", "chosen_call", "summary", "critic"):
                e.pop(k, None)
            changed += 1
        if changed:
            sf.write_text(json.dumps(st, indent=1, sort_keys=True) + "\n")
            print(f"{sf.parent.name}: reopened {changed} slots")
    print(f"usage-limit calls: {len(bad)}")


def status() -> None:
    for sf in sorted(RAW.glob("*/*/status.json")):
        st = json.loads(sf.read_text())
        sl = st["slots"].values()
        print(f"{st['phase']}/{st['pool']} ({st['recipe']}): final {sum(bool(e.get('final')) for e in sl)}/{st['n_slots']}"
              f" valid {sum(bool(e.get('valid')) for e in sl)}")
    log = CallLog()
    print(f"calls used {log.used} of {max_calls()} (search {log.used_search} of {SEARCH_MAX_CALLS})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "status", "repair-limits"])
    ap.add_argument("--phase", choices=["search", "final"], default="search")
    ap.add_argument("--recipes", nargs="*", default=[])
    ap.add_argument("--pool")
    ap.add_argument("--slots", type=int, default=16)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    if a.cmd == "status":
        status()
        return
    if a.cmd == "repair-limits":
        repair_limits()
        return
    if a.phase == "final" and (len(a.recipes) != 1 or not a.pool):
        raise SystemExit("final: exactly one recipe and --pool")
    raise SystemExit(run(a.phase, a.recipes, a.pool, a.slots, a.workers))


if __name__ == "__main__":
    main()
