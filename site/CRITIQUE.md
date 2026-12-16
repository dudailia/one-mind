# ONE MIND site: design critique

Newest round on top. Standard: `/DESIGN.md`. Honesty standard: `/CLAUDE.md` and the skeptic's review `reviews/phase-4.md`.

---

## Critique round 3 (16 December 2026): site iterations 5 and 5b (commit eda757c)

Build: `npm run build` passes check-dist. JS is 58.6 KB gz in total (initial 50.0 KB), CSS 5.7 KB gz. I served `dist/` with `vite preview` on port 4183 and stopped it afterwards. There are 0 console errors and 0 warnings, with all four markets played and toggled. Heights: **7,768 px at 1440**, 7,707 at 1200, **13,041 at 390** and 13,715 at 360.

Height by block at 1440: hero 982, How they were made 1,153, replay 995, **mixer 766**, pre-registered Results 2,228, **replication 689**, Method 810, footer 145. At 390: hero 1,464, made 2,160, replay 1,702, **mixer 1,400**, pre-registered Results 3,437, **replication 1,303**, Method 1,386.

Screenshots are in `site/screenshots/critique-3/`:
- Full pages: `1440-light-full.png`, `1440-dark-full.png`, `390-light-full.png`, `390-dark-full.png`
- Hero: `1440-light-hero-mid.png` (true mid-merge), `1440-light-hero-early.png` (end state), `1440-dark-hero.png`, `390-light-hero.png`, `390-dark-hero.png`
- Sections at 1440: `1440-light-made.png`, `1440-light-twins-shock.png`, `1440-light-shock-controls.png`, `1440-dark-shock.png`, `1440-dark-shock-playing.png`, `1440-dark-shock-playing-inshock.png`, `1440-light-mixer.png`, `1440-dark-mixer.png`, `1440-light-h1.png`, `1440-light-h3.png`, `1440-light-h3-chart-replicate.png`, `1440-light-replicate-method.png`, `1200-light-h1.png`
- Sections at 390: `390-light-shock.png`, `390-dark-shock.png`, `390-light-shock-book.png`, `390-light-mixer.png`, `390-light-h3-chart.png`, `390-light-replicate.png`
- Focus: `1440-light-focus-h3-badge.png`

### Verdict in one paragraph
The data swap is clean. I checked every number on the page against `results/aggregate/tables.md` and `site/data`, and all of them trace (audit below). The 5b copy for the H3 tiers and the replication sentence is careful and correct.

The page has two problems, both structural:
1. **Exploratory work now sits in front of the pre-registered results, and the chart draws it at equal weight.** The mixer is inside "The sell shock", above "Results". On a phone that pushes the pre-registered tests to y = 6,726, eight screens down. In the H3 chart the leave-one-out rows look exactly like H3 and H3b.
2. **The margin-note column saved height where captions are short, but it leaves holes where they are long.** It does nothing at all on phones, which is where the length went: 13,041 px.

Removing the mixer from the story page fixes the order, does this round's Phase-10 removal, and brings 1440 down to about 7,000 px.

### The one memorable thing
**It is still the grey 24-bot pile beside the coloured persona badges, and it is still the first thing you see.** At 1440 × 900 the headline, dek, both fields and the persona summary are all above the fold (`1440-light-hero-early.png`). At 390 × 844 the plain-prompt field comes first and the pile is visible without scrolling (`390-light-hero.png`). The mid-merge frame is the best image on the site (`1440-light-hero-mid.png`): the grey deck forms while the persona badges file into their activity bands. Dark mode holds up (`1440-dark-hero.png`).

The badge's second use, SPQ, RTQ and PGX as badge rows in the H3 chart (`1440-light-focus-h3-badge.png`), is good. The badge now appears in six places, though: hero, card, twins, replay strip, H3 rows and explorer. The 29-badge replay strip with red outlines is the one that dilutes it most (see generic item 4).

---

### MUST-FIX

