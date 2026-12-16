# ONE MIND site: design critique

Newest iteration on top. Standard: `/DESIGN.md`. Honesty standard: `/CLAUDE.md` and the skeptic's review `reviews/phase-4.md`.

---

## Critique round 1 (16 December 2026): site iteration 2 on real data

Build: `npm run build` passes (JS 41.4 KB gz, CSS 3.7 KB gz). I served `dist/` with `vite preview`. The page is **11,481 px tall at 1440** and **15,796 px tall at 390**.

Screenshots are in `site/screenshots/critique-1/`:
`1440-light-full.png`, `1440-dark-full.png`, `390-light-full.png`, `390-dark-full.png`, `1440-light-hero-t0.png` (hero mid-motion), `1440-light-hero-final.png`, `390-light-hero.png`, `360-light-hero.png`, `1440-light-crash-playing.png` (replay running, step 1541), `1440-light-crash-zoom.png`, `390-light-crash.png`, `1440-focus-tab2.png`, `1440-focus-tab6.png`, `1440-focus-crash-radio.png`, `1440-reduced-motion-t2s.png`.

### The one memorable thing
**The grey 24-bot pile** ("N40, 24 bots") next to forty coloured persona badges (`1440-light-hero-final.png`). It is the only image on the page that tells the story without words. Keep it and make everything else serve it.

The weak half is the **persona field's motion**. It goes from a slightly jittered grid to a tidy grid (`1440-light-hero-t0.png` → `1440-light-hero-final.png`). That reads as tidying up, not as a result. The only visible change on the persona side is the "never traded" pile, and that is the least interesting fact about it.

### Honesty: copy that conflicts with CLAUDE.md and the skeptic's review
These come first because they outrank design. The pre-registered labels are correct and stay. The *interpretation* around them overclaims in eight places.

| # | Where (as rendered) | Problem | What the copy must say |
|---|---|---|---|
| H-a | Hero h1: "Without a persona, forty AI-written trading bots behaved like about four minds." | 3.6 is the open-loop (shadow-fill) number. Closed-loop it is 6.4 of 40 (M3). The headline also lacks "in this simulator", and the headline is the part people share. | Give the range, or state both numbers in the dek, e.g. "…behaved like four to six independent traders in this simulator". 3.6 and 6.4 are both in `e1.json` / `e2.json closed_loop_neff`. |
| H-b | Hero dek: "bots written for forty different personas spread out: the 36 that traded behaved like 27.0 independent minds" | M2: P's diversity comes mostly from bots that trade rarely or once, at different times. Among bots active in ≥ 50% of bins, P is not more diverse than size-matched classic subsets. | "…27.0 minds among the 36 that traded, mostly because many of them trade rarely and at different times." The ≥ 50% subset result needs an `e1-subsets` export into `site/data` before the page can quote it. |
| H-c | Hero dek: "more than forty classic hand-built strategies (14.6)" | Pool C is 8 designs × 5 parameter settings, coded by the author. "Forty strategies" overstates C's own variety and so flatters the comparison. | "eight classic strategy designs at five settings each". |
| H-d | Hero dek: "Markets full of persona bots also fell further from fair value after the same sell shock." Results h3: "markets of persona bots crashed harder". Section title "The crash", button "Play the crash". | M1: about 98% of the H3 effect comes from **one bot, P40 (SPQ, the floor specialist)**. Its volatility-spaced deep bids become the best bid when the shock empties the book, so the midpoint spikes for **typically one step**. Without P40, P − C is +0.003 [0.000, 0.007]. The time-averaged gap is *not* larger for P. "Crashed harder" describes something the data do not show. | Keep "supported on both", and in the same sentence, at the same size: "the price briefly (typically for one step) printed far below value, almost entirely because of one bot's deep bids". Rename the section "The sell shock" and the button "Play the shock". The LOO numbers need an `e2-loo` export into `e2.json` first: every number must come from `site/data`. |
| H-e | Crash replay default (seed 5000, playhead at step 1705), the zoom label "ANQ, GLZ and RNJ sell 211", and the paragraph "Five steps earlier… ANQ, GLZ and RNJ sold 211 shares…" | Seed 5000's peak comes after the shock and is atypical (49 of 50 P peaks fall inside steps 1500–1599). The label implies a synchronized-selling mechanism, which the skeptic demoted. The ladder in this very frame shows bids at 79.56 / 63.74 / 40.01 under an ask of 100.09, which looks like the P40 deep ladder. The page points at the sellers instead of the bid that sets the price. | Default to a typical seed whose peak falls inside the shock window. Label the best bid's owner at the peak ("SPQ's deep bid sets the price"). The lead must add `best_bid_owner` per step to `replay_*.json`. Remove the "sell 211" label. |
| H-f | Exploratory block: "Our reading, also exploratory: a few bots selling at once into a thin bid side, as in the replay above, does much of the damage." | Leave-one-out contradicts this. P40 is not even among the top-10 taker sellers in `e2.json diagnostics`; it is a passive bidder. | Delete the sentence. Replace it with the P40 finding once it is exported. |
| H-g | Same block: "steps with one side of the book empty were more frequent in classic-design markets (104.8 vs 12.4), so an empty book side alone does not explain the difference." | This reads the evidence backwards. In C markets the bid side is empty on 75.4 steps per seed and C fills only 1,572 of 2,000 shock shares. On a no-bid step the midpoint snaps to the ask, so the pre-registered metric scores C's distress as calm. | "Classic markets lost their bid side for 75 steps per seed on average and filled 1,572 of 2,000 shock shares. The pre-registered measure does not register that." Both numbers are **already in `e2.json`** (`no_bid_steps_mean`, `shock_filled_mean`). |
| H-h | Exploratory chart row "Last trade price +41.3 pts" | m5: these are 1-share prints against P40's deep bids, so the number is meaningless. As the largest number in the chart it draws the eye. | Remove the row. |
| H-i | Hidden twins: "Behavior correlation 0.98; their code shares 13% of its tokens" | It does not say what the shared behaviour is. Both bots buy the maximum in the first bin of every tape and then hold (M2). | "Both buy the maximum at the start of every tape and then hold; their code shares 13% of its tokens." |
| H-j | Every CI ("0.65 to 0.66", "−0.39 to −0.38") | m1: these are conditional on these 40 bots. Re-drawing the bots would move them far more. | Add "conditional on these 40 bots" once in the Results lede and in each verdict caption. |

