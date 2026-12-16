# Skeptic review: Phase 14 (v2 pre-registration, pre-lock)

Reviewed: `PLAN.md` (Phases 14–21), `v2/PREREGISTRATION_v2.md` (draft, uncommitted), `v2/metrics.py`,
`tests/v2/*.py`, `v2/experiments/*.yaml`, `.claude/agents/recipe-designer.md`, `onemind/sandbox.py` (RNG shims),
`scripts/e1_activity.py`, `results/e1-activity/e1_activity.json`, `results/e1-fix/e1_positions_*.npy`.
`uv run pytest tests/v2`: 21 passed. No v2 bots, tapes or engine exist yet (checked: `v2/` has no `bots/`,
`generation/`, `results/`, `engine.py`), so nothing has leaked yet. Every finding below is about the design.

Evidence I computed from v1 data (read-only, `v2.metrics` on `results/e1-fix`):
- Clock guard at 0.5 on the E1 tapes: **C 0 flagged (max 0.003), N 0 flagged (max 0.003), P 3 flagged** (P33 1.00,
  P25 0.99, P23 0.66; 2–19 trade-steps per tape). P's next highest are P22 0.415, P38 0.368, P05 0.303. P's median
  activity stays 64.4. The clock guard does not hit C or N unfairly.
- No C or N bot references `random`; only P26 and P34 do (P/N/C). So the noise guard can only remove P bots among v1
  pools (C and N self-agreement is 1 by construction).
- e1-activity: N_eff_w / Kish ceiling = **C 6.75 / 24.3**, P 5.35 / 8.8, N 3.57 / 39.5. C median activity 1,467
  trade-steps per tape; N 4,002; P 64.

---

## B1. BLOCKER: hard-coded seeds bypass the noise guard
`v2/PREREGISTRATION_v2.md:57-61`, `onemind/sandbox.py:91-98`.
The noise guard re-seeds only the global RNG. The sandbox passes explicit seeds straight through:
`_default_rng(seed)` returns `np.random.default_rng(seed)` when `seed` is given, and `np.random.seed(42)` sets the
global state. So a bot that does `self.rng = np.random.default_rng(42)` (a very common habit of this model) makes
identical draws in replays A and B. Its self-agreement is 1.0, and it passes. The clock guard catches it only if the
draws drive actions directly at fixed steps. A bot like "when the signal fires, act with probability 0.3" consumes one
draw per step. That gives a fixed random mask multiplied by a tape-specific signal, so its clock agreement is about 0
and it passes both guards. Forty copies of one signal with different fixed masks decorrelate, and N_eff_w goes up. The
critic-loop and "be different" recipes push the model straight toward this.
**Fix:** add a third engine change to the Engine section. In replay B, every explicit seed (`default_rng(s)`,
`RandomState(s)`, bit generators, `np.random.seed(s)`) is mixed with the replay salt, so `s' = hash(s, tape seed, bot id
+ "#B")`. In replay A, explicit seeds are mixed with (tape seed, bot id). Test it with a fixed-seed random bot that must
come out "noise". This changes nothing for C and N (no randomness).

## M1. MAJOR: `v2/metrics.py` and the thresholds are not frozen at the lock
`PREREGISTRATION_v2.md:34-36` vs `:127-128`.
Line 34 says the engine *and `v2/metrics.py`* are frozen at the end of Phase 15. Line 128 lists metrics.py as binding
now. Phase 15 runs P, N and C on the v2 engine (the E2 re-run). That gives the analyst a window to see how the guards
and the floor treat C and P under the v2 engine, and then to change `NOISE_MIN`, `CLOCK_MAX` or the weighting before
the freeze.
**Fix:** freeze `v2/metrics.py` (sha256 in PROGRESS) at this lock commit. Freeze the engine at the end of Phase 15, and
make the engine-freeze commit come *before* any P/N/C run on the v2 engine (Phase 15 tests use synthetic scenarios
only). Later changes count as deviations.

## M2. MAJOR: N_eff_w can beat C through activity balance alone, without lower correlation
`PREREGISTRATION_v2.md:64-66, 96-101`.
C's N_eff_w is capped by an uneven activity distribution (Kish 24.3, ratio 0.277). A recipe that says "trade nearly
every step" equalizes trade-steps, because they saturate at 5,000 per tape. That pushes Kish to about 40. Such a pool
beats C with a correlation-only ratio of about 0.17, which is twice as correlated as C. Concretely: an N-like pool
(ratio 0.09, Kish 39.5) only needs to halve its squared correlations to "beat the classic designs". A reader would take
H4 to mean "more different". It could mean "more evenly busy".
**Fix:** pre-specify a reported decomposition: N_eff_w / Kish for W and C, with a paired bootstrap CI. Pre-specify
this label: if H4 is supported but the ratio CI for W − C is not entirely above 0, the headline must say "driven by
more evenly spread activity, not by lower correlation". The primary metric from the owner stays unchanged.

