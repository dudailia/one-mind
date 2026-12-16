# Skeptic review — Phase 6 (write-up and launch kit)

Reviewed: README.md (Findings), docs/paper.md (Abstract, §5, §6, App. A), docs/limitations.md, docs/pitch.md,
docs/linkedin_post.md, docs/video_script.md. Checked against CLAUDE.md, PREREGISTRATION.md (sha256 6c78c8d0… matches
lock commit 0a1b797, unchanged since), reviews/phase-4.md "must say", results/aggregate/tables.md and the JSON in
results/{e1-main,e2-main,e1-subsets,e2-diag,e2-loo,e2-replay,bg-facts}, generation/raw/calls.jsonl and status.json.

## What checks out (no action)
- Verdict labels are verbatim everywhere they appear: H1 **opposite**, H2 **contradicted**, H3/H3b **supported** /
  "supported on both" (e1_summary.json, e2_summary.json `verdicts`).
- I recomputed these from the JSON and they match: N_eff 26.99/3.63/14.59 with CIs; N_eff/n and diffs; shuffled null
  0.998/0.996/0.997; sensitivities for bin1/bin50/active/drop-disabled; closed-loop 22.66 (n=37)/6.41/11.14 and
  0.612/0.160/0.278; N closed-loop mean corr 0.076; passive share 0.70/0.995/0.22; E2 means, medians, recovery and
  censoring; P−C 0.142 [0.097, 0.191], H3b 0.143 [0.100, 0.189]; e1-subsets thresholds 0.710/0.485, 0.625/0.548/0.162,
  0.589/0.640/0.685 and median activity 0.052/0.453/0.966; VAL 0.91; e2-diag VWAP +0.060, last trade +0.413, no-bid 75.4,
  shock filled 1572; e2-loo P40 0.0264, P−C +0.0034 [0.0001, 0.0067], robust measures, 49/50 peaks in the shock window,
  C/N max |Δ| 0.0015/0.0012; e2-replay seed 5012, peak t=1548, bids only P40 1@78.05 and 1@67.25, ask 98.12; E3
  Spearman values and trait correlations; App. A medians/means, 0.0014, 0.56 s, 4.7 s; 273 tests collected; 82 calls, all
  reported `claude-opus-5-5`, one N retry; 80/80 bots byte-identical to `source_code_file`.
- LinkedIn body is 1036 characters (Python `len`, stripped), so it is under 1300.
- The pre-registration commit (07:47:46Z) comes before e1-main (07:49:46Z) and e2-main (07:54:05Z). Every exploratory block
  is labelled "exploratory, post-hoc" and none is presented as primary.
- Related-work citations used (Tabasi 2026, Ross 2026, FSB 2024, BoE 2025, IMF 2024) are all in the "opened" list of
  docs/related_work.md. No citation from the "not opened" list is used.

## Findings

### 1. MAJOR: "120 bots written by one model / 120 sessions" is false. Pool C was coded by the author.
- **Where:** docs/linkedin_post.md:8, docs/video_script.md:9, docs/paper.md:10.
- **Evidence:** calls.jsonl has 82 calls: 40 P, 41 N (one retry) and 1 smoke test. C comes from `scripts/make_pool_c.py`.
  paper.md:13 and :85 themselves say "coded by the author", so the abstract contradicts itself.
- **Replacement text:**
  - paper.md:10: "We asked one model (`claude-opus-5-5`, December 2026) to write trading bots in 80 fresh, independent
    headless sessions (plus one automated retry), and compared them with a benchmark we coded ourselves:"
  - paper.md:13: "- **C:** 40 classic-design bots we coded from eight literature families × five parameter settings, as a
    benchmark."
  - LinkedIn: use the full replacement text in finding 12.
  - video_script.md:9 voice-over: "I asked one model, claude-opus-5-5, to write 80 bots in fresh, independent sessions.
    Forty for very different trader personas. Forty from one plain request. As a benchmark, I coded forty classic
    strategies myself. I locked the hypotheses before computing any behavior of the generated bots."