**MUST-1. Move the mixer out of the sell-shock section. Preferably remove it from the story page.** (`1440-light-shock-controls.png`, `1440-light-mixer.png`, `390-light-mixer.png`)

Problems with where it is now:
- It sits between the replay and "Results", as a sub-heading of "The sell shock". A reader meets an exploratory what-if, with red "ran away" triangles, before seeing a single pre-registered verdict.
- On a phone it is 1,400 px: a 14-line paragraph plus two charts.
- Its lede says "crash depth". Round 1 removed crash framing from everywhere else.
- Its right-hand chart (mean recovery time) is not mentioned anywhere in the lede. The finding the caption ends on ("a property of this simulated market maker, not of one bot") is about the simulator, not about whether AI-written bots form one mind.
- It is the least defensible module in a 45-minute interview. Two of its pairs are hard to defend: the "every one of them contained SPQ … so it is not specific to SPQ" pair, and an existence proof from a 20-bot pool run with different per-bot limits (A1, 200/20).

Fix, preferred (removal, about 766 px at 1440 and about 1,400 at 390):
- Delete the mixer block from the page.
- Under the replication caption, add one sentence: "We also mixed persona and plain-prompt bots into classic markets at 10% to 90% (exploratory; mixer.json, run mixer-twin): no smooth dose-response, and 30 of 180 mixed persona runs ran away, all containing SPQ; paper section 5.7."

Fix, fallback (if the lead wants it kept):
- Move it after "Does it replicate?".
- Drop the recovery chart.
- Cut the lede to three sentences and delete "crash depth".
- Write the SPQ pair as one sentence: "All 30 contained SPQ, but a 20-bot pool with no SPQ ran away too (2 of 50), so SPQ is not the only route."

**MUST-2. Method contains a sentence that this page itself makes false, and an incomplete call count.** (`1440-light-replicate-method.png`)
- Limits says "The bots come from one model in one month." The replication chart, directly above it, shows pools written by claude-sonnet-5-5 and claude-haiku-5-5. Write: "The pre-registered bots come from one model (claude-opus-5-5) in one month; the exploratory pools add claude-sonnet-5-5 and claude-haiku-5-5 for cards 1 to 20."
- "Generation used 82 model calls (cap 120)" leaves out `meta.stretch_calls_used` = 146 (cap `stretch_call_cap` 250), and those calls produced half of the bots shown on this page. Write: "82 model calls (cap 120) for the pre-registered pools; 146 more (cap 250) for the exploratory pools." Generate both from `meta.json`. Take the model list from `models_by_pool`.

**MUST-3. The exploratory rows in the H3 chart are drawn exactly like the pre-registered ones.** (`1440-light-h3-chart-replicate.png`, `390-light-h3-chart.png`)
- The two H3 rows and the five exploratory rows all use the same filled ink dot, the same bar weight and the same bold value. Only a 13 px grey "Exploratory, post-hoc" group label separates them. A screenshot of this chart reads as seven results of equal standing, with "SPQ removed −0.01" sitting right under H3. The brief says that exploratory results must never look like they replace the pre-registered ones.
- In the chart, draw the exploratory rows with hollow dots, bars in `--ink-2`, and values in regular weight `--ink-2`. The badges keep their colour. This is the same convention as the H1 chart's hollow sensitivity dots.
- The H3 heading's second half is the exploratory leave-one-out, and the heading does not say so. Write "…on both pre-registered measures; in an exploratory re-run, removing SPQ erases the difference and removing RTQ or PGX halves it." The second half is about 4 words longer and loses nothing.

**MUST-4. On phones, the replay legend overlaps the plot.** (`390-light-shock.png`, `390-dark-shock.png`) At 390 the legend wraps to three lines. "Classic designs, same seed" sits on top of the 102 tick label and the red shock bar, and the plot's top line runs through the legend text. Reserve the legend's measured height before laying out the plot (measure the wrapped HTML legend, then set the canvas top margin), or move the legend under the x-axis on narrow layouts.

---

### SHOULD-FIX

