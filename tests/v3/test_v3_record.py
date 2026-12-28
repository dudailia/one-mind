"""The committed part 3 record: calls, model names, bots as written, and the declared reading rules on the saved numbers."""

import hashlib
import json
from pathlib import Path

import numpy as np

from v3 import evaluate as E

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "v3" / "generation" / "raw"
CALLS = [json.loads(x) for x in (RAW / "calls.jsonl").read_text().splitlines()]
STATUS = json.loads((RAW / "status.json").read_text())
S = json.loads((ROOT / "v3" / "results" / "opus56" / "summary.json").read_text())


def test_calls_within_cap_and_all_from_the_declared_model():
    assert [c["call"] for c in sorted(CALLS, key=lambda c: c["call"])] == list(range(1, len(CALLS) + 1))
    assert len(CALLS) <= 100
    for c in CALLS:
        assert c["models_reported"] == ["claude-opus-5-6"]
        assert list(json.loads((ROOT / c["stdout_file"]).read_text())["modelUsage"]) == ["claude-opus-5-6"]


def test_first_attempt_prompts_are_v1s():
    v1 = {(c["pool"], c["bot_id"]): c["prompt_sha256"] for c in
          map(json.loads, (ROOT / "generation" / "raw" / "calls.jsonl").read_text().splitlines()) if c["attempt"] == 1}
    first = [c for c in CALLS if c["attempt"] == 1]
    assert len(first) == 80
    for c in first:
        assert hashlib.sha256((ROOT / c["prompt_file"]).read_bytes()).hexdigest() == v1[(c["pool"][0], c["bot_id"])]


def test_bots_are_byte_identical_to_the_raw_output():
    by_call = {c["call"]: c for c in CALLS}
    files = {str(p.relative_to(ROOT)) for p in (ROOT / "v3" / "bots").rglob("*.py")}
    assert files == {e["bot_file"] for e in STATUS.values() if e["valid"]}
    for e in STATUS.values():
        raw = json.loads((ROOT / by_call[e["attempts"][-1]["call"]]["stdout_file"]).read_text())["result"]
        assert (ROOT / e["bot_file"]).read_text().strip() in raw
    assert S["pool_hashes"] == {p: E.pool_hash(p, ROOT / "v3") for p in ("P56", "N56")}


def test_reading_follows_the_declared_rules():
    for p in ("N56", "P56"):
        assert S["reading"]["still_one_mind"][p] == E.answer(S["diffs"], p)
    for k, r in S["relabel"].items():
        for m in ("neff_norm", "neff_w"):
            assert S["reading"]["change"][k][m] == E.change(S["diffs"][k][m], r[m])


def test_rules_give_every_answer():
    def d(a, b):
        return {"X-C": {"neff_norm": {"ci95": a}, "neff_w": {"ci95": b}}}
    assert E.answer(d((-2, -1), (-2, -1)), "X") == "yes"
    assert E.answer(d((-2, 1), (0, 1)), "X") == "no"
    assert E.answer(d((-2, -1), (-1, 1)), "X") == "mixed"
    assert E.change({"ci95": (0.1, 0.2)}, {"p": 0.01}) == "more diverse"
    assert E.change({"ci95": (-0.2, -0.1)}, {"p": 0.01}) == "less diverse"
    assert E.change({"ci95": (0.1, 0.2)}, {"p": 0.2}) == E.change({"ci95": (-0.1, 0.2)}, {"p": 0.01}) == "no clear change"


def test_relabel_test_sees_a_real_difference_and_no_fake_one(monkeypatch):
    monkeypatch.setattr(E, "N_PERM", 300)
    rng = np.random.default_rng(0)

    def pool(common):
        f = rng.normal(size=(2000, 1))
        x = common * f + rng.normal(size=(2000, 12))
        return {"beh": [x[:1000], x[1000:]], "act": np.full((2, 12), 10.0)}

    a, b, c = pool(3.0), pool(0.0), pool(0.0)
    assert E.relabel_test(a, b)["neff_norm"]["p"] < 0.02 and E.relabel_test(a, b)["neff_norm"]["diff"] < 0
    assert E.relabel_test(b, c)["neff_norm"]["p"] > 0.05


def test_site_data_matches_the_summary():
    site = json.loads((ROOT / "site" / "data" / "v3.json").read_text())
    assert site["reading"] == S["reading"] and site["diffs"] == S["diffs"]
    assert all(site["pools"][p]["neff"] == v["neff"] for p, v in S["pools"].items())