## M3. MAJOR: trade-step weighting rewards 1-share churn; 10-step bins reward lagged copies
`PREREGISTRATION_v2.md:56, 64-66`; `v2/metrics.py:28-31`.
Activity counts steps with any position change, regardless of size. Behavior is the *net* change per 10-step bin.
A bot that churns ±1 share almost every step has maximal weight. Its binned net change is small, fill-driven and
nearly uncorrelated with everyone. It passes both guards (it is deterministic and tape-specific) and inflates N_eff_w
and the floor. Separately, the same signal acted on with lags greater than 10 steps decorrelates at 10-step bins
("holding-period / horizon" recipes). The search optimizes S directly, so it will find both.
**Fix:** pre-specify two robustness checks with a binding qualifier:
(a) N_eff_w weighted by binned gross behavior (Σ|net change per bin|) instead of trade-steps;
(b) N_eff_w on 100-step bins.
If H4 is "supported" but the W − C CI includes 0 under (a) or (b), the result is labelled "supported (fragile)" in
every headline. Also report the median |net position change| per trade-step for each pool, as a churn diagnostic.

## M4. MAJOR: recipes can smuggle in the strategies themselves
`PREREGISTRATION_v2.md:72-75, 83-85`; `.claude/agents/recipe-designer.md` ("What you write").
Nothing limits what a template may contain. A "taxonomy" with 40 detailed strategy specs, parameter values or code
snippets (written by the lead, who wrote pool C, or by the recipe-designer) turns the model into a transcriber. W ≥ C
would then show that the recipe author can list diverse strategies, not that a *way of prompting* yields them. The lead
also "turns [designer yaml] into code with the shared builder", which is another unconstrained channel.
**Fix:** pre-register content limits for every template and shared file:
- no code;
- no numeric strategy parameters;
- the taxonomy is a fixed list of at most K family names with at most one sentence each, committed before round 1;
- no per-slot strategy assignment beyond drawing from that list;
- no text derived from v1 C bot files.
The shared builder must be committed before round 1. Designer yaml is used verbatim, and every rendered prompt is
logged. The skeptic checks this in Phase 21.

## M5. MAJOR: no budget reserve for the final pool; undefined if W cannot be completed
`PREREGISTRATION_v2.md:88-90, 93, 113-114`.
The search may spend 520 calls, which leaves 180. A critic-loop recipe with R revisions plus one retry per call can
cost 40 × 2(1 + R) calls, more than 180 for R ≥ 2. Nothing says what happens then: truncate the pool, cap revisions,
or fall back to the runner-up. Each of those choices would be made after seeing scores. The W2 threshold of "at least
60 calls" also cannot cover 40 slots.
**Fix:** a recipe is *eligible to win* only if its worst-case 40-slot cost is at most 700 minus calls already used.
Check this before each batch, so the search stops early if needed. If W still runs out, the remaining slots are failed
(idle) and counted. W2 runs only if the remaining calls cover the winner's worst-case 40-slot cost.

## m1. minor: the guard sensitivity loosens the clock guard
`PREREGISTRATION_v2.md:106` ("both thresholds at 0.8").
Noise 0.8 is stricter; clock 0.8 is *looser*. Also, at the primary 0.5, a bot whose variance is up to about half seed
noise, or half schedule, still counts fully, and noise attenuates its correlations.
**Fix:** use a sensitivity of noise ≥ 0.8 *and* clock ≤ 0.2 (C and N max clock is 0.003, so this costs them nothing).
Add a reliability-corrected N_eff_w (C_ij / sqrt(r_i r_j), r = self-agreement) as a secondary. Record the v1-data guard
counts above in the prereg, so the "applied equally" claim is checkable.

## m2. minor: `idle_mask(beh, None)` with guards on marks every bot "noise"
`v2/metrics.py:86,93`.
`sa` becomes all-NaN, and `not (nan >= 0.5)` is True.
Reproducer: `m.idle_mask([rng.standard_normal((100,3))]*4, None)["reason"]` returns `['noise','noise','noise']`.
This bites the closed-loop N_eff_w (line 112), which has no second replay.
**Fix:** raise if `guards and self_agree is None`. Pre-specify that closed-loop N_eff_w uses each pool's held-out
open-loop idle set.