1. **The classic line now looks like the main subject of the replay.** (`1440-dark-shock-playing.png`, `1440-light-twins-shock.png`) The classic-design line is cobalt at full strength across the whole range. The persona price beyond the playhead is faint grey. Parked at step 1559, and throughout playback, the brightest line from step 1560 to step 2400 is the classic market, so the eye reads it as "the price". Fix it one of two ways:
   - Draw the classic line only up to the playhead, the same as the price.
   - Or draw it at 1 px in `--rule` at 70% opacity. Either way, keep it in the legend.
2. **Mobile H3 chart: the dashed zero line runs through every row label again** ("H3: lar|gest gap", "excess over n|o shock", "Exploratory, post-ho|c"; `390-light-h3-chart.png`). This is round-2 SHOULD-2. Iteration 4 reported it fixed (zero line per row, below the label), and it has regressed. Fix: in stacked mode, draw the zero segment only inside each row's plot band, or put a `paint-order: stroke` halo in `--ground` on the labels.
3. **The margin notes leave holes wherever the caption is taller than the figure.**
   - Measured at 1440: the mixer caption runs about 130 px below its charts (`1440-light-mixer.png`), and H1 about 75 px (`1440-light-h1.png`). In both, the next block waits for the caption.
   - Fix: position the note absolutely in a `position: relative` figure wrapper, so the figure, not the note, sets the flow height. The right column of the following block is always empty, so the note can overhang into it. Check that no two notes collide; today none would.
   - Also move "30 test tapes, 10000 bootstrap resamples. No bot timed out, raised an exception or failed to start" out of the H1 and H3 captions. It is one sentence in Method, and it repeats on every chart.
4. **The replay caption explains the chart, but it sits about 450 px below it,** beside the readout paragraph (`1440-light-shock-controls.png`). Its key ("ringed, holding the best bid; outlined, selling, red inside the shock window") describes the badge strip, which is three blocks up. Fix: put a one-line key directly under the strip at 1440, the same as on phones ("Ringed: holds the best bid. Red outline: selling now", `390-light-shock-book.png`). The margin keeps only the source sentence.
5. **The margin speaks in two typographic voices.** The E3 note in "How they were made" and the twins block use Newsreader at about 15 px with a large grey "Exploratory." run-in (`1440-light-made.png`). Every other margin note is Schibsted 13 px. Pick one voice for the margin. Findings belong in the body column and sources in the margin: move the E3 sentence into the intro paragraph as its last sentence, and set the margin in caption style.
6. **The replication chart re-plots three pre-registered rows** ("Persona card (primary)", "Classic designs", "Neutral prompt (primary)"; `1440-light-h3-chart-replicate.png`). The primary numbers appear twice, at equal weight, in two figures, one of which is exploratory.
   - Keep only the new pools. On the "40 new sessions" row, draw the pre-registered pool's 0.75 as a hollow reference tick labelled "pre-registered 0.75". Do the same for the reference rows of the 20-bot group (P01–P20 and N01–N20 as ticks on the rows they anchor).
   - This saves about 70 px and makes the whole figure visibly new data.
   - "Persona card, claude-haiku-5-5: 14.0 of 15": the caption does not say why 5 of 20 Haiku bots are excluded, and n = 15 is not size-matched with the 20-bot rows. Add the reason from data (lead: failed validation or never traded?).
