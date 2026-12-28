# Review: part 3 (exploratory replication, claude-opus-5-6)

Reviewed 2026-12-28 on the working tree over b686806 (evaluator changes, results and copy uncommitted). My numbers come from
my own short scripts, not from `v3/evaluate.py`. No full replay was run; one 5-tape control was run in a scratch folder.

**Verdict: pass with fixes.** The headline numbers hold and the pipeline is even-handed. Two claims in the copy are wrong or
unsupported (findings 1 and 2) and should be changed on all three surfaces before publishing.

## Major

### 1. "Largely the same trader" is contradicted by the project's own numbers
- `site/src/v3.ts:158-160`: "A bot from one model is about as close to the other model's bots as to its own: the two models
  largely write the same trader."
- `README.md:123`: "**It is largely the same trader.**"
- `docs/linkedin_part3.md:15`: "Is it a new habit? Mostly not. A 5.6 bot correlates with a 5.5 bot at 0.48. Two 5.5 bots: 0.49."

Evidence, from `results/e1-fix` and `results/e1-opus56` positions:
- Mean correlation: within Opus 5.6 0.667, within Opus 5.5 0.490, between 0.482. The sentence is true for a 5.5 bot
  (22 of 40 are closer to their own pool) and false for a 5.6 bot: **39 of 40** are closer to their own pool, by 0.18 on average.
- The relabeling test the page cites (p = 0.0001) is a test of whether the two groups are interchangeable. It rejects that.
- Merged stacks (new+old): 35+15, 3+12, 0+10, 2+1, 0+1, 0+1. Only 15 of 40 old bots are in the main new stack, and 12 old
  bots share a stack with no new bot.
- The LinkedIn text leaves out the 0.67, the one number that weakens its point.
- The site picks the sentence with thresholds (0.8 and 0.4 of the *lower* within-model value) that are not in the declaration.
  Using the lower value hides the asymmetry.

Replacements:
- README: "**Same family, narrower.** An Opus 5.6 bot correlates at 0.48 on average with Opus 5.5's bots, as much as those do
  with each other (0.49), but at 0.67 with its own model's bots."
- LinkedIn: "Is it a new habit? Partly. A 5.6 bot correlates with a 5.5 bot at 0.48, as two 5.5 bots do (0.49). Two 5.6 bots: 0.67."
- Site: "Opus 5.6's bots sit as close to Opus 5.5's as those sit to each other, but closer still to one another: the same family
  of trader, written with less variety." Drop the thresholds, or compare `between` with each within value separately.

### 2. "They read the same prices and do the same thing" is not shown by the price-response measure
- `docs/linkedin_part3.md:13`: "They aren't noise. All 40 react to price moves ... They read the same prices and do the same thing."
- `site/src/v3.ts:205`: "So their likeness is not idleness or chance: they read the same prices and do the same thing."
- `README.md:125`: "**It is not noise.** All 40 react detectably to price moves"

98.9% of N56's volume is passive fills. A resting quote is filled *by* the flow that moves the price, so its position change
correlates with returns without any reaction. The baseline Z uses market orders only, so it does not contain this effect.
Control: signal-free quoters, v2 engine and `price_response`, first 5 held-out tapes, 10 shares a side:

| quoter | previous move | same bin |
|---|---|---|
| joins best bid and ask, no signal | 0.024 | 0.536 |
| same, plus a crude inventory skew, no price-change signal | 0.260 | 0.448 |
| N56 median (same 5 tapes) | 0.343 | 0.320 |
| N median (same 5 tapes) | 0.178 | 0.189 |

"Detectable" takes the largest of three correlations, so the quoter with no signal passes too. The saved numbers are right and
the bots are not random; the causal reading is what fails. This is a small check of mine, not a saved run: do not quote its numbers.

Replacements:
- LinkedIn: "They aren't random. All 40 bots' trades line up with price moves, about twice as strongly as the older model's. Part
  of that comes with being a market maker: price moves fill your quotes."
- Site: "So their likeness is not idleness or chance. Nearly all their volume is resting quotes that others trade against, so
  part of this link is mechanical: the moves that shift the price also fill the quotes."
- README: "**It is not random trading.** All 40 bots' position changes are detectably linked to price moves, about twice as
  strongly as Opus 5.5's; for passive quoters part of that link is mechanical."

## Minor