### 2. MAJOR: "without P40 the difference disappears / vanishes" contradicts its own CI.
- **Where:** README.md:31, paper.md:34, linkedin_post.md:16, video_script.md:13, limitations.md:67–68 ("removes the
  effect").
- **Evidence:** e2-loo P−C without P40 is +0.0034 [0.0001, 0.0067]. That CI lies entirely above 0, and under the
  pre-registered labelling it would read "supported", not "no difference". The gap shrinks by 98%. It does not vanish.
- **Replacement text:**
  - README.md:31: "Without P40 the difference shrinks from +0.142 to +0.003 [0.0001, 0.0067] (exploratory, run `e2-loo`)."
  - paper.md:34: "- without that bot the difference shrinks from 0.142 to 0.003 (95% CI [0.0001, 0.0067]);"
  - limitations.md:67–68: "removing a single persona bot (P40) shrinks P − C from 0.142 to 0.003 [0.0001, 0.0067]
    (exploratory leave-one-out)."
  - video_script.md:13: "Remove that one bot and the gap shrinks from fourteen points to a fraction of one."
  - LinkedIn: see finding 12.

### 3. MAJOR: the leave-one-out is path-noisy, and the second-largest drop comes from a near-silent bot. "The crash result is one bot" needs that context.
- **Where:** README.md:28, paper.md:172–179.
- **Evidence:** e2_robustness.json shows that removing **P28** (the "cautious retiree who trades very rarely", one of the
  four E1 zero-variance bots) brings P from 0.165 to 0.051, with P−C +0.028 [0.011, 0.049]. That is 80% of the effect
  removed by a bot that barely acts. Removing P37 gives 0.084. Removing a bot re-draws the per-step call permutation, so
  single-removal values partly measure path noise. P40 is still the only removal that reaches C's level, and the e2-replay
  mechanism backs it up. But the paper's "leaves a large gap … range 0.05 to 0.20" hides that the minimum belongs to P28.
  Also, the "median 0.135" at paper.md:177 is not in tables.md, and the JSON gives 0.1357, which rounds to **0.136**.
- **Replacement text** for paper.md:177–178: "Removing any other single P bot leaves P's mean max deviation at a median of
  0.136 (range 0.051–0.196). Single removals re-draw the call order and the max is path-sensitive. The second-largest
  drop comes from removing P28, a retiree persona that almost never trades (0.051; P − C +0.028 [0.011, 0.049]). So
  single-removal numbers are noisy attributions. P40 is the only removal that brings P to C's level, and the replay below
  shows its mechanism." Add the median and range line to the e2-loo block of `aggregate.py` so it traces.

### 4. MAJOR: the discussion ties the result to regulators' herding concern, and leaves out the null that matters most for it.
- **Where:** paper.md:223–225. Also missing from README Findings and limitations.md.
- **Evidence:** "This is the homogeneity that the FSB (2024) and the Bank of England (2025) flag" equates a simulator
  result with a real-market concern (CLAUDE.md: no transfer to real markets). The most homogeneous pool (N) shows no
  detectable shock-attributable excess over C: excess N−C +0.0013 [−0.0004, 0.0031]. Its raw max is only slightly higher
  (+0.006 [0.005, 0.008]). Behavioral monoculture did not translate into a bigger dislocation in this simulator. This is a
  null result directly on the study's motivating mechanism, and CLAUDE.md requires equal prominence for it.
- **Replacement text** for paper.md:223–225: "This resembles the concentration that the FSB (2024) and the Bank of England
  (2025) warn about, and that earlier work found among LLM agents (Tabasi et al. 2026; Ross et al. 2026). In our setting
  it comes from code written once and run deterministically. In this simulator it did not produce a larger shock: markets
  traded by the homogeneous N pool showed no detectable excess dislocation over classic-design markets (N − C excess
  +0.001 [−0.000, 0.003]; reported alongside, not a pre-registered test). 16 of 50 N markets had not recovered within
  1000 steps (C: 1)."
- Add to README Findings item 1: "Markets full of these near-identical bots did not dislocate more after the shock than
  classic-design markets (no shock-attributable difference detected)."

### 5. MAJOR: the quotation "1970s NYSE specialist" is invented and names a real company.
- **Where:** README.md:29, paper.md:175. DEVIATIONS.md:52–53 also has it.
- **Evidence:** the P40 card (personas.yaml:435–444) reads archetype "Exchange floor specialist obligated to keep an
  orderly market in one stock", era "1970s". "NYSE" appears nowhere in the card, yet it is put in quotation marks.
  CLAUDE.md: no real companies in personas or headlines. The LinkedIn post and the video already say "exchange specialist".
- **Replacement text:** `P40, a 1970s "exchange floor specialist obligated to keep an orderly market"` (README.md:29) and
  `**P40**, the 1970s exchange floor specialist,` (paper.md:175).

### 6. MAJOR: the paper's CIs do not carry their scope. Phase-4 m1 required that they do.
- **Where:** paper.md:107–110 (Results preamble), and the abstract.
- **Evidence:** the bots are fixed and only tapes or seeds are resampled (prereg "Scope of inference"). README.md:34 and
  limitations.md:82–84 say this. The paper's results section does not.
- **Replacement text**, appended to paper.md:110: "Bots are not resampled: every CI is conditional on these 40 bots per
  pool and does not cover what another draw of 40 bots from the same model would give. A single bot moves the E2 mean
  from 0.026 to 0.165."

### 7. MINOR: "never traded" is wrong for P28.
- **Where:** README.md:17 ("of 36 trading"), paper.md:21 ("out of 36 that traded"), paper.md:115 ("Four P bots never
  traded on any tape"), limitations.md:38.
- **Evidence:** `e1_positions_P.npy`: P10, P29 and P35 never change position, but P28 changes position on 54 steps (max
  |pos| 5) and always nets to zero within each 10-step bin. That is also why bin1 includes 37 P bots.
- **Replacement text:**
  - paper.md:115: "Four P bots had zero position change in every 10-step bin (three never traded; P28 traded on 54 steps
    but was flat at every bin edge) and are excluded under the pre-registered zero-variance rule."
  - README.md:17: "**27.0** of 36 (4 flat bots excluded)".
  - paper.md:21: "out of 36 with nonzero binned behavior".

### 8. MINOR: "nearly the same bot" overstates code identity.
- **Where:** README.md:21–22, paper.md:25 ("the same passive market maker"), paper.md:131, linkedin_post.md:12,
  video_script.md:10.
- **Evidence:** N's mean token 4-gram Jaccard is 0.12 (C: 0.51), and closed-loop mean pairwise correlation is 0.08. The
  bots share an idea and open-loop behavior, not code. The "microprice / online-regression / imbalance" description
  (paper.md:132, :220) comes from no script. A grep finds "micro" in 33/40 N files, "imbalanc" in 15/40, and regression
  terms in 27/40.
- **Replacement text:**
  - README.md:21–22: "the model wrote 40 bots that mostly implement the same idea, a passive inventory-skewed market
    maker."
  - paper.md:25: "Most of these bots implement the same idea, a passive inventory-skewed market maker."
  - paper.md:132 and :220: either label the description "(qualitative reading of the code)" or add a committed
    keyword-count script with a run id.

### 9. MINOR: closed-loop passive share is missing next to 0.995. Phase-4 M3 required it.
- **Where:** paper.md:122 (table) and :133.
- **Replacement text** for :133: "…and 99.5% of their open-loop fills are passive (53% in the closed loop, where they
  compete for fills; P 54%, C 39%; `e2-main` closed_loop_neff.passive_mix)."