7. **Promote the sandbox-fix note out of the margin.** It is a deviation that cut the primary H3 effect from +14.2 to +9.0 points (−37%), and it is set in 13 px grey beside Method (`1440-light-replicate-method.png`). Put one sentence in the main Method column: "A sandbox bug found after pre-registration silenced two persona bots; all primary numbers come from the re-run after the fix (H3 effect +14.2 → +9.0 points; verdicts unchanged; DEVIATIONS.md)". The detail can stay in the margin.
8. **Point from H3 to the replication.** A reader who stops at H3 never learns that the same cards in new sessions gave +0.33 points, not +8.99. Add one labelled sentence at the end of the H3 exploratory paragraph: "With the same cards in forty new sessions the effect was +0.33 points (exploratory; see Does it replicate?)." This does not replace the verdict. It is the most decision-relevant caveat on the page.
9. **Cut the H3 exploratory paragraph from 10 lines to 5** (`1440-light-h3.png`). Move the classic-distress sentence ("no bids at all on 75 steps … scores as calm") and the median/mean 5%-steps sentence into the H3 caption. Keep the leave-one-out sentence, the "+5.5 to +13.0" range, "not additive" and the without-SPQ result in the paragraph.
10. **Hero dek: "Twenty-four of them trade as one"** overclaims. The pile comes from average linkage cut at correlation 0.5 (Method), and the pool's mean pairwise correlation is 0.49. A quant will ask "as one at ρ 0.5?". Write: "Twenty-four of them trade nearly alike (one cluster at correlation 0.5 or more)". If the lead can export the within-pile mean correlation, quote that instead.
11. **Phone length.** After removing the mixer the phone page is about 11,640 px. Two more cuts on phones only:
    - Put the replication chart's twenty-bot group behind "Show the twenty-bot pools" (about 350 px).
    - Show the H1 caption's Bonferroni and "no bot timed out" sentences only in Method (about 120 px).

### NICE
- The scrubber has no step number. The readout dropped "Step" in iteration 4, so nobody can tell which step they are on except from the paragraph. Print the step next to the "Step" label ("Step 1559"). It is one text node, and it is not a stat pair.
- Footer: "generated from run agg:e1-fix+e2-fix". The page also shows the stretch and mixer runs. Write "from the runs named in each caption".
- Twins: the bracket between LRQ and WMX in the margin is an empty U shape with no label (`1440-light-twins-shock.png`). Either label it "0.98" or delete it, because the sentence already says it.
- Replay strip at 1440: 29 badges at 33 px. Inside the shock window, five to eight of them carry red outlines at once (`1440-light-twins-shock.png`). At 1440, consider showing only the bots that traded in the last 10 steps plus the best-bid holder, as the phone does. The strip gets quieter and the badge device less wallpapered.
- The `1×/4×/16×` radios and the market radios sit on one row at 1440 with only spacing between them. Put "Speed" and "Market" labels in `--ink-2`, sentence case, so the two groups read as separate controls.

---

### What still looks generic
1. **The Tufte-sidenote layout.** A grey 13 px sans column on the right, with long body paragraphs on the left, is a recognisable template (tufte-css and every "distill-style" research page). It is not banned, but together with the paragraph walls the page now reads as a paper rendered to HTML more than as the pit-badge piece DESIGN.md describes. The fixes in SHOULD-3 to SHOULD-5 (overhanging notes, no findings in the margin, one voice) make it feel designed instead of defaulted. (`1440-light-full.png`)
2. **Paragraph walls below the replay.** The mixer lede is 11 lines at 1440 and 14 at 390. The H3 exploratory paragraph is 10 lines, the replication lede 7 and the replay paragraph 7. Each is honest, but together they make the back half a text column with small charts (`390-light-mixer.png`, `1440-light-h3.png`).
3. **Small default d3 dot plots with full grids** in the mixer (`1440-light-mixer.png`): 180 px tall, gridlines every 5%, and a single outlier at 14.7% sets the scale. This is the one figure on the page that looks auto-generated.
4. **The replay strip as a row of 29 coloured chips** under the chart (`1440-dark-shock.png`) reads like a tag list. See NICE.
5. **The "Exploratory, post-hoc." run-in** in larger grey type opens four paragraphs (twins, H1 subsets, H3, the E3 margin note). Inside a paragraph it is acceptable. As the first words of four blocks it is an eyebrow by repetition. For paragraphs, keep it at body size in italic, or move it to the end.

There are still no eyebrows above headings, no "A · B · C" strings, no arrows on buttons, no gradients, no shadows, no card grid, no scroll reveals and no monospace labels. The "→" in the fix note ("27.0 → 27.9") is a data arrow, not a button arrow, and it is fine.

