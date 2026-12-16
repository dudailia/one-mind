# ONE MIND site: design critique

Newest round on top. Standard: `/DESIGN.md`. Honesty standard: `/CLAUDE.md` and the skeptic's review `reviews/phase-4.md`.

---

## Critique round 2 (16 December 2026): site iteration 3 (commit 81ccb75)

Build: `npm run build` passes. JS is 42.9 KB gz and CSS 4.0 KB gz. I served `dist/` with `vite preview` on port 4174 and stopped it afterwards. Page height went from 11,481 to **7,952 px at 1440** (target about 7,000) and from 15,796 to **10,957 px at 390** (11,578 at 360). There are 0 console errors and 0 warnings.

Screenshots are in `site/screenshots/critique-2/`:
- Full pages: `1440-light-full.png`, `1440-dark-full.png`, `390-light-full.png`, `390-dark-full.png`
- Hero: `1440-dark-hero-early.png` (grid before the merge), `1440-dark-hero-mid.png` (true mid-merge), `1440-light-hero-t0.png` (end of merge), `1440-light-hero-final.png`, `390-light-hero.png`, `390-dark-hero.png`, `360-light-hero.png`
- Sections: `1440-light-made.png`, `1440-light-twins.png`, `1440-light-compare-twins.png`, `1440-light-shock.png`, `1440-dark-shock.png`, `1440-dark-shock-playing.png`, `1440-dark-shock-playing-chart.png`, `1440-dark-shock-classic.png`, `1440-light-loo.png`, `1440-light-h1.png`, `1440-light-h2-h3.png`, `1440-light-h3.png`, `1440-light-e3-method.png`, `1440-light-foot.png`, `390-dark-made.png`, `390-light-shock.png`, `390-light-h1.png`, `390-light-h3.png`
- Focus: `1440-focus-speed-radio.png`

### Verdict in one paragraph
This is a large improvement. Every round-1 honesty item except half of H-i is fixed, and the page is about 30% shorter. The crash framing is gone. The replay now points at the bid that sets the price, not at the sellers. Monospace captions and decorative red fills are gone too. What remains falls into three groups. (a) Three new honesty problems that only show up when you check the copy against `site/data`: the twins copy is false, a second deep-bid bot is hidden, and the "1 step" figure is a median-only statistic. (b) One chart, the per-seed strip, still shouts "crash". (c) Some leftover length and mobile polish.

### The one memorable thing
It is still **the grey 24-bot pile next to the coloured persona badges** (`1440-light-hero-final.png`). It is stronger now, because the persona side sorts into three activity bands, so the motion carries finding 2 ("the spread lives in bots that rarely trade"), not tidying. The mid-merge frame (`1440-dark-hero-mid.png`) reads well. The badge device has also earned a second use: **SPQ's badge sitting alone at 0 on the leave-one-out strip** (`1440-light-loo.png`). It is the same device, used to tie the shock to a persona. Keep both.

---

### Round-1 items: fixed or not