### 10. MINOR: a few numbers do not trace, and one claim about tracing is wrong.
- **paper.md:4.** "All numbers below are produced by `scripts/aggregate.py`" is false. The replay bids, P25 timing,
  closed-loop corr 0.08, 273 tests and the App. A numbers come from other JSON files or commands. Replace with: "All
  numbers below come from saved results files, named with their run ids next to each number."
- **paper.md:142.** "their code shares 13% of its tokens" should read "their code's token 4-gram Jaccard similarity is
  0.13".
- **paper.md:190–191.** "a median of one step above 5%". The mean is 14.7 steps [6.4, 24.3 for P − C]. Report both:
  "a median of 1 and a mean of 14.7 steps above 5% deviation per seed".
- **paper.md:193.** "The peak always falls on a step with a two-sided book" holds for P, C and N, but not for "none"
  (0.0146 vs 0.0148). Add "in P, C and N markets".
- **paper.md:169–170.** "N markets recover more slowly" holds only through censoring. N's median, 139, is below C's 153.
  Replace with: "16 of 50 N markets are censored at 1000 steps (C: 1). Median recovery is similar (139 vs 153 steps)."
- **limitations.md:18.** "about 5% of the shock goes unfilled with background liquidity alone" does not match e2-main,
  where the "none" market filled 1873/2000, i.e. 6.4% unfilled. Use "about 6% (e2-main, background-only market: 1873 of
  2000 filled)".
- **limitations.md:21.** "~64 shares per step" has no results source. Cite the config computation or drop it.

### 11. MINOR: README Findings has no CIs, cites exploratory items by script name instead of run id, and uses the wrong tense for the stretch phase.
- **README.md:12.** "exploratory runs named inline". Items 2–3 cite scripts, not run ids. Add `(run e1-subsets)` at :27,
  and `(runs e2-loo, e2-replay)` at :29 and :32.
- **README.md:15–19.** PLAN Phase 6 requires "findings one sentence each with CIs". Add the CIs to the table or to the
  items: P 27.0 [26.0, 27.1], N 3.6 [3.5, 3.7], C 14.6 [14.3, 14.8]; H3 P − C +0.142 [0.097, 0.191].
- **README.md:32.** Add the numbers: "(mean deviation P − C −0.001 [−0.002, 0.000]; run e2-loo)".
- **README.md:35–36.** "the stretch phase tests exactly that" should read "a planned replication pool (stretch phase,
  not yet run) would test that". PROGRESS.md:19 says the stretch phase has not started.