### What to REMOVE (Phase 10: at least one this round; ranked)
1. **The mixer block from the story page** (MUST-1; about 766 px at 1440 and about 1,400 at 390), replaced by one sentence and a link. This alone puts 1440 at about **7,000 px** and 390 at about 11,640.
2. **The three duplicated pre-registered rows in the replication chart** (SHOULD-6; about 70 px), replaced by reference ticks.
3. **The mixer's recovery chart**, if the mixer stays in any form. No sentence uses it.
4. **The repeated "30 test tapes … No bot timed out …" caption sentences** on H1, H2 and H3 (SHOULD-3). Say it once in Method.
5. **The twins bracket** (NICE), and **the E3 margin note** as a separate block (fold it into the intro, SHOULD-5).
6. **On phones: the replication chart's twenty-bot group** behind a details element (SHOULD-11).

### Do the new side-column captions work?
- **Where they work:** the H1 and H3 charts at 1200 and 1440 (`1200-light-h1.png`, `1440-light-h3-chart-replicate.png`). The note is top-aligned with the chart and readable, all text passes AA, and the space was otherwise empty. The roughly 500 px saved at 1440 is real.
- **Where they fail:**
  - (a) Notes taller than their figure create holes (mixer about 130 px, H1 about 75 px).
  - (b) The replay caption is 450 px from the chart it explains.
  - (c) The margin holds findings (E3) in a different typeface from the captions.
  - (d) Nothing changes below 1180 px, so phones carry all the new copy. That is why 390 grew to 13,041.
- **Verdict:** keep the idea, and fix (a) to (c) with SHOULD-3 to SHOULD-5.

### Do the replication module and the mixer read as exploratory and secondary?
- **Replication: mostly yes.**
  - It comes after every pre-registered block, at the 19 px minor heading size, with "(exploratory, not pre-registered)" in the heading. The caption ends "These pools do not replace the pre-registered results above."
  - The 5b sentence ("did not recur … shrank rather than vanished", 4% of +8.99) is accurate and fair.
  - Weaknesses: it re-plots three primary rows at full weight (SHOULD-6), and H3 does not point to it (SHOULD-8).
- **Mixer: no.**
  - Its label is correct, but its position (inside the shock section, before Results), its length and its red marks give it more prominence than H2.
  - On a phone it is the biggest block between the replay and the first verdict (MUST-1).
- **H3 chart: no.** The exploratory rows are visually identical to the pre-registered rows (MUST-3).

### Mobile (390 / 360)
- There is no horizontal overflow at 360 (scrollWidth 360; only the code block scrolls inside its own box).
- The hero is good (`390-light-hero.png`, `390-dark-hero.png`). The plain-prompt field leaves about 60 px of empty space above and below its piles. That is acceptable.
- Breakage:
  - The replay legend overlaps the plot (MUST-4).
  - The H3 zero line runs through the labels (SHOULD-2).
- The replay chart is only about 200 px tall at 390. With the legend fixed, give it 240 px.
- Results start at y = 6,726 of 13,041 at 390: the first verdict is more than halfway down. Removing the mixer brings it to about 5,330.
- The replay order (chart, controls, readout, book, strip key, paragraph) is right (`390-light-shock-book.png`), and the strip links now come after the controls in tab order.