| Round-1 item | Status | Evidence |
|---|---|---|
| H-a headline magnitude | **Fixed.** "four to six minds in this simulator"; dek gives 3.6 (pre-registered) and 6.4 | `1440-light-hero-final.png` |
| H-b persona diversity from rare traders | **Fixed.** Median activity 5% in the hero, plus the exploratory subset chart (69% of size-matched classic subsets as high at ≥ 50% activity) | `1440-light-h1.png` |
| H-c "forty classic strategies" | **Fixed.** "eight classic strategy designs at five settings each, written by hand" | |
| H-d "crashed harder" | **Fixed.** Section is "The sell shock", button is "Play the shock", H3 heading carries the SPQ qualifier. But see **MUST-2**: it is two bots, not one. | `1440-light-h2-h3.png` |
| H-e replay default and labels | **Fixed.** Seed 5012 (median), peak at 1548 inside the shock, "SPQ's bid sets the price, −11.5%", ladder names owners | `1440-light-shock.png` |
| H-f "few bots selling at once" | **Fixed.** Deleted | |
| H-g classic distress read backwards | **Fixed.** 75 no-bid steps and 1,572 of 2,000 filled are stated correctly | `1440-light-h3.png` |
| H-h last-trade row | **Fixed.** Removed | |
| H-i twins | **Half fixed.** "What they share: both buy their position limit at the start of every tape and then hold" is good. "have nothing in common on their cards" is false (**MUST-1**) | `1440-light-twins.png` |
| H-j "conditional on these 40 bots" | **Fixed.** In the Results lede and in every verdict caption | |
| Generic 1, monospace captions | **Fixed.** Only bot code is monospace | |
| Generic 2, terminal readout | **Mostly fixed.** Newsreader figures, no spaced decimals. It is still a label/value stat strip (nice-to-fix) | `1440-light-shock.png` |
| Generic 3, wall of sentence-headings | **Improved.** Exploratory headings are at 19 px, so the three verdicts carry the section | |
| Generic 4, rule text in every caption | **Fixed.** Moved to a `<details>` under Method | |
| Generic 5, H3/H3b two-up | **Fixed.** One lede and one chart | |
| Generic 6/7, sensitivity and trait tables | **Fixed.** Both behind `<details>` | |
| Decorative Signal fill in the replay | **Fixed.** Gap fill is Slate. **Not fixed:** red seller outlines still fire on ordinary pre-shock steps (SHOULD-3) | `1440-dark-shock-playing.png` (step 1272) |
| Dark-mode silent badge contrast | **Fixed.** About 6:1 on the plate. **New problem:** grey silent persona badges now contradict "Grey badges have no persona" (**MUST-6**) | `1440-dark-hero-early.png` |
| Hero dek carries three findings | **Fixed.** One finding | |
| Hero tail, detached "Show them unsorted" | **Fixed.** | |
| H2 framed as a win labelled "contradicted" | **Fixed.** "We had predicted … no more than 0.05" | |
| Shuffled-null tick unlabelled | **Fixed.** "shuffled" | |
| Phone replay order | **Fixed.** Chart → controls → readout → book | `390-light-shock.png` |
| og tags, repo links | **Partly.** og/twitter tags and `og.png` exist. `og:image` is relative and `repo_url` is empty (**MUST-5**) | `1440-light-foot.png` |
| Removals 1–10 | **All done.** Trait table behind details, scatter dropped, closed-loop block merged into the H1/H2 charts, H3 two-up merged, diagnostics block replaced, rule text moved, Results intro cut, twins folded in, Prev/Next removed, sensitivity behind details | |
| Page at most about 7,000 px at 1440 | **Not yet.** 7,952 px. The removals below get it to about 7,350 | |

---

### MUST-FIX (honesty first, then launch blockers)

**MUST-1. The twins sentence is false.** In `#twins`, the template in `src/made.ts` `renderTwin()` hard-codes "have nothing in common on their cards". They have the same thesis on their cards:
- LRQ (P25): "Holding cash while inflation runs is a guaranteed loss. Stay long almost all the time, add on every dip…"
- WMX (P33): "Paper money is worthless … Buy immediately and keep buying…"

Their 0.98 correlation is the model *following* two cards that ask for the same thing. It is not a hidden collapse. A reader who opens the cards (the page invites it with "Compare their code") will catch this in one minute. The Signal-red bracket compounds the problem, because DESIGN.md reserves Signal for "fabricated/clone highlights", and these are not clones.

Fix:
- Replace the sentence with: "Exploratory. The closest pair: LRQ (2018) and WMX (1923) come from different centuries but share one thesis on their cards: cash is losing value, so hold shares. Their code shares 13% of its tokens, and both bots buy their position limit at the start of every tape and then hold (trading correlation 0.98)." Take the eras from `personas.json`, not from hand-typed text.
- Draw the bracket in `--ink-2`, not `--signal`.
- Drop the word "hidden" from the copy.