3. **README omits the declared persona answer.** The declaration says the rule "is applied to P56 and reported next to it".
   `README.md:126` gives only "no clear change". Add: "By the same rule the persona bots are not one mind (no)". A careful reader
   also needs: v1's persona pool would read *mixed* (above C by count; weighted 5.4 against 6.7, interval of the difference
   [-1.66, -1.16]), so the move from mixed to no is not evidence of change (relabeling p = 0.77 and 0.43).
4. **"They match the classic designs"** (`README.md:126`) and "level with" (LinkedIn). The difference is +0.02 [-0.22, 0.24] over
   tapes, bots held fixed. The ceilings differ: 9.8 for P56, 24.3 for C. Prefer "about the same as the classic designs (6.8 and 6.7)".
5. **Two v1 facts in the declaration have no record.** `v3/DECLARATION.md:58-60` says v1 used CLI 2.1.348 and effort `high` "in
   both". v1's `calls.jsonl` has no CLI version or effort field, and 2.1.348 first appears in the repository in 6b85677. It is
   repeated at `README.md:127` and in `site/src/v3.ts`. Cite the source or say "recorded from memory / not logged in v1". It
   matters: the first plain call used 5,041 thinking tokens in v1 and 1,565 here; median output was 8,647 and 6,171 tokens.
6. **Deviation 1 is accurate but incomplete.** The first scoring's `summary.json` was replaced, not kept; say so. The wrong
   22/10/4/2/1/1 stacks were already in the stand-in run (`v3/results/_standin`, 07:48:32 UTC, 9 seconds before the first call),
   so the mismatch was visible before generation. I confirmed that N56 is 39 + 1 both ways and that the diff touches only stacks
   and the added bin check.
7. **Provenance.** `summary.json` records `git_head` b686806, but `stacks_v1` and `bins_check` are not in that commit, and there
   is no dirty flag. Commit the evaluator, then rescore, or note it in the deviations.
8. **"Market makers that manage inventory"** (LinkedIn line 11) has no saved result behind it. The passive share (98.9%) supports
   "market makers"; all 40 files contain "inventory" by my grep. Save a keyword run as v1 did (`results/code-keywords`).
9. **Not disclosed:** 7 of 40 plain bots needed the retry (v1: 1 of 40), all for `global`/`nonlocal`. The site gives the total of
   eight; README gives none. P56/P10 was disabled by a sandbox violation on tape 1027; it never trades and was excluded anyway.
10. **`PROGRESS.md:12` still says "in progress".** `v3/check_copy.py` checks that numbers exist in a table, not what they are
    said to mean, so it passes finding 1.

## What I verified
| check | result |
|---|---|
| Count N_eff, weighted N_eff (own code) | N 3.6292, 3.5658; N56 2.1222, 2.1043; P 27.8512, 5.3545; P56 30.8178, 6.7723; C 14.5934, 6.7498. All match the tables |
| Same tapes | `e1_mids.npy` equal and `e1_tapes.json` identical between `e1-fix` and `e1-opus56`; same steps, bins and market config |
| Unequal treatment of pools | none found; no timeouts or clipped orders in N, P, N56 or P56 |
| Prompts | 80 of 80 first-attempt prompts byte-identical to v1's saved prompt files |
| Model | 88 of 88 raw outputs list only `claude-opus-5-6` |
| Bots | 80 of 80 byte-identical to a code block in the raw output; working tree clean for `v3/bots` and `v3/generation` |
| Cap | 88 of 100, numbered 1-88 |
| Order of events (UTC) | declaration 07:46:33, first call 07:48:41, last call 08:03:45, bots committed 08:04:29, E1 08:06:13, score 08:11:02 |
| Reading rules | "yes/no/mixed" and "less diverse/no clear change" in code match the declaration; the relabeling test uses 10,000 draws, seed 56, two-sided |
| Tests | `tests/v3`: 14 passed |

Not verifiable: that the declaration was pushed (not only committed) before the first call; the first scoring's output.
Not checked: the rendered site page, and the bootstrap intervals by independent code.

## Acceptance checklist (`PLAN.md` has no part 3 phase; taken from the declaration)
- Declared and committed before generation: met
- Same prompts, tapes and measures as v1: met
- Model checked on every output, cap respected, no bot edited or dropped: met
- Saved v1/v2 numbers reproduced before new ones reported: met (within 1e-9)
- Rule applied to P56 and reported next to N56: met on the site, not met in README
- Harness differences stated: met, but the v1 values are not traceable
- Public copy supported by the data: not met until findings 1 and 2 are fixed