Placeholders and unsourced numbers: none found. Every number I checked traces to `site/data/*.json` (`meta.json` calls 82 / cap 120, `e1.json` 26.99 / 3.63 / 14.59, `e2.json` closed loop 22.66 / 6.41 / 11.14, diagnostics 104.82 / 12.42). No copy claims real markets or real money; the Limits paragraph is good. "Crash" is the nearest thing to an overclaim (H-d).

### What looks generic or template-like
1. **Monospace small labels.** Every caption sets file names (`e1.json`, `replay_P.json`, `e2.json (diagnostics)`) in 11 px `ui-monospace`. That is the exact tell DESIGN.md bans. DESIGN_NOTES said only bot code would be monospace. See `1440-light-full.png` (captions throughout).
2. **The crash readout looks like a terminal.** "Step 1705 · Price 89.83 · Gap −11.82%" in Schibsted with `tnum` spaces out the decimal point ("−11 .82%"), which reads as a dashboard stat strip. See `1440-light-crash-zoom.png`. DESIGN_NOTES itself records that Schibsted's tnum does this.
3. **Results is a wall of sentence-headings.** Six h3s, each three or four lines at the same size and weight (H1, H2, closed-loop, H3, exploratory diagnostics, E3). Pre-registered verdicts, sensitivity checks and exploratory items all look equally important, and that makes the page read like a generated report. See `1440-light-full.png`, Results section.
4. **Rule text repeated in every caption** ("Pre-registered as H3; rule: supported if the 95% CI of mean (P − C) in max |mid − F|/F after the shock lies entirely above 0…"). It reads like boilerplate. Nobody reads it four times.
5. **The H3 / H3b twin columns** have two near-identical paragraphs side by side. That is a template two-up, not a design decision.
6. **The sensitivity table on a phone**: three columns with CIs wrapping onto three lines per cell. A spreadsheet pasted into an essay. See `390-light-full.png`.
7. **The trait table** (8 rows of Spearman values) is analysis output, not communication.

There are no eyebrows, no "A · B · C" strings, no arrows on buttons, no gradients, no shadows and no card grid. Colours and type follow the plan.

### Colour
- **Signal red is used decoratively in the replay.** The fill between price and fundamental value is Signal-tinted across the whole window, including the ordinary pre-shock noise at steps 1250–1450 and after 1750 (`1440-light-crash-playing.png`; classic market in `1440-focus-crash-radio.png`). DESIGN.md allows Signal only for the crash. The legend item "Sell shock and gap" also merges two things.
- **The badge strip turns into a red heatmap.** At rest 8 of 26 persona badges are solid or pink Signal; in the classic market it is 11 of 37 (`1440-focus-crash-radio.png`). Signal becomes the dominant colour of the section, and the decaying pink fills put dark letters on pink.
- Dark mode: the dimmed "never traded" badge (POQ) puts `#55626E` letters on a plate at 45% opacity over Night, which works out to well under 3:1. This is minor because the badge is a graphic, but its letters are the label.

