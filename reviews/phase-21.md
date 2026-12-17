# Skeptic review: Phase 21 (ONE MIND v2, "the diversity engine")

Reviewed at HEAD `1cbaa31` (2026-12-17). Read: `CLAUDE.md`, `PLAN.md` (Phases 14–21), `PROGRESS.md` (v2 section),
`v2/PREREGISTRATION_v2.md` (lock `3fdb76a`), `v2/DEVIATIONS_v2.md`, `reviews/phase-14.md`, `v2/gen.py`,
`v2/recipe_lib.py`, `v2/metrics.py`, `v2/evalpool.py`, `v2/binding.py`, `v2/scripts/*.py`, `tests/v2/*.py`,
`.claude/agents/recipe-designer.md`, all 20 recipes, `v2/results/**` (summaries, manifests, status files, call log),
`v2/results/aggregate/tables_v2.md`, `site/data/v2.json`, `site/data/scanner.json`, `docs/paper_addendum_v2.md`,
`docs/linkedin_part2.md`, `docs/pitch.md` (Part 2), README Part 2. Not reviewed: `site/src` (being edited at the same time).

## What I ran (all read-only; scripts in the session scratchpad)
- `uv run pytest tests/v2 -q`: 34 passed.
- `lint_template` on all 20 recipes: all clean.
- Hash check over every `v2/generation/raw/*/*/status.json`: for all 400 valid slots (320 search, 40 W, 40 W2) the
  bot file is byte-identical to the chosen attempt's `.code.py`, and that file equals a fenced code block in the raw
  `stdout.json`. There are no unreferenced bot files and no failed slots. v1 `bots/P|N|C` are unchanged since the lock
  (`git diff 3fdb76a HEAD -- bots/` is empty).
- `shasum -a 256 -c` on `v2/results/final/MANIFEST.sha256` and `v2/results/search/MANIFEST.sha256`: all OK.
- Replayed W01 and W36 on held-out tape 9007 in memory: byte-identical to `positions_W.npz`.
- Re-ran `aggregate_v2.py`'s functions in memory without writing: `tables_v2.md`, `site/data/v2.json` and
  `site/data/scanner.json` are identical to the committed files, so they are generated and not hand-edited.
- `v2/scripts/check_v2_copy.py`: posts are 1164, 1114 and 1185 characters, and 0 numbers are missing. I spot-checked
  every number in the addendum's sections 2–9 against `tables_v2.md` by hand; all match in value and context, except
  the claims in m4 below.
- Call log audit (`v2/generation/raw/calls.jsonl`): 578 calls. Search 443 (≤ 520), total ≤ 700. 75 usage-limit
  replies (47 + 23 + 5); none is recorded as a validation attempt. Every reply that is not a limit reply reports
  `claude-opus-5-5`. The commit order holds: winner `b927b94` (00:04:40 EST) → first W call 05:04:46 UTC → W commit
  `27d6ed3` → last W2 call 09:55:55 UTC → W2 commit `0125215` (04:57:09 EST = 09:57 UTC) → `final` positions written
  04:59 EST, and `final_summary.json` records `head = 0125215…`.

---

## Findings

### B1 (blocker: undisclosed deviation that changes the winner). `v2/gen.py:362`, `:387`, `:425`
**What is wrong.** A valid model output in the winning recipe's search batch was silently discarded and the slot was
generated again. In round 3, `R17_critic_tight_s08` attempt 1 (call 384, valid code) failed the critic: correlation
0.60 with an earlier bot, see the feedback in `…_s08_rev1_call390.prompt.txt`. Its revision then hit the usage limit
four times (calls 390, 395, 400, 405, all limit replies). `attempt()` raised `UsageLimitStop`. A slot entry is written
to `status.json` only at the end of `run_slot` (line 387), so the genuine first attempt was never recorded. The run
loop nonetheless prints "State saved; resume with the same command" (line 425). On resume, `prior` (line 325) was
`None`, the slot started over, and a **new first attempt** was drawn (call 409, plus its revision 414, which was
chosen). The same thing happened to `R16_critic_structured_s10` (call 385 discarded; 410/417 used). Calls 384 and 385
are the only non-limit calls in `calls.jsonl` that no slot references.