## m3. minor: band rule ambiguous for resting orders that end up outside a moved band
`PREREGISTRATION_v2.md:21-28`.
"Not executable" conflicts with price-time priority. Can an incoming sell skip a best bid that sits above the upper
band? Does the trade print at the bid (outside the band) or at the band edge? "Repriced to the band" is defined only
for incoming orders. The text also says the observation is "identical to v1", but `mid` is now clamped and can differ
from (best_bid + best_ask)/2. A one-sided book is undefined.
**Fix:** state that no trade prints outside [lower, upper]; a resting order outside the band stays queued and cannot
be matched until the band covers it; matching skips it without losing its time priority. Define the clamped mid for a
one-sided or empty book. Say that `best_bid` and `best_ask` stay raw. This does not favor any pool (open loop and the
band apply to all), but the implementer should not be choosing in Phase 15.

## m4. minor: the isolation test is easy to sidestep
`tests/v2/test_v2_isolation.py:34-44`.
It only matches the substring "heldout". It skips `.md`, `.json`, `.j2` and `.jinja` (template formats), and it does
not see the literal seeds 9000–9029 / 9500–9549 or "held-out" / "held_out".
**Fix:** also match those spellings and the seed literals (as numbers in code), and scan all text files under `v2/`
except the allowed scripts. Add a check that `v2/results/` contains no held-out artifacts with an mtime earlier than
the `winner.json` commit.

## m5. minor: sequential and critic recipes behave differently at 40 slots than at 16
`PREREGISTRATION_v2.md:72-75`.
At 40 slots, "summaries of earlier bots" grows to 39 entries and the critic compares against more bots. The search
never measured that regime.
**Fix:** require each recipe, at commit time, to define its behavior for slot indices 1–40 (for example, the summary
window is capped at the last 15 bots). The critic loop must apply the same two guards on the critic tapes, so it does
not push the model toward noise.

## m6. minor: search CIs over tapes overstate how well recipes are separated
`PREREGISTRATION_v2.md:81-82`.
With 16 fixed bots, tape resampling misses the dominant noise, which is the bot draw. A tight leaderboard will invite
over-reading.
**Fix:** also report a leave-one-slot-out jackknife SE of S, and label differences below 2 SE as "not separable".
Fix the number of new recipes per round at 6, or as many as the eligibility rule in M5 allows, so the lead does not
choose 4–6 after seeing scores.

## m7. minor: no combined verdict
`PREREGISTRATION_v2.md:96-102`.
The owner's hypothesis is "exceeds C *and* P". There is no rule for the headline when the two labels disagree.
Bonferroni is unnecessary for an intersection claim.
**Fix:** state that the hypothesis is supported only if both H4 and H5 are supported (an intersection–union test at
95%), and that H4 alone drives the "beat the classic designs?" headline. Keep the 97.5% intervals only as extra
information.

## m8. minor: the "held-out" claim needs a scope line
`PREREGISTRATION_v2.md:122-125`.
The held-out tapes are new draws from the same generator and parameters. They guard against fitting specific tape
paths, not against fitting the market model. W bots were also told about the band, and P, N and C were not.
**Fix:** add one sentence on each to "Scope of inference".

---

## Verdict: **block** (lock only after B1 and M1–M5 are addressed; minors can go in with the same edit)

None of these require v2 data, so all of them can be fixed before the lock without loss of integrity.

## PLAN.md Phase 14 acceptance checklist
- [ ] `v2/PREREGISTRATION_v2.md` with primary metric = activity-weighted N_eff (by trades) of a fresh 40-bot pool on
  held-out tapes. **Met** in substance (lines 64–66, 93–96).
- [ ] Hypothesis exceeds C and P by v1's CI rule. **Met** (H4/H5, lines 96–101). The combined verdict is unspecified (m7).
- [ ] Activity floor: W median ≥ C median. **Met** (lines 67–69, 98–100; `directional()` matches). It can be gamed by
  churn (M3).
- [ ] New, disjoint seeds for search and held-out. **Met** (test passes; disjoint from v1 E1/E2).
- [ ] Held-out tapes never touched during the search. **Met as a rule** (tapes not generated until `winner.json`). The
  enforcement test is weak (m4).
- [ ] Final pool generated fresh; no search bot counts. **Met** (lines 50–51, 93). The final pool can run out of
  budget, and nothing says what happens then (M5).
- [ ] Commit and record the hash. **Not met yet** (the file is untracked; it says "LOCKED" but is not committed).
  Lock after fixes.