**MUST-2. "Almost all of the difference comes from one bot, SPQ" hides the second deep bidder.** `e2.json robustness.leave_one_out_P` gives P − C = +0.34 pts without P40 (SPQ), and **+2.82 pts without P28 (RTQ)**. RTQ's card reads: "Place small buy orders well below the market and wait." So removing RTQ erases 80% of the effect. The LOO sentence ("without any one of thirty-nine bots it stays between +2.8 and +17.3") quotes RTQ's +2.8 as if it were an ordinary bot. In the LOO figure (`1440-light-loo.png`) the lone dot at 2.8 has no label.

The honest mechanism is **deep resting bids far below the price**, chiefly SPQ's and RTQ's, and their effects are not additive. Fix:
- Draw RTQ as a pit badge at 2.8 on the LOO strip, the same way as SPQ.
- H3 heading: "…but almost all of the difference comes from deep bids resting far below the price, mostly SPQ's."
- LOO paragraph: "Without SPQ it is +0.34 (CI 0.01 to 0.67); without RTQ, a retiree who also leaves small bids far below the market, +2.8; without any other single bot it stays between +6.1 and +17.3." Generate all of these from `leave_one_out_top` / `largest_drop_when_removed`, not by hand.
- Note for the lead: the brief's summary "mostly one bot, P40" should become "mostly P40, with P28 the second deep bidder".

**MUST-3. "The gap is a spike: in the median persona market the price was more than 5% off value for 1 step" is a median-only statistic that understates in the other direction.** `robust_measures.per_pool_mean.P.steps_above_5pct` = **14.66 steps** vs 0 for classic, and P − C = +14.66 [6.44, 24.34]. Honesty cuts both ways. A skeptic will ask why the median was chosen.

Fix (in the H3 exploratory paragraph): "In the median persona market the price was more than 5% off value for 1 step; averaged over seeds it was 14.7 steps, because a few seeds stayed far off for longer." If you want the strongest honest statement, it is already in the data: **without SPQ, persona markets are slightly *calmer* than classic on the 5-step median gap (−0.42 pts, CI −0.60 to −0.23; `leave_one_out_P.P40.P_minus_C_max_median5`).** Say it.

**MUST-4. The per-seed strip in the H3 block is the scariest image on the page, and it has no annotation** (`1440-light-h3.png`, `390-light-h3.png`). Persona seeds run out to 60% while every other pool sits at 2–3%. A screenshot of this chart alone says "persona markets crash 50%", which is exactly what MUST-2/3 and the replay disprove. Fix it in 20 minutes:
- Add a label at the right end of the persona row: "most of these are a single step at SPQ's or RTQ's bid".
- Better: ask the lead for per-seed max gap without P40 (it is a rerun of e2-loo with per-seed output) and add a fifth row, "Persona bots without SPQ".

**MUST-5. The page cannot do its second job (verify every number in two minutes) once deployed.** The Method paragraph says "paths are relative to the project repository, which is not linked from this page yet" (`1440-light-foot.png`). `og:image` is the relative `og.png`, which LinkedIn will not resolve.
- Lead: set `meta.json repo_url` and the deploy origin.
- Designer: make `og:image` absolute from that origin, and turn every file path in captions and Method into a link to the committed file at `prereg_commit` or HEAD.

**MUST-6. Grey now means two things in the memorable device.** The four persona bots that never traded (GVQ, RTQ, TBZ, POQ) lose their jacket colour and render as grey plates (`1440-dark-hero-early.png`), while the legend under the field says "Grey badges have no persona." In the initial grid they read as four no-persona bots sitting in the persona field, and the sorted "never traded" pile looks like a small N pile. Fix: keep the jacket colour on the *frame* of silent persona badges and draw them with a dashed frame and a hollow plate (the letters stay `#4A5967`, which already passes). Change the legend to "Grey badges have no persona; dashed badges never traded."