### Hierarchy and typography
- The hero dek carries three findings (persona diversity, the pre-registered reversal, the crash). For a ten-second read it needs one. The crash belongs in the crash section.
- The hero caption is eight lines of 13 px under the fields (`1440-light-hero-final.png`), and the hero then ends in about 170 px of dead space before "How they were made".
- "Show them unsorted" floats at the far right, detached from both fields.
- The H2 heading ("Personas did buy diversity…") sits next to the bold label "**contradicted**". A skimmer sees what looks like a win labelled "contradicted". Say what was predicted: "contradicted (we predicted personas would add no diversity)".
- The H1 chart has a short vertical mark at 1.0 on each row (the time-shuffled null). It is explained only in the caption; label it in the chart ("shuffled").
- Section spacing is about 200 px everywhere. With 13 blocks, that alone adds about 2,500 px.

### Mobile (390 / 360)
- No horizontal overflow at 360 in either mode (scrollWidth = 360).
- Hero: the persona badges are about 32 px wide with roughly 9 px letters. The grey pile is visible at 844 px, but its summary sentence is below the fold (`390-light-hero.png`).
- Crash: the chart, the order book and the controls never fit on screen together. The order book (170 px) sits between the chart and Play, so you press Play and watch the order book (`390-light-crash.png`).
- The sensitivity table is unreadable (see generic #6). The page is 15,800 px: roughly 19 screens of scrolling for a LinkedIn reader.

### What to remove (target: at most 7,000 px at 1440)
1. **The trait table** (E3). Replace it with one sentence ("Horizon on the card predicted activity, ρ −0.54; risk predicted almost nothing"), or put it behind `<details>`.
2. **The code-vs-behaviour scatter.** Keep its one-sentence finding ("similar code did not mean similar behaviour, ρ 0.09") and drop the 500 px chart, or shrink it to the width of the text column.
3. **The standalone closed-loop block** (heading, paragraph, chart). Draw the closed-loop values as hollow dots on the H1 chart ("on test tapes" vs "inside the crash markets"), and quote 6.4 in the hero and H2 text.
4. **The H3/H3b two-up.** Use one sentence for both verdicts, one difference chart with two rows, and the per-seed dot strip. The strip is the most honest chart on the page: it shows the persona seeds scattered out to 60% while the others sit at 2–3%. Keep it.
5. **The exploratory diagnostics block as written** (VWAP / last-trade chart, concentration paragraph, the "one check cuts the other way" sentence). Replace it with the P40 finding: one sentence plus a two-row chart (P − C as run, and P − C without SPQ).
6. **Rule text in captions.** Move it into one "How verdicts were assigned" paragraph under Method.
7. **The second paragraph of the Results intro** (repeats Method's N_eff explanation) and the commit hash in the Results intro (Method already has it).
8. **Hidden twins as its own section.** Fold it into "How they were made" as one honest sentence, the Signal bracket and the "Compare their code" button.
9. **The Previous/Next buttons** in the code viewer (they duplicate the select).
10. **The sensitivity table's "bots in the matrix" sub-lines.** Put the whole table behind `<details>` titled "Four pre-registered sensitivity analyses (verdicts unchanged)". It is still reported and never called exploratory.

### Top 10 fixes, ranked by impact (each about 30 minutes or less)
1. **Rewrite the hero dek and the H3 sentence for M1 (H-d).** H3 sentence: "Supported on both pre-registered measures. Almost all of the difference comes from one bot, SPQ, whose deep bids become the best price when the shock empties the book, and the gap typically lasts one step." The hero dek drops the crash clause. Ask the lead to export `e2-loo` (with/without P40, P − C, CI) and the rolling-median and time-average measures into `e2.json`, then render those numbers. Until then the sentence can name the mechanism without numbers. (`src/copy.ts:176`, `:328`.)
2. **Headline magnitude (H-a).** Use the open- and closed-loop counts: "Without a persona, forty AI-written trading bots behaved like four to six minds in this simulator." Compute "four" and "six" from `e1.pools.N.neff` and `e2.closed_loop_neff.pools.N.neff`. Add "Bots written by claude-opus-5-5 in December 2026" to the dek from `meta.json`.
3. **Rename "The crash".** Section "The sell shock", button "Play the shock", H3 heading "After the same sell shock, persona-bot markets showed a larger price gap on both pre-registered measures". Delete "crashed harder" everywhere.
4. **Fix the replay default and labels (H-e).** Default seed: the P seed whose max_dev is closest to the P median *and* whose peak falls in 1500–1599 (pick it from `per_seed_max_dev_by_seed` plus the replay; the lead may need to export that replay). Remove the "ANQ, GLZ and RNJ sell 211" label. Once `best_bid_owner` exists in the replay, label the peak with the owning badge.
5. **Put C's hidden distress next to H3 now (H-g).** One line under the H3 chart: "Classic markets had no bids on 75 steps per seed and filled 1,572 of 2,000 shock shares; the pre-registered measure scores that as calm." Use `e2.pools.*.shock_filled_mean` and `diagnostics.per_pool.*.no_bid_steps_mean`, which are already in the data. Delete the "one check cuts the other way" sentence and the "our reading" sentence (H-f), and remove the last-trade row (H-h).
6. **Cut the Results length.** Do removals 3, 4, 6, 7 and 10 above, and drop section spacing from about 200 px to 120 px. Verdict h3s keep their size. Sensitivity and exploratory headings drop to 19 px Schibsted 600 and one line each, so the three pre-registered answers are visibly the spine.
7. **Stop decorative Signal in the replay.** Fill the price–F gap in Slate at about 20% opacity. Keep Signal only for the shock band (1500–1599) and for the moment a badge sells, which should be an outline pulse that decays within about 300 ms, not a fill that lingers as pink. Split the legend into "Sell shock" and "Gap from value".
8. **Drop monospace from captions; un-tabular the readout.** Remove `code` styling inside `.cap` (file names in Schibsted, as run IDs already are). Set the crash readout in Newsreader, whose figures are already tabular, or Schibsted without `tnum`.
9. **Honest twins and H2 framing (H-i, H2 heading).** Twins: "Both buy the maximum at the start of every tape and then hold." H2: "Pre-registered verdict: **contradicted**. We had predicted personas would add no diversity; they added at least the margin, both on test tapes (0.75 vs 0.09) and inside the crash markets (0.61 vs 0.16)." Add "conditional on these 40 bots" to the Results lede (H-j). H1: add "much of the gap comes from persona bots that trade rarely" (H-b, H-c).
10. **Phone crash layout and hero tail.** Below 640 px, order the replay as chart → controls → readout → order book. Collapse the hero caption to two lines and move the clustering method to Method. Left-align "Show them unsorted" under the fields. Add `og:title`, `og:description` and an `og:image` cropped from `1440-light-hero-final.png` (the grey pile): this audience arrives from LinkedIn, and there is no share card today. Set `meta.json repo_url` (lead), because the footer "repository" and every Method link are relative and will break on Vercel.

### Quality-floor checklist
| Item | Result | Note |
|---|---|---|
| Responsive to 360 px, no horizontal overflow | **Pass** | scrollWidth 360 in light and dark (`360-light-hero.png`) |
| Visible keyboard focus | **Pass** | 2 px ink outline on buttons, links, select, radios and range. Badges use a stroke ring (`1440-focus-tab2.png`, `1440-focus-crash-radio.png`). The badge fields are one tab stop each, which is good. Minor: the skip link targets `#main`, which starts at the hero, so it skips nothing. |
| `prefers-reduced-motion` replaces the merge with a crossfade | **Pass** | Final layout is stable by 2 s with no slide (`1440-reduced-motion-t2s.png`). I did not verify the crossfade frame by frame. |
| Text contrast AA | **Pass (light), pass with one exception (dark)** | Automated scan: no text below 4.5:1 in light. In dark, the dimmed "never traded" badge letters sit on a 45%-opacity plate and fall well below 3:1. |
| Light and dark via `prefers-color-scheme` | **Pass** | `1440-dark-full.png`, `390-dark-full.png` |
| Console errors | **Pass** | 0 errors and 0 warnings across all loads |
| Initial JS ≤ 200 KB gz | **Pass** | 41.4 KB |
| Canvas replay, SVG badges | **Pass** | |
| No placeholder numbers; every number from `site/data` | **Pass** | All checked values trace to data files |
| One orchestrated motion only | **Pass** | No scroll reveals |
| Signal only for the crash and clones | **Fail** | Gap fill tints normal noise; seller badges linger as pink fills |
| No monospace small labels | **Fail** | File names in 11 px monospace in every caption |
| Copy honest per CLAUDE.md / phase-4 review | **Fail** | H-a to H-j above, chiefly the crash framing (M1), the open-loop-only "four minds" (M3), and missing "conditional on these bots" |
| Page length proportionate to the job | **Fail** | 11,481 px at 1440 and 15,796 px at 390. The ten-second job is done by the hero; the two-minute verification job is buried under about 7,000 px of results |