### Number and sentence audit (against `results/aggregate/tables.md` and `site/data`)
Everything on the page traces. I checked:
- **Hero and twins:** 3.6/40 and 6.4 (`closed_loop_neff.N` 6.41); 24-bot pile; 37 of 40 and 27.9; median activity 5%/45%; 69% at ≥ 50% activity; LRQ–WMX 0.98 and 13% token overlap; both in `buy_and_hold_like`.
- **E3 and replay:** E3 −0.55/−0.05/0.08 (666 pairs); replay seed 5022, gap −4.05% ((94.04+99.10)/2 = 96.57 against 100.64), 6.6% below value; peak owners SPQ 35 seeds (88.7%) and RTQ 3.
- **Mixer:** medians 2.2→3.1% (plain prompt) and 2.1–2.9% up to 40% then 14.7% at 90% (persona); runaway marks 4/4/4/5/4/1/2/6 = 30 of 180 (22 + 8); A1 2 of 50 (seeds 5005 and 5044).
- **H1 and H2:** H1 −0.39 to −0.38, 0.75/0.36, 0.70 when dividing by 40; H2 +0.66 [0.65, 0.66] and +0.47 [0.46, 0.49].
- **H3:** 11.30% vs 2.30%, +8.99 [5.51, 12.84], +9.38 [5.83, 13.29], Bonferroni survives.
- **Leave-one-out and diagnostics:** SPQ −0.01 [−0.29, 0.27], RTQ +4.30, PGX +4.46, others +5.5 to +13.0; 7.8 mean steps above 5% (median 0); without SPQ −0.60 [−0.72, −0.48]; 75 no-bid steps; 1,572 of 2,000; 5-step median +2.14; window −0.21.
- **Replication:** P2 0.69, P2 − C +0.33 [0.09, 0.58] (3.7% of +8.99), 0.18 → 0.27, 20-bot rows; same-card correlation 0.31 (median 0.17), different cards 0.01.
- **Fix note:** 27.0 → 27.9; +14.2 [9.7, 19.0] → +9.0 [5.5, 12.8].

Wrong or overclaiming:
- MUST-2: "one model in one month" and the 82 calls.
- SHOULD-10: "trade as one".
- The mixer's "crash depth" and the contradictory SPQ pair (MUST-1).

Nothing claims real markets, real money or live trading. Limits is explicit, and "in this simulator" appears in the headline.

Still open from round 2 (lead's call, launch blocker): `SITE_ORIGIN` and `meta.repo_url` are empty, so `og:image` is relative (the build warns) and the Method paragraph still says "not linked from this page yet". The page cannot do its second job, verify every number in two minutes, once deployed, until these are set.

### Quality-floor checklist
| Item | Result | Note |
|---|---|---|
| Responsive to 360 px, no horizontal overflow | **Pass** | scrollWidth 360. Mobile legend overlap (MUST-4) and zero-line collision (SHOULD-2) are layout bugs, not overflow |
| Visible keyboard focus | **Pass** | Global `:focus-visible` outline; badge rings on H3 rows (`1440-light-focus-h3-badge.png`); strip links are real `<a>` |
| `prefers-reduced-motion` | **Pass** | Sampled: badge transforms jump from grid to sorted with no intermediate positions; no slide |
| Text contrast AA | **Pass** | Scripted scan: 312 nodes in light (HTML and SVG chart text) and 206 in dark, 0 below AA |
| Light and dark via `prefers-color-scheme` | **Pass** | |
| Console errors | **Pass** | 0 errors, 0 warnings |
| Initial JS ≤ 200 KB gz | **Pass** | 50.0 KB initial, 58.6 KB all |
| Canvas replay, SVG badges | **Pass** | |
| No placeholder numbers; every number from `site/data` with a run ID | **Pass** | All traced (audit above) |
| One orchestrated motion only | **Pass** | Mixer is static now |
| Signal only for the shock and crash marks | **Pass** | Shock bar, in-window sell outlines and runaway triangles. The triangles are defensible, but they put red before Results (MUST-1) |
| No monospace small labels | **Pass** | Only bot code |
| Exploratory clearly secondary to pre-registered | **Fail** | Mixer placement (MUST-1); H3 exploratory rows drawn at equal weight (MUST-3) |
| Copy honest per CLAUDE.md | **Fail (minor)** | "one model in one month", call count (MUST-2); "trade as one" (SHOULD-10) |
| Verifiable from the page (repo links, og) | **Fail** | `repo_url` and `SITE_ORIGIN` empty (lead) |
| Page length proportionate | **Fail** | 7,768 at 1440 against 7,000; 13,041 at 390. Removal 1 alone gets 1440 to about 7,000 |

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