This breaks CLAUDE.md ("one automated retry …, then mark it failed") and the intent of the DV1 resume logic ("a
genuine attempt must be continued"). It is not in `DEVIATIONS_v2.md`. It also gave the winning recipe an extra draw,
right after a critic failure.

**Evidence that it matters.** I put the discarded call-384 bot in slot s08 (the same scoring path as
`score_search.py`, search tapes, two replays):

```
R17_critic_tight       recorded S 0.8443 -> with call 384's bot in s08: 0.7904
R16_critic_structured  recorded S 0.6842 -> with call 385's bot in s10: 0.6708
```
With 0.790, R17 falls below R13 (0.842) and R11 (0.839). The pre-registered path (keep 384, give it a revision) has an
unknown revision outcome. So **it cannot be shown that R17 is the winner under the locked rule.** If the revision had
been invalid or worse, R13 would have won.

What this does *not* do: it does not bias H4/H5. W is a fresh pool scored on held-out tapes, so the held-out test of
R17 is valid as a test of R17. What is unsupported is the claim that R17 is "the winner by the pre-registered rule"
(`winner.json`, addendum §3, README, posts).

Reproducer:
```python
# replay v2/generation/raw/search/R17_critic_tight/R17_critic_tight_s08_a1_call384.code.py on seeds 7000-7019
# (evalpool.replay_pools, salt "#B"), substitute column 7 of v2/results/search/R17_critic_tight/positions.npz
# (pos_a and pos_b), then pool_measures(...,10,16) and M.search_score(neff_w,16,median,1475.45)
```
**Fix.** Add DV3 to `v2/DEVIATIONS_v2.md`: state the bug, both slots, the sensitivity numbers above, and that the
locked rule's winner is undetermined between R17 and R13. Say in the addendum §3 and the README that R17's selection
depended on the redraw. Fix `gen.py` so that each attempt is saved into `status.json` as soon as it returns, and so
that resume continues from saved genuine attempts, with a test (simulate `UsageLimitStop` during a revision). Do not
regenerate anything now; W and W2 are unaffected (their status files reference every non-limit call).

### M1 (major: closed-loop "calmer" leaves out measures that change the reading). `docs/paper_addendum_v2.md:174-183`; `v2/scripts/aggregate_v2.py` (closed-loop table)
**What is wrong.** The addendum says: "the diverse pool's markets were never worse than the classic designs', and
calmer in the variant without the clamp." The commit message for `34f571e` says "W calmer than C". The tables show
only the mean max deviation. But `final-cl/summary.json` and `final-cl-band/summary.json` (also in `site/data/v2.json`)
contain:

| run | pool | max dev | excess over no-shock twin | shock shares filled (of 2000) | recovery steps |
|---|---|---|---|---|---|
| final-cl (locked) | W | 0.0310 | 0.0200 | 1104 | 271 |
| final-cl (locked) | C | 0.0364 | 0.0199 | 1478 | 174 |
| final-cl-band | W | 0.0163 | 0.0056 | 1150 | 365 |
| final-cl-band | C | 0.0240 | 0.0070 | 1568 | 200 |

On the locked engine, the shock-attributable deviation of W and C is identical (0.0200 vs 0.0199). W's lower max
deviation comes from a no-shock market that sits closer to F. In W markets only about 55% of the shock executed
(against 74% for C and 94% for background-only), and W recovered more slowly in both variants. "Never worse" is
contradicted by the recovery times, and "calmer" compares markets that absorbed different amounts of the shock.

**Fix.** Add excess max deviation, shock shares filled and recovery steps to the closed-loop tables in
`aggregate_v2.py`, so they are generated. Rewrite addendum §5's closing sentence along the lines of: "W's markets sat
closer to value before and after the shock, but the shock-attributable deviation was the same as C's on the locked
engine; less of the shock executed in W's markets and they recovered more slowly." Check the site Part 2 copy for
"calmer".

### M2 (major: "measurement was the difference" / "instructions alone did not" is contradicted by the search table). `docs/pitch.md:58`; `docs/linkedin_part2.md:30`, `:51`; `docs/paper_addendum_v2.md:34-35`, `:211`
**What is wrong.**
- The pitch says "Measurement plus feedback produced diversity; instructions alone did not." Recipes with
  instructions only did produce diversity: R12 sequential + horizon 0.716 (same bots on held-out tapes: 0.719), R05
  horizon 0.627 and R06 sequential 0.607, against 0.211 for the plain prompt and 0.262 for random 16-bot C subsets.
- The fresh 16-bot batches of the winning critic recipe scored **0.637 and 0.693** (`final-explore-search`). That is
  no better than R12's non-critic batch.
- The critic did win both paired search comparisons (R11 vs R12 +0.12; R16 vs R19 +0.26, each with a jackknife SE of
  about 0.1 per recipe). That supports "the critic helped in the search". It does not support "measurement was the
  difference".
- Post B leads with "Telling an AI model 'don't write what everyone else writes' made its trading bots less diverse."
  R10 is 0.183 (SE 0.040) against R02 at 0.211 (SE 0.030): a difference of 0.028 with a combined SE of about 0.05,
  which is noise. The two prompts also differ in more than the warning: R02 says "profitable", R10 does not. The
  addendum's "it got *less* diverse" (line 35) has the same problem. "Came last" is a fair rank statement; "made …
  less diverse" is a causal claim the data cannot carry.

**Fix.** Pitch: "In the search, recipes with a critic scored highest and the critic improved both matched pairs;
instruction-only recipes (sequential lists, horizons) also produced substantial diversity." Post B: change the lede
to "came last, no better than a plain prompt", or lead with something else. Post C: drop "Measurement was the
difference". Addendum line 211: "the search ranked critic recipes highest", not "established that measured feedback
works".

### M3 (major: "genuinely different" is overclaimed; the guards do not exclude deterministic but uninformative behavior). `docs/paper_addendum_v2.md:1`, `:16-20`, `:199-201`; `docs/linkedin_part2.md:12`, `:49`
**What is wrong.**
- The title and summary ask "can a search … make one model write genuinely different bots?" and answer "yes". The
  measure is low pairwise correlation of 10-step position changes, and the critic directly penalized it at |r| > 0.2
  on tapes from the same generator. The addendum discloses this only in §7 ("diversity by construction").
- The noise and clock guards catch bots driven by RNG seeds or step numbers. They do not catch bots whose decisions
  are deterministic functions of market data that carry little or no information. Optimizing the critic pushes toward
  exactly that, and the bot summaries show it: at least nine W bots are "trend-orthogonal", built by residualizing a
  signal against the trend and reversal factors. W36 trades on "the purely clock-driven forecast" from step-number
  sin/cos features fitted by RLS. It passes the clock guard (clock agreement −0.007) because the coefficients it
  learns differ from tape to tape.

**Evidence (my exploratory diagnostic; scan tapes 7000–7009, 5000 bins, null SE ≈ 0.014).** Correlation of each
active bot's binned position change with the next bin's and the same bin's mid return:

| pool | median abs corr, next-bin return | median abs corr, same-bin return | median max abs exposure to 5 simple signals (scan archive) |
|---|---|---|---|
| C | 0.048 | 0.174 | 0.162 |
| N | 0.066 | 0.098 | 0.224 |
| W | 0.028 | 0.070 | 0.119 |
| W2 | **0.015** | 0.052 | 0.070 |

The pool with the highest N_eff_w (W2, 32.5) is also the one whose trades are least linked to price moves. At this
horizon, its median link to future returns is at the noise floor. This does not prove the bots are noise, because
signals could work at other horizons. But N_eff_w cannot tell "different strategies" from "differently filtered
noise", and the docs' "read the market in deliberately different ways" (line 200) is not measured.

**Fix.** Change the title, summary and posts A and C from "genuinely different" to "behaviorally uncorrelated (by
the measure the critic optimized)". Move the critic-optimizes-the-metric caveat into the summary bullets. Add a
labelled exploratory diagnostic to `aggregate_v2.py` (price-response and next-bin-return correlation per pool, plus
the scanner's signal exposures) and report it in §7. Name W36 as an example of a step-number bot that passes the guard.

### M4 (major, minor if the earlier items are fixed: the isolation guard was red during rounds 2–3 and was then widened). `tests/v2/test_v2_isolation.py:12-16`, `:39`, `:52-53`
**Facts.** Under the original test (lock commit), `v2/scripts/aggregate_v2.py` and `v2/results/aggregate/tables_v2.md`
are offenders from `2a4bdef` (19:19 EST Dec 16) onward, because both contain "held-out". I ran the old and new
regexes over the trees at `37cbf1d`, `b927b94` and HEAD. So the guard failed for about 4.5 hours, covering round 2's
results and the round-3 recipe design, until `0af8692` (23:57) exempted the reporter and the aggregate directory.

**Judgement.** This was not a leak. No held-out tape, replay or result existed before `b927b94`. `aggregate_v2.py`
reads only `v2/results/final*` outputs, never `heldout.yaml` or tapes. The regex change (`(?<![\d.])9[05]\d\d(?![\d.])`)
removes only one false positive at HEAD (`archive.json`, "33.9544"). The guard is weaker in three ways, though:
1. A whole file that also processes search outputs is exempt, so a future edit to it that reads `heldout.yaml` would
   pass.
2. `(?![\d.])` now misses a seed at the end of a sentence ("seed 9000.").
3. `v2/results/aggregate/` is no longer scanned at all.

The addendum line 78-79 ("after the final results existed, the reporting … scripts") is inaccurate: the reporter was
exempted before any final result existed.

**Fix.**
- Narrow the exemption: forbid `heldout.yaml`, `make_tape` and `replay_pools` in `aggregate_v2.py` and allow only
  prose matches.
- Use `(?<![\d.])9[05]\d\d(?!\d|\.\d)`.
- Keep scanning `v2/results/aggregate/` but allow the final sections.
- Correct addendum lines 78-79.
- Record in DEVIATIONS that the test was red from `2a4bdef` to `0af8692`, and why.

### m1 (minor). The binding guard accepts any mention as documentation. `v2/scripts/final_eval.py:56`
`undocumented = [c for c in ch if c not in dev]` is a substring test. The literal string "v2/gen.py" anywhere in
`DEVIATIONS_v2.md` lets every change to `gen.py` through, including the ones in B1's code path. The pre-registration
says "bug fixes logged … excepted". Fix: pin the allowed post-lock blob hash per file in DEVIATIONS (for example
"v2/gen.py @ <sha>") and compare hashes.

### m2 (minor). Held-out seeds 9000–9009 are not new. `scripts/background_facts.py:35`; `tests/v2/test_v2_isolation.py:31`
v1's Phase 1 `bg-facts` ran background-only markets on seeds 9000–9009, and the v2 engine matches v1 on background-only
markets. Only stylized-fact summaries were saved (no paths, no bots), and nothing in v2 read them, so there was no
leak. But the pre-registration's "all new; disjoint" is false, and the disjointness test's v1 set omits these seeds.
Fix: one line in DEVIATIONS, and add `_seeds(9000, 10)` to the v1 set in the test, with a comment that the overlap is
known.

### m3 (minor). What the recipe-designer could read is unenforced and unlogged. `.claude/agents/recipe-designer.md:4`
The agent has `Read` and `Glob` with no path restriction; the scope is an instruction only. No transcripts are
committed, so the addendum's "It saw only the recipes and their search-tape scores, never … raw generations or bots"
(line 112) cannot be verified. The artifacts are consistent with the instruction:
- Every number in the R11–R20 rationales can be traced to `scores_round*.json` (calls used, idle reasons, gross and
  100-step variants).
- Templates contain no code or digits (lint clean), and nothing in them is specific to particular bots.
- Held-out data did not exist during rounds 2–3, so held-out knowledge cannot be encoded.

Fix: say "was instructed to read only…; no held-out data existed when it ran". In future, save subagent transcripts.

### m4 (minor). Untraceable or mismatched context in the copy.
- Addendum lines 229-230: the claim that rebuilding the archive "lowered the plain-prompt bots' scores" is true (N
  median 12.7 at `6287531` → 6.6 now), but the earlier value is in no current table. Either add both archive builds to
  `tables_v2.md` or drop the comparison. This also shows that the crowding score is mostly a property of the archive's
  composition: adding 400 diverse bots halved N's score. The pitch should note that more plainly than "relative to the
  archive".
- Addendum §6 reports W's first-16 score of 0.637 but never names the pre-registered overfitting secondary (W's
  40-slot held-out score, also 0.637 by coincidence, against search 0.844). State that one explicitly, together with
  the 16-slot versus 40-slot non-comparability.
