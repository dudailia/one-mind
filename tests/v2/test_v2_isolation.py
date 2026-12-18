"""Held-out isolation (PREREGISTRATION_v2.md): seed sets are disjoint, and only the final evaluation reads heldout.yaml."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
EXP = ROOT / "v2" / "experiments"
# The only v2 code allowed to mention the held-out configuration.
ALLOWED = {"v2/scripts/final_eval.py", "v2/scripts/final_closed_loop.py",
           # reporter: reads only v2/results/final*/ outputs after they exist (never heldout.yaml or tapes)
           "v2/scripts/aggregate_v2.py",
           # exploratory, written and run after the primary results were committed
           "v2/scripts/final_explore_search.py",
           # DV3 sensitivity pool X13, declared in DEVIATIONS_v2.md before generation
           "v2/scripts/final_x13.py",
           # exploratory noise baseline, written and run after the primary results were committed
           "v2/scripts/noise_baseline.py"}


def _seeds(start: int, n: int) -> set[int]:
    return set(range(start, start + n))


def test_seed_sets_disjoint_and_new():
    s = yaml.safe_load((EXP / "search.yaml").read_text())
    c = yaml.safe_load((EXP / "critic.yaml").read_text())
    h = yaml.safe_load((EXP / "heldout.yaml").read_text())
    search = _seeds(s["tape_seed0"], s["n_tapes"])
    critic = _seeds(c["tape_seed0"], c["n_tapes"])
    held = _seeds(h["open_loop"]["tape_seed0"], h["open_loop"]["n_tapes"])
    held_cl = _seeds(h["closed_loop"]["seed0"], h["closed_loop"]["n_seeds"])
    v1 = _seeds(1000, 30) | _seeds(5000, 50)  # v1 E1 tapes and E2 seeds
    sets = [search, critic, held, held_cl, v1]
    for i, a in enumerate(sets):
        for b in sets[i + 1:]:
            assert not (a & b)


# seed numbers as whole integers only (not digits inside a decimal such as 33.9544; "9000." at a sentence end matches)
HELD_RE = __import__("re").compile(r"held[\s_\-]?out|(?<![\d.])9[05]\d\d(?!\d|\.\d)", __import__("re").I)
# Prose documents may describe the held-out design; recipes, templates, code and search outputs may not mention it.
DOC_OK = {"v2/PREREGISTRATION_v2.md", "v2/README.md", "v2/DEVIATIONS_v2.md"}


def test_only_final_eval_reads_heldout():
    offenders = []
    for f in (ROOT / "v2").rglob("*"):
        if not f.is_file() or f.suffix not in (".py", ".txt", ".yaml", ".yml", ".sh", ".md", ".json"):
            continue
        rel = str(f.relative_to(ROOT))
        if f.name == "heldout.yaml" or rel in ALLOWED or rel in DOC_OK:
            continue
        if rel == "v2/results/aggregate/tables_v2.md":  # the reporter's output (reads final outputs only)
            continue
        if rel.startswith(("v2/generation/raw", "v2/bots", "v2/results/final", "v2/results/noise-baseline", "v2/docs",
                           "v2/site")):
            continue
        if HELD_RE.search(f.read_text(errors="ignore")):
            offenders.append(rel)
    assert offenders == []
