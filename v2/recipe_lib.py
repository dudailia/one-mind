"""Generation recipes (PREREGISTRATION_v2.md, "Search"): the shared builder that turns a recipe folder
(`v2/recipes/<id>/recipe.yaml` + `template.txt`) into prompts.

A recipe is a deterministic function of (slot index, recipe seed, and for sequential recipes the earlier bots of the same
batch). Recipe seed = crc32("<id>:search") for search batches and crc32("<id>:final") for the final pool.

recipe.yaml `params` (all optional):
  persona:    none | card | oneline   persona card from generation/personas.yaml (v1's 40 archetypes), assigned by slot
  family:     true                    a strategy family from _shared/taxonomy.yaml, assigned by slot
  channel:    true                    an observation channel from _shared/channels.yaml, assigned by slot
  horizon:    true                    a holding-period bucket from _shared/horizons.yaml, assigned by slot
  direction:  true                    "follow" or "fade" its signal, assigned by slot
  sequential: true                    {earlier} lists the one-line summaries of the batch's earlier valid bots
  critic:     {max_corr: float, min_activity: float, revisions: 1}
              after a valid bot, replay it on the critic tapes; if it is too correlated with an earlier accepted bot of
              the batch, too inactive, noise-driven or clock-driven, ask once for a revision (see v2/gen.py)
Assignment by slot: each list is shuffled once with its own stream from the recipe seed, and slot k (0-based) takes
element k mod len(list), so the first len(list) slots get distinct elements.
Template placeholders: {interface} {activity} {persona} {family} {channel} {horizon} {direction} {earlier}.
{activity} is the fixed sentence in _shared/activity.txt.
Content rule (PREREGISTRATION_v2.md, M4): outside placeholders a template contains no digits, no code and no code
fences, so a recipe cannot spell out parameter values or code; strategy content enters only through the shared lists,
committed before round 1 (`lint_template`).
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
RECIPES = ROOT / "v2" / "recipes"
SHARED = RECIPES / "_shared"
PERSONA_FIELDS = ["archetype", "era", "venue", "horizon", "risk_appetite", "beliefs", "voice"]
LISTS = ("persona", "family", "channel", "horizon", "direction")


def recipe_seed(recipe_id: str, phase: str) -> int:
    return zlib.crc32(f"{recipe_id}:{phase}".encode())


@dataclass
class Recipe:
    id: str
    template: str
    params: dict
    meta: dict = field(default_factory=dict)

    @property
    def sequential(self) -> bool:
        return bool(self.params.get("sequential")) or bool(self.params.get("critic"))

    @property
    def max_calls_per_slot(self) -> int:
        return 2 + int((self.params.get("critic") or {}).get("revisions", 0))


def load_recipe(recipe_id: str) -> Recipe:
    d = RECIPES / recipe_id
    meta = yaml.safe_load((d / "recipe.yaml").read_text())
    assert meta["id"] == recipe_id, f"{d}: id mismatch"
    return Recipe(recipe_id, (d / "template.txt").read_text(), meta.get("params") or {}, meta)


def list_recipes() -> list[str]:
    return sorted(p.name for p in RECIPES.iterdir() if p.is_dir() and not p.name.startswith("_")
                  and (p / "recipe.yaml").exists())


def _items(kind: str) -> list[dict]:
    if kind == "persona":
        return yaml.safe_load((ROOT / "generation" / "personas.yaml").read_text())
    if kind == "direction":
        return [{"id": "follow", "text": "follow its signal (trade in the direction the signal points)"},
                {"id": "fade", "text": "fade its signal (trade against the direction the signal points)"}]
    return yaml.safe_load((SHARED / {"family": "taxonomy", "channel": "channels", "horizon": "horizons"}[kind]
                           ).with_suffix(".yaml").read_text())


def assignment(recipe: Recipe, phase: str, slot: int) -> dict:
    """The list elements assigned to a slot (0-based), as {kind: item}."""
    ss = np.random.SeedSequence(recipe_seed(recipe.id, phase))
    streams = dict(zip(LISTS, ss.spawn(len(LISTS)), strict=True))
    out = {}
    for kind in LISTS:
        p = recipe.params.get(kind)
        if not p or p == "none":
            continue
        items = _items(kind)
        perm = np.random.default_rng(streams[kind]).permutation(len(items))
        out[kind] = items[int(perm[slot % len(items)])]
    return out


def persona_text(p: dict, style: str) -> str:
    if style == "oneline":
        return f"{p['archetype']} ({p['era']}, {p['venue']})"
    return "\n".join(f"  {k.replace('_', ' ')}: {p[k]}" for k in PERSONA_FIELDS)


def interface() -> str:
    return (SHARED / "interface.txt").read_text().strip()


def build_prompt(recipe: Recipe, phase: str, slot: int, earlier: list[str] | None = None) -> tuple[str, dict]:
    """(prompt, assignment ids) for one slot. `earlier` = summaries of the batch's earlier valid bots (sequential)."""
    a = assignment(recipe, phase, slot)
    fields = {"interface": interface(), "activity": (SHARED / "activity.txt").read_text().strip()}
    if "persona" in a:
        fields["persona"] = persona_text(a["persona"], recipe.params["persona"])
    for kind in ("family", "channel", "horizon", "direction"):
        if kind in a:
            fields[kind] = a[kind]["text"]
    if "{earlier}" in recipe.template:
        lines = [f"{i + 1}. {s}" for i, s in enumerate(earlier or [])]
        fields["earlier"] = "\n".join(lines) if lines else "(none yet: yours is the first strategy in this market)"
    prompt = recipe.template.format(**fields).strip() + "\n"
    return prompt, {k: v["id"] for k, v in a.items()}


PLACEHOLDERS = ("interface", "activity", "persona", "family", "channel", "horizon", "direction", "earlier")


def lint_template(recipe: Recipe) -> list[str]:
    """Problems with a recipe's template and params (empty list = OK)."""
    import re

    t = recipe.template
    probs = []
    if "{interface}" not in t:
        probs.append("missing {interface}")
    for ph in re.findall(r"\{(\w+)\}", t):
        if ph not in PLACEHOLDERS:
            probs.append(f"unknown placeholder {{{ph}}}")
    bare = re.sub(r"\{\w+\}", "", t)
    if re.search(r"\d", bare):
        probs.append("digits outside placeholders")
    if "```" in bare or re.search(r"\b(def|class|import|return)\b", bare):
        probs.append("code in template")
    for kind in ("family", "channel", "horizon", "direction", "persona"):
        if recipe.params.get(kind) and recipe.params[kind] != "none" and f"{{{kind}}}" not in t:
            probs.append(f"param {kind} set but {{{kind}}} not in template")
        if f"{{{kind}}}" in t and (not recipe.params.get(kind) or recipe.params[kind] == "none"):
            probs.append(f"{{{kind}}} in template but param {kind} not set")
    if "{earlier}" in t and not recipe.params.get("sequential"):
        probs.append("{earlier} requires sequential: true")
    allowed = {"persona", "family", "channel", "horizon", "direction", "sequential", "critic"}
    probs += [f"unknown param {k}" for k in recipe.params if k not in allowed]
    return probs


def summary_line(code: str | None) -> str:
    """The bot's own one-line summary (first `# Strategy:` comment), or a placeholder."""
    for line in (code or "").splitlines()[:5]:
        s = line.strip()
        if s.lower().startswith("# strategy:"):
            return s.split(":", 1)[1].strip()[:240] or "(empty summary)"
    return "(no summary line)"