- Addendum and posts never say that every recipe's prompt demanded trading on at least one step in three
  (`_shared/activity.txt`), slightly above C's median of about 29%. The activity floor was met largely by instruction.
  One sentence would cover it.

### m5 (minor). Closed-loop arrays have no manifest. `v2/results/final-cl*/`
The `cl_*.npz` files are gitignored and, unlike `final/` and `search/`, have no `MANIFEST.sha256`. Add one so the
secondary results can be verified the same way.

---

## Checks requested, with verdicts
1. **Search-tape overfitting / leakage into the final score: none found.** The final score uses only held-out tapes
   and C's held-out median. W's `{earlier}` lists contain only W's own summaries (W40's prompt lists W01–W39 verbatim;
   W01 says "none yet"). The critic uses seeds 7900–7902 only. `final-explore-search` shows the same 16 search bots
   barely move on held-out tapes (R17 13.508 → 13.505 N_eff_w), so the 0.844 → 0.64/0.69 drop is bot-sample luck, as
   disclosed. B1 inflated R17's search score further.
2. **Held-out leaks before `b927b94`: none.** The order winner → W → W2 → final eval is verified by the call
   timestamps, commit times, and `final_summary.guards.head`. The isolation-test edits weakened the guard (M4) but did
   not hide a leak.
