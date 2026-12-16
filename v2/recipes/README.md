# v2 generation recipes

Each recipe folder holds `recipe.yaml` (id, round, parents, kind, description, params) and `template.txt`. The code is
the shared builder `v2/recipe_lib.py` (prompt construction and per-slot assignment) plus `v2/gen.py` (sequential and
critic logic), driven by the params; there is no per-recipe code, so every recipe is reproduced exactly from its folder.

Params the builder supports: `persona: card | oneline`, `family: true` (`_shared/taxonomy.yaml`), `channel: true`
(`_shared/channels.yaml`), `horizon: true` (`_shared/horizons.yaml`), `direction: true` (follow / fade),
`sequential: true` (`{earlier}` = the batch's earlier bots' one-line summaries), `critic: {max_corr, min_activity,
revisions}` (implies sequential). Placeholders: `{interface}` (required), `{activity}`, `{persona}`, `{family}`,
`{channel}`, `{horizon}`, `{direction}`, `{earlier}`.

Content rule: outside placeholders, a template has no digits and no code (checked by `lint_template`); strategy content
enters only through the shared lists, which were committed with the v2 pre-registration lock, before round 1.
The final pool is 40 slots: lists cycle by slot (the first len(list) slots get distinct items), and sequential recipes
list up to 39 earlier bots.