---

### SHOULD-FIX

1. **Show the classic market in the persona replay.** Toggling to "Classic designs" (`1440-dark-shock-classic.png`) shows a sustained 4-point slide through the whole shock window with slow recovery. The persona market (`1440-light-shock.png`) is flat apart from one step. That contrast *is* the "−0.11 points averaged over the window" finding, but nobody will toggle to find it. Draw the classic market's price for the same seed as a thin Slate line behind the persona price, labelled "classic designs, same seed", in the Persona view. About 20 lines in `src/crash.ts`.
2. **Mobile: the dashed zero line runs through the row labels** in the H3 difference chart at 390 ("H3: lar|gest gap", "Exploratory, post-hoc"; `390-light-h3.png`). Start the zero line below each row label, or give labels a `paint-order: stroke` halo in `--ground`.
3. **Signal on routine selling.** At step 1272, before the shock, eight strip badges carry red "selling" outlines (`1440-dark-shock-playing.png`). Use `--ink` outlines outside steps 1500–1599. Signal stays for sells during the shock window and for the best-bid ring at the peak.
4. **Default the code viewer to SPQ (P40), not LRQ.** LRQ appears in the viewer, then again in the twins sentence, the twins badges, and the twins code comparison (`1440-light-compare-twins.png`). SPQ is the bot the whole H3 result hinges on, and a reader should be able to see its volatility-spaced deep bids in its raw code one scroll above the replay. One line in `src/made.ts` (default `P/P40`).
5. **"The right column is the share of those subsets…"** is wrong on phones, where the values sit inline after the row label (`390-light-h1.png`). Say "The percentage after each row is…".
6. **Two caption blocks per chart with two left edges.** The chart caption is indented to the plot (x = 382 at 1440), and the source/CI caption sits at the text column (x = 164) directly under it (`1440-light-h1.png`, `1440-light-h2-h3.png`). Merge them into one caption at the text column.
7. **Value columns float about 150 px right of the plot** ("27.0 of 36", "+0.66", "+14.16 pts" at x ≈ 1140 while the plot ends at 985). Set them 16 px from the plot's right edge, or put them at the dot.
8. **CIs narrower than the dot render as glitches.** The H1 filled dots look doubled, and the H2 dots show as "|●" with the caps jammed against the dot (`1440-light-h2-h3.png`). When the CI is narrower than the dot, draw no caps, and say once in the Results lede "where no bar is visible, the interval is narrower than the dot".
9. **State the denominator.** "Minds per bot" divides P by 36 (the 4 bots that never traded are excluded) and N and C by 40. Add to the H1 caption: "the four persona bots that never traded are left out; dividing by 40 gives 0.67." The finding survives, and the page shows it chose the less flattering framing knowingly.
10. **Badge letters are 8.3 px at 360** (`360-light-hero.png`) and about 7 px on the grey pile labels. Below 480 px, lay the persona field out in 6 columns, not 8, so letters reach about 11 px.
11. **Eager data load of about 480 KB gzipped** (bots.json 156 KB, four replays 282 KB). JS passes its budget, but a phone on LinkedIn pays for all of it before scrolling. Lazy-load `bots.json` on the first select or compare, and load the non-default replays on the first toggle.