3. **Recipe-designer: consistent with scope, but not enforced or verifiable (m3).** No strategy code or held-out
   knowledge is in the R11–R20 templates.
4. **Cherry-picking.** All 20 recipes, W2 and the closed-loop null are reported. The closed-loop null gets reasonable
   prominence in the posts, pitch and README; the addendum's §5 closing sentence spins it (M1). The winner rule was
   applied correctly to the recorded scores (0.84426 > 0.84232; the tie rule was not needed), but the recorded R17
   score depends on an undisclosed redraw (B1).
5. **Traceability.** The numbers are present and generated (the checker passes; `v2.json` is regenerated
   identically). The context problems are M1, M2 and m4.
6. **Circularity and inflation.** No mechanical inflation found:
   - no disabled bots, timeouts or exceptions;
   - guards on or off change nothing for W;
   - reliability correction leaves W unchanged (deterministic bots);
   - per-tape N_eff_w (median 23.95) is a little below the pooled value, consistent with sampling noise in
     500-bin correlations rather than an artefact of concatenation;
   - the gross-weight and 100-step checks hold.

   Circularity is real, and it is disclosed only in §7 and post B (M3). "Genuinely different" is overclaimed (M3).
7. **Binding changes.** Only `v2/gen.py` changed since the lock (DV1 and DV2 cover the diff accurately). The resume
   path that DV1 introduced does not handle a stop in the middle of a slot (B1, undisclosed). The final-eval guard is
   a substring test (m1). Generated code was never edited (400/400 byte-identical).