- **README.md:3–6 and :47.** The required "C = 8 designs × 5 settings" is missing. At :47 write "40 classic-design bots,
  8 literature designs × 5 parameter settings, coded by the author (`scripts/make_pool_c.py`)".
- **README.md:26–27.** Add "(only 6 persona bots qualify; no difference detected)".

### 12. MINOR: the LinkedIn post omits required context and overstates two things.
- Problems: no closed-loop 6.4; no C benchmark number, so "opposite" has nothing to be opposite to; "120 bots" (finding
  1); "gap disappears" (finding 2); "before I looked at any behavior" (C's dev-tape N_eff was seen before the lock,
  prereg "Known before locking"); no "December 2026".
- **Replacement post body** (1251 characters by Python `len`):

```
If everyone asks the same AI to write their trading bot, is the market turning into one mind?

I tested it in a simulator. One model (claude-opus-5-5, December 2026) wrote 80 bots in fresh, independent sessions: 40 for very different trader personas, 40 from one plain request. As a benchmark I coded 40 classic strategy designs (8 families x 5 settings). Hypotheses were pre-registered before any behavior of the generated bots was computed.

What I found:

1. The one mind showed up in the default answer. Forty sessions with the same plain request wrote bots that mostly behave alike: 3.6 effective independent traders out of 40 in a replay test, 6.4 when they trade against each other.

2. Personas spread the bots out (27 of 36, vs 14.6 of 40 for the classic designs), the opposite of what I pre-registered. Much of that spread, though, is persona bots that rarely trade.

3. Persona markets showed a much bigger price gap after the same shock, as pre-registered. Then I dug in: it was mostly one bot, a 1970s exchange specialist whose deep bids briefly set the price. Remove it and the gap shrinks from 14 to 0.3 percentage points.

Simulation only, no real money or market data. Code, every raw model output and the messy parts are in the repo.
```

### 13. MINOR: video script issues.
- **Length and format.** PLAN asks for "45–60 s vertical". The script runs ~90 s with no vertical spec, and the
  difference is not in DEVIATIONS.md. Either cut it or log the deviation.
- **:9.** "120 bots": see finding 1.
- **:10.** The 24/10/4 piles trace to `e1_embedding.json` (average linkage, cut at corr 0.5). Add the threshold to the
  on-screen note.
- **:11.** "a bot that never trades looks independent" is wrong, because never-traders are excluded. Use "a bot that
  rarely trades looks independent". Also add "classic designs: about fifteen of forty" after "27 minds out of 36".
- **:13.** See finding 2.
- **:14.** "So the one mind is real" does not say "in this simulator" anywhere in the voice-over. Use: "So in this
  simulator, the one mind showed up in the model's default answer."

### 14. MINOR: housekeeping.
- **Stale PROGRESS.md.** PROGRESS.md:21 and :24 still say "README/paper results sections not written yet" and "skeptic
  phase-4 review pending". Update "Read this first".
- **Uncommitted site edits.** `git status` shows site/src/copy.ts and site/src/data.ts modified and uncommitted. These were
  not reviewed here. Make sure the site copy carries the fixes from findings 2, 4 and 5 before it is committed.

## Verdict: **pass with fixes**
No number in the reviewed docs is fabricated. Every verdict label is verbatim, and nothing exploratory is promoted to
primary. But findings 1, 2, 4, 5 and 6 are factual or honesty errors in public-facing text and must be fixed before
launch:
- the method misstated ("120 bots");
- a CI-contradicting "disappears";
- a regulator-linking claim plus an omitted null;
- an invented quote naming a real company;
- missing CI scope.

Finding 3 changes how strongly the "one bot" claim can be put. All fixes are text edits plus one aggregate.py line.

## PLAN.md Phase 6 acceptance checklist
- README: hero image of the site: **not met** (README has no image).
- README: findings one sentence each with CIs (or "no effect detected"): **not met** (no CIs in Findings; finding 11).
- README: one-command reproduction from saved bots: **met** (`make reproduce`; I did not time it).
- `docs/paper.md` (4–6 pages): **met** with fixes 1–4, 6–10.
- `docs/limitations.md`: **met** with fixes 2, 4, 7, 10.
- `docs/linkedin_post.md` (≤ 1300 characters, honest hook, no hype words): length **met** (1036); content **not met**
  until findings 1, 2 and 12 are fixed.
- `docs/video_script.md` (45–60 s vertical): **not met** (~90 s, no vertical spec, undocumented).
- `docs/pitch.md` (one page, claims labelled as hypotheses, buyers, wedge, why now): **met**. Its numbers match.