### NICE
- **Readout strip** (`.readout`): drop the "Step" value (the scrubber is labelled "Step" directly above), or drop "Step" from the scrubber. That leaves Price, Gap and Best bid. It still reads as a dashboard strip; with fewer pairs it reads as a caption.
- **Order book**: stop labelling every level "background". Label only bot-owned levels and the maker, and leave background levels unlabelled in Slate. This halves the visual noise in the ladder.
- **"Exploratory, post-hoc:" run-in prefix** appears on five headings. It is sentence case and not tracked, but it works as an eyebrow in disguise. Move it to the end of the heading in parentheses, "(exploratory, post-hoc)", in `--ink-2`.
- **Method**: the N_eff formula is set in Schibsted at a larger size mid-paragraph and breaks the line spacing (`1440-light-e3-method.png`); set it at body size. Write "1 − corr" with a real minus sign. Write "82 model calls (cap 120)" without "so far".
- **Footer**: "ONE MIND is a simulation study…" puts caps in running text. DESIGN.md allows caps only on badges, so use "One Mind" in prose.
- **Segmented control** selected state in dark sits about 2 px outside its group border (`1440-dark-shock-classic.png`).
- **For the lead, not the designer**: persona cards name real venues ("New York stock exchange specialist post", "Berlin stock exchange", "Istanbul retail brokerage app"). CLAUDE.md bans real companies. The cards are frozen because generation already ran, so add one line to Limits: "persona cards reference historical venues as archetypes."

---

### What still looks generic or templated
1. **Segmented pill controls** (`1×/4×/16×`, the four-way market toggle) with a solid ink fill on the selected item look like a UI kit (`1440-light-shock.png`). Use plain radio text with an underline on the selected item, or at least drop the outer box.
2. **Label/value stat strip** under the scrubber (see NICE).
3. **Right-aligned value columns** on every chart, detached from the data (SHOULD-7). This is the default "dot plot with value column" template.
4. **"Exploratory, post-hoc:" prefix** used as a recurring heading device (NICE).
5. **Code block** with a 4 px left rule and a tinted plate reads as a blockquote card. It is acceptable because it is the only card on the page, but the rule adds nothing.

There are still no eyebrows, no "A · B · C" strings, no arrows on buttons, no gradients, no shadows, no card grid and no scroll reveals.

### What to REMOVE (Phase 10: at least one per round; candidates ranked)
1. **The H2 difference chart** (about 210 px; `1440-light-h2-h3.png`). It plots +0.66 and +0.45, which are the distances between rows the H1 chart already draws (persona 0.75 vs plain 0.09 filled, 0.61 vs 0.16 hollow). Keep the sentence with the 0.05 margin. If a picture of the margin is wanted, draw a 0.05-wide bracket on the H1 chart's plain-prompt row.
2. **The E3 block out of Results** (heading, sentence, trait `<details>`, caption; about 260 px; `1440-light-e3-method.png`). Move one sentence under the persona card in "How they were made", where it explains the cards: "The card's horizon predicted how often a bot traded (ρ −0.54); its risk appetite predicted almost nothing (−0.04), and similar code did not mean similar behavior (ρ 0.09, exploratory)."
3. **Hero: "All forty traded on the test tapes and behave like 3.6 independent minds."** under the grey field. It repeats the dek word for word.
4. **Order-book "background" labels** (see NICE).
5. **The readout's "Step" pair** (it duplicates the scrubber).

Removals 1–3 take about 550 px and land the page near 7,350 px at 1440.

### Mobile (390 / 360)
- No horizontal overflow at 360 in either mode (scrollWidth = 360).
- The hero puts the headline, dek and grey pile above the fold at 390 × 844 (`390-light-hero.png`). Good.
- The replay order is right (`390-light-shock.png`). The "Bar = size…" note sits within about 8 px of the last ask row. Give it a 12 px top margin.
- Breakage: the H3 chart labels collide with the zero line (SHOULD-2). The "right column" copy is wrong (SHOULD-5). Badge letters are about 8 px (SHOULD-10).
- The page is still about 13 phone screens long. The removals help, and the H3 block is the longest stretch.

### Contrast and legibility
- An automated scan of all 438 text nodes finds 0 below AA in light and 0 in dark (badge letters checked separately against their plates). Slate secondary text uses a darker `--ink-2`, which passes.
- The silent-badge letters, `#4A5967` on the Fog plate, are about 6:1. The problem is meaning, not contrast (MUST-6).
- The shock band wash is nearly invisible in dark (`1440-dark-shock.png`), but the 4 px Signal bar carries it. That is acceptable.