8. **Budget: met.** 578 ≤ 700 and 443 ≤ 520. No limit reply was counted as an attempt. The 5 limit replies in W2 lost
   no genuine call.

## Verdict: **block**
This blocks publication until B1 is disclosed. B1 is a documentation and code fix; no rerun or regeneration is needed.
The pre-registered held-out result (H4/H5 supported and robust for R17's fresh pool) stands as a test of R17. But the
materials must not say R17 was selected by the locked rule without DV3 and the sensitivity numbers. M1–M3 must be
fixed in the copy before anything is posted. M4 and the minor items can follow.

## PLAN.md acceptance criteria (v2)
| Phase | Item | Status |
|---|---|---|
| 14 | Pre-registration with primary metric, hypotheses, floor | met |
| 14 | New disjoint seeds; held-out untouched during search; fresh final pool | met (held-out untouched: verified); "new" partly not met (m2, harmless) |
| 14 | Commit and record hash | met (`3fdb76a`, sha256 in PROGRESS) |
| 15 | Price band + MM anchor with tests | met |
| 15 | v1 E2 re-run, exploratory | met (`e2-v1fixed`, `e2-v1band`) |
| 16 | 8–12 reproducible recipes | met (10 at lock) |
| 17 | Round 1, 16 bots per recipe, score with floor | met |
| 17 | Top 4 kept; designer rounds 2 and 3, search-tape scores only | met for parents/top-4 (verified); designer scope not verifiable (m3) |
| 17 | Log every recipe, score, bot; ≤ 520 calls | not met: two genuine calls (384, 385) were dropped from their slots and their bots are not logged as attempts (B1); cap met (443) |
| 18 | Fresh 40 bots → held-out tapes + closed loop; compare with CIs | met |
| 18 | If the winner does not beat C, say so plainly | n/a (it did); closed-loop null reported, but §5 spin (M1) |
| 19 | `onemind scan` library, CLI, tests | met (tests pass) |
| 19 | Site scanner demo page | not verifiable (site/src out of scope); `scanner.json` is generated |
| 20 | Part 2 site page, two design rounds | not verifiable (site/src out of scope) |
| 20 | Paper addendum, three posts ≤ 1,300 chars, pitch with hypotheses labelled | met in form; content fixes needed (M1, M2, M3, m4) |
| 21 | Skeptic review; fix; update "Read this first" | this review; fixes pending |