### Chart honesty audit
- **Run IDs:** every figure and caption names its data file and run (`e1-main`, `e1-subsets`, `e2-main`, `e2-loo`, `e2-diag`, `e2-replay`, `agg:e1-main+e2-main`). There are no unsourced numbers. Spot-checked against `site/data`: 26.99/36, 3.63, 14.59, 22.66/6.41/11.14 closed loop, +14.16 [9.73, 19.05], +0.34 [0.01, 0.67], −0.11 [−0.21, 0.01], 1,572 of 2,000, 75 no-bid steps, subsets 0/0/16/69%, ρ −0.54 / −0.04 / 0.09. All trace. `meta.json model` now resolves to `claude-opus-5-5` (`models_by_pool.P` and `.N`), so the round-3 open issue is closed.
- **Axes:** H1 (0–1), H2 (−0.1 to 0.8), the H3 difference chart, LOO (0–18) and the per-seed strip (0–65%) all include zero. The replay's price axis does not start at zero, which is normal for price and fine.
- **Overstatement:** the remaining overstatements are MUST-1 (twins), MUST-2 (one bot vs two), MUST-3 (median-only "1 step") and MUST-4 (unannotated strip). Nothing claims real markets or real money; the Limits paragraph is clear.

### Quality-floor checklist
| Item | Result | Note |
|---|---|---|
| Responsive to 360 px, no horizontal overflow | **Pass** | scrollWidth 360 (`360-light-hero.png`). Label collision at 390 in the H3 chart (SHOULD-2) |
| Visible keyboard focus | **Pass** | 2 px ink outline on all controls (`1440-focus-speed-radio.png`). Badges use a stroke ring. The skip link now targets Results |
| `prefers-reduced-motion` gives a crossfade | **Pass** | Measured: layer opacity 1 → 0 → (jump) → 1 over about 550 ms, with no slide |
| Text contrast AA | **Pass** | 0 failures in light and dark |
| Light and dark via `prefers-color-scheme` | **Pass** | |
| Console errors | **Pass** | 0 |
| Initial JS ≤ 200 KB gz | **Pass** | 42.9 KB (data adds about 480 KB gz, SHOULD-11) |
| Canvas replay, SVG badges | **Pass** | |
| No placeholder numbers; every number from `site/data` with a run ID | **Pass** | |
| One orchestrated motion only | **Pass** | |
| Signal only for the shock and clones | **Fail (minor)** | Pre-shock sell outlines (SHOULD-3); twin bracket is not a clone (MUST-1) |
| No monospace small labels | **Pass** | |
| Copy honest per CLAUDE.md / phase-4 review | **Fail** | MUST-1 to MUST-4 |
| Verifiable from the page (repo links) | **Fail** | MUST-5 |
| Page length proportionate | **Near** | 7,952 px against about 7,000 |

---

## Round 1 summary (16 December 2026, site iteration 2)
- **Memorable thing:** the grey 24-bot pile next to the persona badges. The persona-side motion read as tidying.
- **Honesty (H-a to H-j):** open-loop-only "four minds"; P's diversity from rare traders unstated; C described as "forty strategies"; "crashed harder" when about 98% of H3 came from SPQ's deep bids; replay pointed at sellers, not the best bid; backwards reading of C's empty book; meaningless last-trade row; vague twins; CIs not marked conditional.
- **Design:** monospace captions; terminal-style readout; Signal used as a fill on normal noise and lingering pink seller badges; Results a wall of equal headings with boilerplate rule text; tables pasted onto the phone; 11,481 px at 1440 and 15,796 at 390.
- **Removals asked for:** trait table, code-vs-behaviour scatter, standalone closed-loop block, H3/H3b two-up, diagnostics block, rule text, Results intro repeat, twins as a section, Prev/Next, sensitivity sub-lines. All ten were done in iteration 3.
- **Quality floor:** passed everything except Signal discipline, monospace labels, honest copy and page length.
