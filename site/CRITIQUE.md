# ONE MIND site: design critique

Newest round on top. Standard: `/DESIGN.md`. Honesty standard: `/CLAUDE.md` and the skeptic's review `reviews/phase-4.md`.

---

## Sprint round 3 (final), 19 December 2026: commit e0e459a (true missing-data copy, selection apart from focus, per-route data)

This is the last round of the time-box. No design round follows, so this entry records where the design stands and what the owner should know before publishing. Anything under "Open issues" is **not fixed in this sprint**.

Scope: the story page's first screen and the paragraphs under it; load, Replay and the reduced-motion crossfade; readout on hover, focus and tap; the data-fails and script-fails states; `public/og.png`; and a regression pass over `#v2` and `#scanner`.

Build and shots:
- Build: `npm run build` (JS 91.1 KB gz, CSS 8.3 KB gz, check-dist passes). Served with `vite preview` on port 4450.
- Shot in Chromium and Firefox with `scripts/shoot-hero.mjs` plus a scratch script. I skipped WebKit; the designer's WebKit shots are in `screenshots/sprint-r3/`.
- Viewport PNGs are in `site/screenshots/critique-sprint-3/`:
  - `hero-{1440,1024,768,390,360}-{light,dark}-fold.png` and `hero-firefox-{1440,390}-*`
  - `load-{1440,390}-{0300..2400}ms.png` (real wall-clock times, within 6 ms), `replay-{1440,390}-{250,700}ms.png`
  - `reduced-load-1440-*`, `reduced-replay-1440-200ms.png`, `reduced-1440-light-fold.png`
  - `readout-hover-1440x820-*`, `readout-tap-{plain,persona}-390x664-*`
  - `focus-1440-tab{1..6}.png`, `focus-caption-1440-light.png`
  - `data-fails-e1-{1440,390}-light.png`, `script-fails-1440-light.png`
  - `below-{1440,360}-{1,2}.png`, `v2-*`, `scanner-*`
  - `og-550.png`, `og-300.png`: the share image scaled to LinkedIn feed and small-thumbnail widths

Checks:
- **Overflow:** none. scrollWidth equals the viewport width on the story page, `#v2` and `#scanner` at 1440, 1024, 768, 390 and 360.
- **Console:** 0 errors or warnings in Chromium and Firefox on all three routes. The only failures are the requests I aborted on purpose.
- **CLS:** 0 at all five widths, 0 under throttling (desktop and 4×-CPU mobile), and 0 on `/#v2`, `/#scanner` and `/#bot/P/P01`. Throttled first-screen readiness is about 1.25 s on desktop and 1.37 s on mobile.
- **Per-route data:** `#v2` fetches e1, meta, personas, e2 and v2 only; bots.json, the replays, e3 and stretch are not requested. `#scanner` adds scanner.json. Bot pages add explorer.json and bots.json.
- **Contrast (AA):**
  - Light: ink on Fog 12.31:1; `--ink-2` (Replay, source line, caption, figure labels, dashed letters) 5.07:1.
  - Dark: 12.61:1 and 5.15:1.
  - Every text style on the first screen and the caption passes.
- **Reduced motion:** a crossfade (`reduced-load-1440-0600ms.png`), and `document.getAnimations()` is 0, also after Replay.
- **Keyboard:** every stop shows a ring. Tab order: skip link, Replay, N01, PZK, "Open PZK's page", e1.json, then the caption links.
- **Copy rules:** "bins" is gone from the rendered text. There is no "→" on any button; the five arrows are in before → after prose in Method. There is no " · " string and no monospace outside code. Uppercase appears only in badges, FLSH and the file names PREREGISTRATION and DEVIATIONS. Signal red is not used in the hero.
- **Numbers:**
  - N stacks are 24/10/4/1/1. N neff is 3.629 (CI 3.537 to 3.727, shown as 3.54 to 3.73). P is 27.85 of 37 included. Activity-weighted: 5.354 / 3.566 / 6.750. e2-fix gives 6.4.
  - The 3-stack (P16, P24, P39) and the 2-stack (P25, P33) match `e1.points`. Every pair inside them correlates at 0.509 or more.
  - One readout sentence is not supported by the data; see Open issues, honesty 1.
- **OG:** `og:image` and `og:url` are absolute (`https://one-mind-lac.vercel.app/og.png`), and `og:title` equals the headline. `dist/og.png` is byte-identical to `public/og.png`. At 300 px wide the headline still reads (`og-300.png`).
- **Not re-run by me:** Lighthouse (the designer's table in `DESIGN_NOTES.md` reports 91 to 100 on every route and preset) and axe.

### The one memorable thing
**A tall grey tower of 24 identical badges, standing on the same floor line as a field of colored persona badges that mostly stand alone. At load, forty separate grey badges fall into that tower.** The pit badge is the one device, and the sprint finally made it carry the argument instead of decorating it.
- **1440, 1024 and 768: lands in one glance** (`hero-1440-light-fold.png`, `hero-1024-dark-fold.png`, `hero-768-light-fold.png`).
  - Both sides use one badge size (55×38 at 1440), one stack offset, one floor and one label style.
  - The 24-tower is exactly as tall as the persona field, and it is on the left, read first.
  - The opening frame is two matching 8×5 grids, one grey and one colored (`load-1440-0300ms.png`). That says "same request, forty times" before a word is read. By about 1.3 s the grey grid has fallen into five stacks (`load-1440-1300ms.png`).
- **390 and 360: lands for the plain side, half-lands for the comparison** (`hero-390-light-fold.png`, `hero-360-dark-fold.png`).
  - The tower is the first screen, with no readout in the way.
  - Three persona rows stand above an 844 px fold (measured), up from one row in round 2.
  - The persona floor row (its two stacks and the three never-traded badges) is still below the fold, so a phone never shows both floors at once. That is the cost of stacking the sides, and I accept it.

### What still looks generic
1. **The persona field is an even 8×4 grid of keycaps with wide gaps between rows** (`hero-1440-light-fold.png`: 38 px badges on a 70 px row pitch).
   - The gap is solved so that the field matches the tower's height. That is clever, but the result reads as a keyboard or an emoji picker, not as forty traders.
   - It also carries no information beyond "not stacked". The before version at least grouped the personas by how much they traded (`sprint-before/hero-chromium-1440-light-fold.png`). That signal is gone from the first screen, and it matters for honesty (Open issues, honesty 2).
2. **The plain side's back badges still read as a filing-cabinet ladder.** White strips every 13 px, and only the front badge reads as a badge (`hero-1440-dark-fold.png`, `hero-360-dark-fold.png`). The brief asks for this encoding; it is polish, and it is unchanged.
3. **Below the fold is still a memo** (`below-1440-1.png`, `below-360-1.png`).
   - Three serif paragraphs with a parenthesis in almost every sentence.
   - Then a 13 px grey caption that repeats the legend ("grey badges have no persona, dashed ones never traded") and the run IDs the paragraphs already carry.
   - "How they were made" opens with one 9-line paragraph holding five statistics.
4. **A persona's readout still appears under the plain side's title** at 1024 and wider. Hover LTZ (x 790) and its biography is printed at x 240 to 680 (`readout-hover-1440x820-light.png`, `focus-1440-tab4.png`). The ring now ties the two together, and only when the reader asked. It is acceptable, not good.
5. **`#v2` opens with the opposite of the hero's discipline** (`v2-1440-light-fold.png`, `v2-390-dark-fold.png`).
   - Two lead paragraphs hold about sixteen numbers (25.5, 6.8, 39.0, 65%, 34 of 40, 1 of 40, 49%, 2.00% against 1.99%, 2000, 1104 against 1478, 271 against 174) before any figure.
   - The interval chart has a 25-line grey caption beside it (`v2-1440-light-scroll1.png`).
   - Nothing changed here in the sprint; it is not a regression, but a stranger arriving from "Read part 2" meets a wall.
6. **`#scanner` is a standard dashboard sidebar:** a select, a search input and two text tabs over a ranked list (`scanner-1440-light-fold.png`). It works and stays quiet. Only the badge next to the bot name keeps the identity.
7. **Failure states are true now, but bare.**
   - When e1.json fails, the left half is 300 px of empty Fog with a left-ruled callout box, the one blockquote-style "note" on the site (`data-fails-e1-1440-light.png`).
   - When the script fails, the shell is a stale headline over four bare section heads (`script-fails-1440-light.png`).

### What to remove
These are recommendations for after the sprint; none was applied.
1. **Remove the grey caption under the three paragraphs** ("Each badge is one bot in this simulator; grey badges have no persona, dashed ones never traded. Also from e1.json, runs e1-subsets-fix, e1-activity; e2.json, run e2-fix. Badges from personas.json. Every bot has its own page.").
   - It is the second provenance line for one figure.
   - Its legend repeats the side titles and the "never traded" label, and its run IDs are already inline in the paragraphs.
   - Move its three file links (e2.json, personas.json, "Every bot has its own page") into the source line under the floor. That line would read: "From e1.json, run e1-fix (pre-registered); e2.json; personas.json. In this simulator."
2. **Remove the second lead paragraph from `#v2`'s first screen** (the price-response and crash-test numbers). Put it under the crash-test figure it describes. That leaves the Part 2 first screen with one paragraph and one headline number, the same discipline the owner asked for on Part 1.
3. **Remove the left-ruled callout box in the data-fails state.** Set "The plain-prompt bots did not load (site/data/e1.json)." as a plain line in `--ink-2` at the top of the empty side. The callout is the only boxed note on the site.

### Round 2 items
Must fix:
1. **Missing-data copy is true: landed.**
   - The dek reads "The results file did not load, so this page cannot show the measurement. The study's numbers are in the paper (PDF) and the repository." (`data-fails-e1-1440-light.png`).
   - The source line says the file did not load.
   - The script-fails shell says "The figure did not load" with the same two links (`script-fails-1440-light.png`).
   - Residue: in the data-fails state the never-traded personas are drawn as traded (Open issues, honesty 4), and the shell headline is stale (layout 4).
2. **Selection is not focus: landed.** 0 rings on load, 1 after the third Tab (`focus-1440-tab3.png`).
3. **Phones: no pre-filled readouts: landed.** The readout is empty until a tap, and three persona rows stand above the 844 px fold (`hero-390-light-fold.png`).
4. **Focus order matches the picture: landed.** Skip link, Replay, N01, PZK, "Open PZK's page", then e1.json in the source line (`focus-1440-tab1..6.png`).
5. **Caption link ring: landed.** The ring clears the line above (`focus-caption-1440-light.png`).
6. **One serif paragraph in the readout: landed.** Bold ID, one ink paragraph with the quote in italic, then the link (`readout-hover-1440x820-light.png`).
7. **Five stacks split out: landed.** It is a two-sentence paragraph of its own, with "(the participation ratio)" (`below-1440-1.png`).
8. **Polish: partly.**
   - The model name no longer breaks at its hyphens (`v2-1440-light-fold.png`, line 5).
   - At 768 the readout sits above the source line.
   - But the 768 readout ends on a one-word line, "alike." (`hero-768-light-fold.png`).

Removals:
1. **Pre-filled readouts on phones: landed.**
2. **Selection ring on load: landed** at every width.
3. **The readout's grey sans stats style: landed.** Five type treatments became three.

### Owner's seven items, before → after
1. **One encoding: landed.**
   - Before: persona badges in three activity groups with "bins" sub-labels, next to slanted grey shapes at a different scale (`sprint-before/hero-chromium-1440-light-fold.png`).
   - After: one badge size, one stack offset and one floor for both sides (`critique-sprint-3/hero-1440-light-fold.png`).
   - On phones the sides stack vertically, each with its own floor (`sprint-before/hero-chromium-390-light-fold.png` → `critique-sprint-3/hero-390-light-fold.png`).
2. **Plain side as the punchline: landed.**
   - Before: a slanted grey parallelogram about 110 px tall, on the right, with about 70 px of empty space above it and 100 px below (`sprint-before/hero-chromium-1440-light-fold.png`).
   - After: a vertical, countable tower of 24 badges, 319 px tall and exactly the persona field's height, on the left and read first (`critique-sprint-3/hero-1440-light-fold.png`).
3. **One motion, with a crossfade under reduced motion: landed.**
   - Before: slanted piles and a "Show them unsorted" button (`sprint-before/hero-chromium-1440-light-fold.png`). There is no before motion capture.
   - After: forty separate badges fall into five stacks by about 1.3 s (`critique-sprint-3/load-1440-0300ms.png` → `load-1440-1300ms.png`). Replay repeats it (`replay-1440-250ms.png`).
   - Reduced motion gives a crossfade with 0 animations (`reduced-load-1440-0600ms.png`). There is no other ambient motion.
4. **Short headline written from the data: landed.**
   - Before: "Without a persona, forty AI-written trading bots behaved like four to six minds in this simulator." (three lines, `sprint-before/hero-chromium-1440-light-fold.png`).
   - After: "Ask an AI for a trading bot forty times. You get about four." It is gated in code on the rounded CI. The model, "December 2026" and "In this simulator" are in the subhead (`critique-sprint-3/hero-1440-light-fold.png`). Wording caveat: Open issues, honesty 3.
5. **One number on the first screen: landed.**
   - Before: the dek carried 24, 0.5, 3.6, 40 and 6.4, plus "pre-registered" (`sprint-before/hero-chromium-1440-light-fold.png`).
   - After: the dek carries only 3.6. The stack counts are figure labels, and 24, the CI, 6.4 and the run detail are below the fold (`critique-sprint-3/hero-1440-light-fold.png`, `below-1440-1.png`).
6. **Bugs: landed.**
   - The stray pill is not in the designer's WebKit shots (`sprint-r3/hero-webkit-1440-light-fold.png`) or in mine.
   - The clipped panel is gone: the readout sits inside the chart and shows in full (`sprint-before/hero-webkit-1440-light-fold.png` → `critique-sprint-3/readout-hover-1440x820-light.png`).
   - The floating outlined "Show them unsorted" button became an underlined "Replay" on the plain side's title line (`critique-sprint-3/hero-1440-light-fold.png`).
   - "bins" ("Trade in half the bins or more") appears 0 times in the rendered text.
7. **OG image legible as a LinkedIn thumbnail: landed.**
   - Same picture, with the new headline.
   - At 550 px, "24 alike" and the stacks read. At 300 px the headline still reads, and "In this simulator", the model and the date sit in the footer line (`critique-sprint-3/og-550.png`, `og-300.png`).
   - There is no "before" OG in `sprint-before/`; the nearest earlier capture is `sprint-r1/og-550.png`.

### Open issues for the owner (not fixed in this sprint)
Honesty first:
1. **One readout sentence is false by the site's own definition.**
   - SPQ (P40) stands alone, and its readout says "No other bot in its pool trades like it." (aria-label: "trades like no other bot in its pool").
   - In `e1.json` `corr_P`, SPQ correlates **0.577** with PNZ (P39), which is above the 0.5 that the page calls "trade alike". Average linkage left SPQ out of the VGQ stack because its mean correlation with P16, P24 and P39 is 0.45.
   - The copy is in `src/hero.ts` lines 466 and 507. Say what the cut says, e.g. "It joins no stack at the 0.5 cut."
   - I could not check N09 and N24 ("alone"), because e1.json has no N correlation matrix. The same wording applies to them.
2. **The first screen shows the persona side as more diverse than the study's own follow-up finds.**
   - Thirty-two colored badges standing alone read as thirty-two independent traders.
   - The caveat sits two paragraphs below the fold: the median persona bot changed position in only 5% of ten-step stretches, and activity-weighted the personas are worth 5.4 minds against 3.6.
   - The pre-registered result (P more diverse than N, H2 contradicted) does back the picture, so it is not false. But a LinkedIn reader will take away "personas fix it", and the exploratory analysis undercuts that.
   - The before version encoded activity; this one does not. Cheapest fix: one data-written clause in the persona title, e.g. "…a different trader persona; most rarely trade."
3. **"Ask an AI"** generalizes one model in one month to "an AI". The subhead, og:description and the OG footer all name claude-opus-5-5, December 2026 and the simulator, so it is defensible. It is the owner's own wording; publish it knowingly.
4. **Data-fails state: GVQ, RTQ and TBZ (P10, P28, P29, never traded) are drawn as solid persona badges standing alone**, because "never traded" comes from e1.json. In that state the figure implies they traded (`data-fails-e1-1440-light.png`). Draw persona bots with a null cluster as dashed, or drop the persona stacks when e1.json fails.
5. **Near-duplicate numbers across pages.**
   - The story page says "5.4 minds, against 3.6" (e1 test tapes).
   - `#v2`'s chart says "P, persona bots (part 1) 5.3 of 8.8" and "N 3.5 of 39.5" (v2 held-out tapes).
   - Both are sourced, and the difference is explained only in the caption. Expect the question in an interview.

Accessibility:
1. **Phones show two readouts at once:** tapping a persona badge after a plain one leaves the plain readout open (`readout-tap-persona-390x664-dark.png`, top).
2. **Not tested:** forced-colors / Windows High Contrast. The badge focus ring is drawn in SVG with CSS `outline: none`, so check that it survives forced colors.

Layout:
1. **Phones never show both floors on one screen** (`hero-390-light-fold.png`). Accepted.
2. **A persona's readout appears under the plain side's title** at 1024+ (`readout-hover-1440x820-light.png`).
3. **At 768:**
   - the readout's last line is the single word "alike." (`hero-768-light-fold.png`);
   - persona badges are 36×25 px, with letters about 9 px tall.
4. **Script-fails shell:** the stale headline "One model, many personas." sits over bare section heads (`script-fails-1440-light.png`). The sentence is true; the page is hollow.
5. **`#v2`'s number-packed first screen and 25-line caption:** see What still looks generic 5.

Polish:
1. **The ladder texture** on stacked back badges.
2. **The scanner shows the VGQ badge for P16 written by Sonnet** ("VGQ P16 (persona, Sonnet)", `scanner-1440-light-fold.png`), while on the story page VGQ is the Opus bot. The badge belongs to the persona card, not the bot. One line of copy would prevent the confusion.
3. **The mid-collapse frame at about 1.0 s** is a heap of overlapping labels (`load-1440-1000ms.png`). Acceptable for that half-second.

### Quality floor (final)
| Item | Result |
|---|---|
| Responsive to 360 px, no horizontal overflow (story, `#v2`, `#scanner`) | pass |
| Layout breaks at 1440 / 1024 / 768 / 390 / 360, light and dark, Chromium and Firefox | pass (none) |
| Visible keyboard focus on every stop, ring only when chosen | pass |
| Keyboard order follows the picture | pass |
| `prefers-reduced-motion`: crossfade, 0 animations | pass |
| One orchestrated motion, nothing ambient | pass |
| Contrast AA, light and dark | pass (lowest 5.07:1) |
| Light and dark via `prefers-color-scheme` | pass |
| Console errors (Chromium, Firefox) | pass (0) |
| CLS (story and sub-pages, throttled and not) | pass (0) |
| Every number from `site/data`, run ID on the first screen | pass |
| Every sentence true to the data | **fail**: the SPQ readout (Open issues, honesty 1) |
| Failure states say only true things | pass, apart from the never-traded badges drawn solid (honesty 4) |
| "In this simulator", model and date near the headline | pass (in the subhead) |
| No uppercase outside badges, no eyebrows, no "→" on buttons, no highlighted word, no monospace labels | pass |
| Signal red used decoratively | pass (none) |
| OG image legible at 550 and 300 px, absolute URLs | pass |
| Initial JS ≤ 200 KB gz | pass (91.1 KB) |

---

## Sprint round 2, 19 December 2026: commit a5c08d5 (readout in the chart, run ID under the floor, five stacks explained, self-hosted fonts)

Scope: the story page's first screen and the paragraphs and caption under the figure, the load sequence, the readout on hover and tap, failure and slow-network states, `public/og.png`, and a regression glance at `#v2` and `#scanner` (the `rid()` change touched every page). Build: `npm run build` (JS 90.3 KB gz, CSS 8.3 KB gz, check-dist passes), served with `vite preview` on port 4440, shot in Chromium and Firefox. I skipped WebKit (the lead covers it). Viewport shots are in `site/screenshots/critique-sprint-2/`:
- `hero-{1440,1024,768,390,360}-{light,dark}-fold.png`, `hero-firefox-{1440,390}-*`
- `load-{1440,390}-{0150..2600}ms.png`: frames by wall clock after navigation. The names are the real times (within 5 ms).
- `readout-hover-1440x820-*`, `readout-tap-{plain,persona}-390x664-*`, `readout-longest-{1440x820,1280x720,1100x800,1024x768}.png`. For the last set I hovered all 80 badges and kept the tallest readout.
- `focus-{1440,390}-tab{1..5}.png`, `replay-1440-{350,750}ms.png`, `reduced-1440-light-fold.png`
- `slow3g-390-{1500,3000,4500}ms.png`, `nojs-script-fails-1440-{1500,4700}ms.png`, `data-fails-e1-1440-5000ms.png`
- `below-*`, `below2-*`, `v2-*`, `scanner-*`, `og-550.png`

Checks:
- **Overflow:** none. scrollWidth equals the viewport width at every width, on the story page, `#v2` and `#scanner`, including 360.
- **Console:** 0 errors or warnings in Chromium and Firefox. The only one is the request I aborted on purpose in the data-failure test.
- **Layout shift:** CLS is 0 to 0.009 at all five widths, and 0.0016 or 0 under throttling.
- **`rid()` regression:** none.
  - No literal `<span` or `nowrap` text in innerText, aria-label, title or alt on any page.
  - No `.nowrap` run ID pushes past the right edge at 360.
  - "e1-subsets-fix" and "e1-activity" are whole at 1440 and 360 (`below2-360-dark.png`).
- **Numbers:** unchanged and traceable.
  - `e1.points`: N stacks 24/10/4/1/1. P has two 2+ stacks (3 and 2) plus the 3 zero-variance bots, drawn as "never traded".
  - N neff 3.629, CI 3.537 to 3.727. P 27.85 of 37 included. e2-fix. The source line says e1-fix.
- **Readout fit:** the longest of the 80 readouts clears the 10-stack by 17 to 26 px at 1024, 1100, 1280 and 1440. Nothing is clipped (scrollHeight equals clientHeight).
- **Contrast (AA):** every text style passes.
  - Light: ink on Fog 12.3:1; `--ink-2` (source line, Replay, readout stats, caption, dashed letters) 5.07:1.
  - Dark: 12.6:1 and 5.15:1.
- **Reduced motion:** crossfade, and `document.getAnimations()` is 0.
- **OG:** `og:image` and `og:url` are absolute; `og:title` equals the headline. At 550 px wide, "24 alike" and the headline read (`og-550.png`).

### The one memorable thing
It is the same thing as round 1, and it is now cleaner: a tall grey tower of 24 badges standing on one floor line next to a field of colored badges that mostly stand alone.
- **At 1440: lands in one glance** (`hero-1440-light-fold.png`).
  - The 24-stack (y 374 to 693) is exactly as tall as the persona field, and both sides share one label style.
  - The load sequence is the best part of the page now. It opens as two matching 8×5 grids, one grey and one colored (`load-1440-0150ms.png`). That says "same request, forty times" with no words. Then the grey grid falls into five stacks by about 1.9 s.
  - Before, the grey grid looked like the result. Now it reads as a deliberate "before" that mirrors the persona side.
- **At 390: still half-lands** (`hero-390-light-fold.png`).
  - The plain side is a strong first screen.
  - The persona side starts at y 752, below the source line and a pre-filled N01 readout. Only a single row of persona badges peeks above an 844 px fold, and its first badge wears a selection ring. The comparison is never on one phone screen.

### What still looks generic
1. **The selection ring is drawn on load, and it is the keyboard focus ring.**
   - N01 is outlined at every width on load. At 390 both N01 and PZK are outlined (`hero-390-light-fold.png`). PZK sits at the fold edge, where it reads as a stray focus artefact.
   - The ring is pixel-identical to the focus ring. Tabbing to N01 changes nothing on screen (`hero-1440-light-fold.png` against `focus-1440-tab3.png`).
   - The lead's observation is confirmed. It is by design (the ring marks the bot the readout describes), but it reads as a bug and it costs the one focus stop its visible change.
2. **The readout is a profile card with five type treatments in five lines** (`readout-hover-1440x820-light.png`, `readout-longest-1024x768.png`): bold sans ID, roman serif persona, italic serif quote, grey sans stats, underlined sans link.
   - The plain-prompt version mixes a serif sentence and a grey sans sentence for two clauses that belong together ("Written from the same request…" / "It stands in a stack of 24…").
3. **A persona bot's readout appears under the plain side's title.**
   - Hover LTZ (x 790) and its biography appears at x 240 to 680, in the corner under "The same request, forty times" (`readout-hover-1440x820-light.png`).
   - It is the only empty space on the figure, so I accept the placement, but the ring is the only thing tying them together. That is one more reason the ring must mean "selected by you", not "decoration on load".
4. **Phones: the readout talks before the picture does.**
   - On phones the pre-filled readout ("N01 … It stands in a stack of 24 bots that trade alike") is on screen while forty separate badges still stand in a grid (`load-390-0150ms.png` to `load-390-1000ms.png`). At 1440 the inset readout correctly waits for the stacks (`.ro-inset.pre`); the split layout does not.
   - The two readouts also push the persona pool about 130 px further down the page.
5. **The plain side is still a sorted bar chart** (`hero-1440-light-fold.png`, `hero-360-dark-fold.png`). The back badges show as a ladder of white strips every 13 px, a filing-cabinet texture, and only the front badge reads as a badge. The brief asks for this encoding, so I treat it as polish and do not demand it in the last round.
6. **The paragraph under the figure got heavier** (`below-1440-light.png`, `below-360-light.png`).
   - The honest five-stacks sentence is welded onto the first paragraph, which is now 9 lines at 1440 and 15 lines at 360, with "(the participation ratio of the correlation matrix's eigenvalues)" in parentheses.
   - It is correct and it answers my round-1 question, but it is a memo again.
7. **The caption has the focus-ring collision that the readout link had in round 1.** Tab to "e1.json" in the caption and its ring covers the descenders of "in this simulator" on the line above (`focus-1440-arrow.png`; 13 px text, tight leading).
8. **Focus order runs against the visual order at 1440.** The order is Replay → N01 → PZK → "e1.json" in the source line (y 734) → back up to the readout's "Open PZK's page" (y 497). The DOM has `#fig-src` before `#readout`, but the inset readout is drawn 240 px above the source line.
9. **The failure states are a blank screen, then a hollow shell or an untrue sentence.** The lead asked about this.
   - **Normal connection:** the 100svh placeholder costs nothing visible. The hero is ready before 150 ms locally, and at about 1.3 s with a throttled 4G-like profile and 4× CPU, where the LCP lands at the same moment.
   - **Slow 3G** (400 kbit/s, 400 ms RTT, 4× CPU): first paint at 1.8 s is an empty Fog screen. It stays empty until the data lands, about 4.5 s (`slow3g-390-1500ms.png`, `slow3g-390-3000ms.png`, `slow3g-390-4500ms.png`). That is about 3 s of nothing.
   - **Script failure:** 4 s of blank, then the fallback reveals the static shell (`nojs-script-fails-1440-4700ms.png`): "One model, many personas.", two figure titles over empty space ("The same request, again and again"), and bare section heads.
   - **Data failure** (e1.json does not load): the dek says the result "is not measured yet: experiment E1 has not written its results" (`data-fails-e1-1440-5000ms.png`). That is a false statement about the study whenever the file simply failed to download. This is an honesty item, not polish.
   - Mild and accepted: with data arriving after the 4 s timer (2G), the stale "One model, many personas." would flash before the real headline replaces it.
10. **Fonts:** self-hosting works; the italic and roman Newsreader both render in Chromium and Firefox. Pinning optical size 18 is fine at the 18 to 20 px body and dek. In the 14 px readout at 1024 it looks a little spindly but stays legible (`readout-longest-1024x768.png`). No action.
11. **Smaller.**
    - At 768 the readout sits under the source line, so the provenance line separates the readout from the figure it explains (`hero-768-light-fold.png`).
    - The persona title wraps to two lines there.
    - "claude-opus-5-5" breaks at its hyphen on `#v2` at 1440 ("claude-opus-" / "5-5", `v2-1440-light.png`), the same defect `rid()` fixed for run IDs.
    - "simulator." is a one-word last line of the source line at 390 and 360.

### What to remove
1. **Remove the pre-filled readouts on phones** (the split layout, below about 760 px): N01 under the plain side and PZK under the persona floor, along with their two rings.
   - On a phone, show a readout only after a tap.
   - This lifts the persona field about 130 px toward the first screen and ends the "stands in a stack of 24" sentence that appears before any stack exists.
   - Keep the pre-filled inset readout at 1024 and wider, where it fills an empty corner and waits for the stacks.
2. **Remove the selection ring on load at every width.** The ring appears only on hover, focus or tap. The inset readout already names N01, the front badge of the tallest stack. A ring that nobody asked for is decoration, and it hides the focus change.
3. **Remove the readout's grey sans stats style.** Set the persona line, the quote and the stats as one serif paragraph in ink, with the quote italic. Keep the bold ID and the link. That takes it from five type treatments to three.

### Round 1 items
Must fix:
1. **Readout visible where the user looks: landed.**
   - Inset at 1024 and wider (top y 374 at 1440×820, 309 at 1024×768).
   - Under the figure at 768.
   - Per side on phones, and a tap scrolls the readout into view (`readout-tap-plain-390x664-light.png`, `readout-tap-persona-390x664-light.png`).
   - The cost is the spatial mismatch for persona readouts (generic 3).
2. **Run ID within reach of the first-screen number: landed.** "From e1.json, run e1-fix (pre-registered). In this simulator." sits directly under the floor: y 743 at 1440, about 575 at 390, on the first screen in both.
3. **Five stacks against "about four": landed.**
   - The sentence is accurate: average linkage on 1 − corr cut at 0.5, matching `e1.embedding_method`; the participation ratio counts all correlations.
   - It made paragraph 1 heavy (generic 6).
4. **Collapse sooner: landed.** The static grid shows from first paint to about 0.7 s, the stacks settle by about 1.9 s, and the count labels fade in with the last badges (`load-1440-1400ms.png`). The mid-collapse frame is a brief pile of overlapping labels (`load-1440-1000ms.png`); that is acceptable for 0.4 s.
5. **Replay at 768 and on the baseline: landed.** It is an underlined text button after the plain title, at 768 too, with a 26 px tall box at 1440.
6. **Persona dead band and orphan row: landed.** Eight columns give four full rows of 8, with one even row gap. The floor row holds the 3-stack, the 2-stack and the three never-traded badges. `og.png` matches.
7. **Run IDs whole: landed** on every page checked. It is not extended to the model name (generic 11).
8. **Readout link focus ring: landed in the readout.** The same collision is back in the caption (generic 7).
9. **One label style: landed.** Every figure label is the same style: "24 alike", "alone", "3 alike", "never traded".

Removals:
1. **Instruction line: landed.** The legend moved to the caption.
2. **Dead band: landed.**
3. **Replay's border box: landed.**

### Must fix next round
This is the last design round. There are no layout breaks at any width, so honesty comes first, then accessibility, then the phone screen, then polish.
1. **Make the missing-data copy true.** When `e1.json` (or any results file) does not load, the dek must not say "is not measured yet: experiment E1 has not written its results" (`src/copy.ts`, the no-data dek and `missing()`). Say what is known: "The results file did not load. The study's numbers are in the paper and the repository," with those two links. Give the static `index.html` shell the same sentence in place of the bare figure titles, so the 4 s script-failure fallback shows something useful instead of "The same request, again and again" over empty space.
2. **Separate selection from focus.** Draw no ring on load (remove 2). The ring follows hover, focus and tap, so tabbing to N01 visibly changes the screen. Check with `focus-1440-tab3`.
3. **Phones: no pre-filled readouts** (remove 1). Re-shoot `hero-390-light-fold.png` and confirm at least three persona rows are above an 844 px fold.
4. **Focus order matches the picture at 1440.** Put `#readout` before `#fig-src` in the DOM (the grid places them), so Tab goes from the persona badges to the readout's link and then to the source line.
5. **Caption link focus ring:** give the caption line-height 1.6, or set `outline-offset: 1px` with a 2 px ring that clears the line above. Re-shoot the caption focus at 1440.
6. **One serif paragraph in the readout** (remove 3).
7. **Split the five-stacks explanation out of paragraph 1** into its own two-sentence paragraph directly after it. Cut the parenthesis to "(the participation ratio)". The method page can carry "of the correlation matrix's eigenvalues".
8. **Polish, only if time remains:**
   - wrap the model name the way `rid()` wraps run IDs;
   - at 768, put the readout above the source line.

### Quality floor (this round)
| Item | Result |
|---|---|
| Responsive to 360 px, no horizontal overflow (story, `#v2`, `#scanner`) | pass |
| Layout breaks at 1440 / 1024 / 768 / 390 / 360, light and dark, Chromium and Firefox | pass (none found) |
| Visible keyboard focus | partial: the skip link, Replay, links and persona badges change visibly; N01 does not, because its ring is drawn on load (Must fix 2); the caption link ring collides (Must fix 5) |
| Keyboard path skip → Replay → plain badges → persona badges → links | pass; order against the visual at 1440 (Must fix 4) |
| `prefers-reduced-motion`: crossfade, 0 animations | pass |
| One orchestrated motion, nothing ambient | pass |
| Contrast AA, light and dark | pass (lowest 5.07:1) |
| Light and dark | pass |
| Console errors (Chromium, Firefox) | pass (0) |
| CLS | pass (≤ 0.009) |
| Every number from `site/data`, run ID on the first screen | pass |
| Failure and slow states | fail: about 3 s blank on slow 3G is acceptable; the untrue "not measured yet" and the hollow 4 s fallback are not (Must fix 1) |
| "In this simulator", model and date near the headline | pass |
| No uppercase outside badges (only file names and the FLSH ticker), no eyebrows, no "→", no highlighted word | pass |
| Signal red used decoratively | pass (none in the hero) |
| OG image legible at 550 px, absolute URLs | pass |

---

## Sprint round 1, 19 December 2026: commit c55f8c5 (hero rebuilt as one encoding)

Scope: the story page's first screen (headline, dek, the two badge pools, readout, Replay), the two paragraphs and caption under the figure, and `public/og.png`. I built `dist/` (JS 89.3 KB gz, check-dist passes), served it with `vite preview` on port 4420, and shot it in Chromium with the Playwright MCP and small scripts. WebKit evidence is the lead's `screenshots/sprint-r1/webkit/`. My viewport shots are in `site/screenshots/critique-sprint-1/`:
- `hero-{1440,1024,768,390,360}-{light,dark}-fold.png`
- `collapse-load-{1440,390}-*.png`: the load sequence. The file names say 0/250/500/800/1200/2000 ms, but the frames were taken at about 330, 630, 1190, 2040, 3290 and 5380 ms after DOMContentLoaded.
- `collapse-replay-*`, `reduced-load-1440-*`, `focus-*`
- `hover-persona-1440x820.png`, `hover-persona-1024x700.png`, `hover-persona-390x664.png`
- `below-*`, `below2-*`

Checks:
- **Overflow and console:** no horizontal overflow at any width (scrollWidth equals the width at 360) and 0 console errors or warnings.
- **Numbers:** every figure on the first screen and in the two paragraphs matches `site/data`.
  - `e1.json`: N clusters 24/10/4/1/1; P stacks 3 and 2 plus 3 zero-variance bots; N neff 3.629 (CI 3.537 to 3.73); P 27.85 of 37 included; median P activity 0.0518; weighted 5.354 / 3.566 / 6.750.
  - `e2.json`: closed-loop N 6.408.
  - "bins" no longer appears anywhere in the rendered text of the story page (innerText scan).

### The one memorable thing
The tall grey 24-badge stack on the left, next to a field of colored, mostly single badges standing on the same floor line.
- **At 1440** it lands in one glance: the 24-stack is 390 px tall (y 388 to 778), exactly as tall as the persona field, and the floor runs unbroken from x 164 to 1276 (`hero-1440-light-fold.png`). This is the first version of the hero where the picture says the headline without help.
- **At 390** it half-lands. The plain side is first and strong (`hero-390-light-fold.png`). But the persona pool's floor row, with the 3-stack, the 2-stack and the three dashed never-traded badges, sits at y ≈ 940 to 983. That is below an 844 px phone fold, so the comparison needs a scroll and the "same baseline" is never on screen at once on a phone.

### What still looks generic
1. **The plain side reads as a sorted bar chart** (`hero-1440-light-fold.png`, `hero-768-dark-fold.png`):
   - five grey columns in descending height on a baseline, each with a bold "24 bots / 10 bots / 4 bots / 1 bot / 1 bot" label under the axis, at 15 px / 600;
   - the badge-ness survives only in the front badge of each stack; the 23 behind show as a white-strip "ladder" every 15 px (12 px at 390);
   - it is honest and legible, but it is a dashboard bar chart wearing badges.

   The persona side's labels ("3 alike", "2 alike", "never traded") use a second label style (13 px / 400, grey), so the figure has two label systems for one encoding.
2. **The persona field is a 7-column keycap grid with a wrapped-flexbox orphan row.** PZK and ANQ sit alone at top-left (y 388), with five empty cells to their right. There is also a dead band before the floor row: rows are 63 px apart, but the gap above the floor row is 93 px (y 685 to 735 at 1440), reserved for the 30 px the 3-stack rises. It reads as "the grid did not divide evenly", not as "37 bots standing alone" (`hero-1440-light-fold.png`, `below-390-light-fold.png`, and the same five-cell hole in `public/og.png`).
3. **The interaction line under the figure is UI-instruction copy:** "Hover or tap a badge to meet that bot; click it, or tap it again, to open its page. Grey badges have no persona; dashed badges never traded." (`hero-1440-light-fold.png`, y 835 to 875). It takes the only first-screen space below the figure, and half of it repeats labels the figure already has ("never traded" is printed under the dashed badges).
4. **Replay is a default outlined ghost button** in the title row (74×36 px, 2 px border, x 610 to 684, y 336 to 372 at 1440). It is bottom-aligned with the title's 22 px line box (y 350 to 372) but 36 px tall, so it towers 14 px above the title and floats out at the right end of the plain side, 200 px from the words it belongs to. At 768 it sits at x 291 to 365, right between the two titles, and reads as belonging to the persona side (`hero-768-light-fold.png`).
5. **Below the fold it is a memo again** (`below-1440-light-fold.png`):
   - two long serif paragraphs, each packed with parenthetical statistics and run IDs, then a 13 px grey source caption that sits about 400 px below the figure it describes;
   - run IDs break at their hyphens: "e1-" / "subsets-fix" at 1440 and "e1-" / "activity" at 360 (`below2-360-dark-fold.png`).
6. **A widow in the dek at 1440:** "independent minds." sits alone on line 3 (`hero-1440-light-fold.png`).

### What to remove
1. **Remove the instruction line** ("Hover or tap a badge to meet that bot; … dashed badges never traded."). The readout should open pre-filled with one bot (N01, "It stands in a stack of 24 bots that trade alike. Open N01's page"), so the space always shows content, never instructions. The legend half is already said by the side title ("The same request…") and the "never traded" label. Its slot goes to the source line (see Must fix 2).
2. **Remove the 30 px dead band** above the persona floor row: the gap between FDQ…HDZ and NBQ…TBZ at 1440. Either let the upper rows keep their 63 px pitch and lay the field out so no upper-row badge stands over the two stacks, or accept that the 3-stack's back badges peek into a normal gap.
3. **Remove Replay's border box.** Keep the action, but make it a plain text button set on the title's baseline, right after "The same request, forty times".

### Owner's list
1. **One encoding: landed at 768 and wider, partly on phones.**
   - Same badge size on both sides: 62×43 at 1440, about 39×27 at 768, 42×29 at 390 (measured from focus boxes).
   - Same stack offset on both sides; one floor line under both at 768, 1024 and 1440. The difference is visible in one glance at those widths.
   - At 390 and 360 the sides stack vertically, each with its own floor, and the persona floor row is below the fold.
2. **Plain side as the punchline: landed.**
   - The 24-stack is a vertical, unslanted, countable tower, exactly as tall as the persona field, with nothing floating above or below it.
   - The left half now carries at least as much ink as the right; in dark mode it carries more (`hero-1440-dark-fold.png`).
3. **One motion: landed, with a slow start.**
   - The start frame is forty separate grey badges in a 7×6 grid, the same height as the stacks (`collapse-load-1440-0000ms.png`). They slide into stacks front-first, and the persona side never moves.
   - Reduced motion is a crossfade: opacity 240 ms out, 360 ms in, and `document.getAnimations()` is 0 (`reduced-load-1440-*`).
   - No other ambient motion: no keyframes in `styles.css`, and the only IntersectionObserver motion is this one.
   - **But the uncollapsed grid sits still for about 1.1 to 1.2 s** (the frames at 330 ms, 630 ms and 1,190 ms are all the static grid), because of a 700 ms `setTimeout` after the font wait. The stacks are not settled until about 2.4 s and the count labels until about 2.9 s. A stranger reads the static grid as the result first.
4. **Headline: landed.**
   - "Ask an AI for a trading bot forty times. You get about four." is gated in code on both rounded CI bounds equalling `Math.round(neff)`.
   - The model, "December 2026" and "In this simulator" are in the dek.
   - **One exposure for a technical reader:** the picture shows **five** stacks under a headline that says **four**. Nothing on the first screen, and nothing in the paragraphs under it, says the 3.6 is a correlation-spectrum count (participation ratio), not a count of stacks. Someone will ask "I count five, why four?" in the first minute.
5. **One number on the first screen: landed.**
   - The dek carries only 3.6. The 24, the 0.5, the CI, the 6.4 and "pre-registered" are below the fold. The stack counts are figure labels, which is fine.
   - Honesty cost: the first screen now has **no run ID** for that 3.6. The nearest "run e1-fix" is at y ≈ 1,020 at 1440, and the figure's source caption is at about 1,250.
6. **Bugs: partly.**
   - (a) **Stray grey pill: gone.** I could not find it in Chromium at any width, and the lead's WebKit shots are clean (`sprint-r1/webkit/hero-webkit-1440-light-fold.png`, `readout-*`).
   - (b) **Panel text cut off: the CSS clip is gone, but the readout is now cut off by the fold.**
     - At 1440×820, a real Safari window at 1440, the readout's top is at y 832, so hovering any badge changes nothing visible (`hover-persona-1440x820.png`). At 1024×700 its top is at 704.
     - On a phone, tapping a plain badge (stacks at y 313 to 611) writes to a readout at y 1,007, about 400 px below the viewport.
     - This is the owner's complaint in a new form.
   - (c) **Replay: landed at 1024 and 1440,** anchored in the plain side's title row. Not at 768 (see "What still looks generic", item 4).
   - (d) **"bins": landed.** It is gone from the rendered copy; "ten-step stretches" replaces it.
7. **OG image: landed.**
   - It is the same picture with the new headline, which is legible at 550 px (`sprint-r1/og-550.png`), and "24 bots" is still readable.
   - Persona letters are about 5 px at 550; the colors carry the field. The source line is about 7 px, which is decoration at thumbnail size but fine.
   - `og:image` and `og:url` are absolute (`https://one-mind-lac.vercel.app/og.png`), with `og:title` equal to the headline.
   - It has the same orphan-row problem: PZK…BKJ top-left with three empty cells.

### Must fix next round
1. **Make the readout visible where the user is looking.** At 1440×820 the readout starts at y 832, entirely below the fold; on phones, a tap on the plain stacks writes 400 px off screen.
   - At 1024 and wider: put the readout in the empty plain-side area above the short stacks (about x 290 to 700, y 390 to 590 at 1440).
   - On phones: render it directly under the floor of the side that was tapped, or scroll it into view.
   - Test at 1440×820 and 390×664.
2. **Put a run ID within reach of the first-screen number.** Replace the instruction line with the source line, "From e1.json, run e1-fix (pre-registered). In this simulator.", directly under the floor. Today the 3.6 in the dek has no run ID until about 1,020 px down. This is honesty.
3. **Explain five stacks against "about four"** in one sentence in the first paragraph under the figure. For example: "The stacks come from one cut (correlation 0.5 or more); the 3.6 counts all the correlations at once, so it need not equal the number of stacks." Without it, the headline and the picture contradict each other for any reader who counts.
4. **Start the collapse sooner.** Drop the 700 ms post-font delay to 200 ms or less, so motion begins within about 0.5 s of the figure entering view, and bring the count labels in with the last badge (today they arrive about 2.9 s after load). Keep the reduced-motion crossfade as it is.
5. **Replay at 768 and on the baseline.** Set it inline after the plain side's title, on the title's baseline, as text with no border box. At 768 it currently sits between the two titles (x 291 to 365) and reads as the persona side's control.
6. **Remove the persona field's dead band and fix the orphan row** (y 685 to 735 at 1440; five empty cells at top-left; the same in `og.png`). Either lay out the persona slots so no upper-row badge stands over a stack, or right-align the partial top row so the left edge and the first row line up with the plain side's 24-stack top.
7. **Keep run IDs whole.** Wrap them in a `white-space: nowrap` span: "e1-" / "subsets-fix" breaks at 1440 and "e1-" / "activity" at 360.
8. **Readout link focus ring overlaps the line above.** The ring on "Open ANQ's page" spans y 437 to 463 while the line above has its baseline at about 427 (`focus-tab5-1440-light.png`). Put the link on its own line with 4 px top margin, or use `outline-offset: 1px` plus some line-height.
9. **One label style for the figure.** Use the same size and weight for "24 bots" and "3 alike", or drop the bold. That removes the bar-chart value-label look.

### Quality floor (this round, hero only)
| Item | Result |
|---|---|
| Responsive to 360 px, no horizontal overflow | pass |
| Visible keyboard focus: skip link, Replay, badge ring drawn over the stack, readout link | pass (ring overlap, Must fix 8) |
| Keyboard path: skip → Replay → plain badges (one stop, arrows) → persona badges → readout link | pass |
| `prefers-reduced-motion`: crossfade, no movement | pass |
| One orchestrated motion, nothing ambient | pass |
| Contrast AA: ink on Fog 12.3:1; figure labels and dashed-badge letters #55626E on Fog 5.07:1; dark mode uses Slate on Night | pass |
| Light and dark | pass |
| Console errors | pass (0) |
| Every number from `site/data` | pass |
| Run ID near each number | fail on the first screen (Must fix 2) |
| "In this simulator", model and date near the headline | pass |
| No uppercase outside badges, no eyebrows, no "→", no highlighted word | pass |
| Signal red used decoratively | pass (none in the hero) |

---

## Round v2-2 (final data), 17 December 2026: commit 581ba66 (designer iteration 10)

Scope: `#v2`, `#scanner` (default bot and `#scanner/W/W03`), and the story page's "Part 2: can we fix it?" entry. These now render the real held-out results (runs `final`, `final-cl`, `final-cl-band`, `final-explore-search`, `scan-archive`). Honesty reference: `v2/results/aggregate/tables_v2.md`.

Build: `npm run build` passes check-dist. JS is 83.0 KB gz in total: initial 54.0 KB, `v2` 13.1, `scanner` 8.0. The Playwright MCP failed to connect, so I used `site/scripts/shoot.mjs` with the npx Playwright 1.66 install (`~/.npm/_npx/9833c18b2d85bc59/node_modules/playwright`) and `CHROME_PATH` pointing at the cached `chromium-1243` "Google Chrome for Testing" binary. The bundled headless shell (1259) is not installed. I served `dist/` with `vite preview` on port 4391 and have stopped it. Console: 0 errors and 0 warnings on every route, width and mode.

Heights:

| Page | 1440 | 390 | Round v2-1 (1440 / 390) |
|---|---|---|---|
| `#v2` | 7,225 | 11,191 | 3,831 / 5,682 |
| Scanner | 2,310 | 4,101 | |

On `#v2` the verdict heading starts at y = 3,497 at 1440 and y = 5,406 at 390, about six phone screens down.

Screenshots are in `site/screenshots/critique-v2-2/`:
- `#v2`: `v2-{1440,390}-{light,dark}-full.png`, `v2-360-360-light-full.png`, `v2-fold-{1440,390}-light-fold.png`, `v2-final-{1440,390}-{light,dark}.png` (verdict block to the end), `v2-1440-light-focus-svg-badge.png`
- Scanner: `scanner-{1440,390}-{light,dark}-full.png`, `scanner-360-360-light-full.png`, `scanner-fold-{1440,390}-light-fold.png`, `scanner-W03-{1440,390}-light-full.png`, `scanner-1440-light-focus.png`
- Entry: `entry-{1440,390}-{light,dark}.png`, `entry-360-light.png`, `story-360-360-light-fold.png`

### Did round v2-1's fixes land?
All ten landed, most of them well:
1. **Leaderboard.** The 40-bot reference ticks are gone. The lead's follow-up landed too: the classic designs' random 16-bot subsets appear in the new re-check figure.
2. **Scanner crowding.** It is now same-side only, and counterparties get their own mirror score.
3. **Status at the top.** The pending line is gone and the result line replaces it.
4. **Phase 15.** The clause saying the classic pool got worse is in, and "+9.0 points (95% CI 5.5 to 12.8)" now matches the story page.
5. **Archive provenance.** It shows run `scan-archive`, 2026-12-17 and commit 72c4ef2.
6. **Phone scanner.** The detail comes first and there is no inner scroll. The "−0.8" label keeps its minus sign.
7. **Keyboard and contrast.** The list uses a roving tabindex (one tab stop) and the selected row passes AA.
8. **Badges.** They now appear in the list and the neighbour rows, and the default view opens on a persona-card bot.
9. **Template.** The H4×H5 heading table works, and the closed-loop interval wraps onto its own line.
10. **Names.** One naming scheme, plus the "298 at 0" pile on the rug.

Still open from v2-1:
- At 1440 the scanner keeps its master-detail admin layout, and the inner-scroll list clips its last row ("N16", `scanner-1440-light-full.png`).

### Numbers against `tables_v2.md`
Every value below matches the table at the precision printed:
- **Phase 15:** all five rows, P−C +0.2 (−0.3 to 0.6), N−C +3.1 (2.6 to 3.6), band-only +1.2 (0.9 to 1.4) and +0.8 (0.6 to 1.1), and 49 of 50 seeds.
- **Search:** all 20 S ± SE, 443 calls, 70 usage-limit replies, winner R17 at 0.844.
- **Pools:** W 25.5 of 39.1, W2 32.5 of 39.2, C 6.8 of 24.4, P 5.3 of 8.8, N 3.5 of 39.5. Activity 4388 against 1471.
- **H4 and H5:** each with its CIs, Bonferroni CIs, both robustness checks, and the ratio check +0.371 (0.357 to 0.381).
- **Secondary:** W−N, both W2 replications, and the whole secondary-measures table.
- **Re-check figure:** 0.844→0.844, 0.842→0.846, 0.839→0.835, 0.716→0.719, 0.637, 0.693, and 0.262 (0.070 to 0.447).
- **Closed loop:** both tables, every row, including −0.54 (−1.10 to 0.01).

One number is not in the tables: "more than 5% off value in 9 of 50 seeds" for C in Phase 15. It is read from `v2.json`, but it is not in `tables_v2.md`, so a reader cannot check it there (lead: add it to the Phase 15 table).

### The one memorable thing
- **`#v2`: still there isn't one.** The page now has a finding worth a picture, and the best picture already exists: the pools chart. W's dot sits at 25.5 under its ceiling tick at 39.1, against C at 6.8 and P at 5.3 (`v2-final-1440-light.png`). But it sits at y ≈ 4,330 at 1440 and about 7,000 at 390, below:
  - two process sections;
  - a four-item definition list;
  - five paragraphs of test labels.
  The fold is two paragraphs of prose under a question (`v2-fold-1440-light-fold.png`). The only badge on the page is SPQ's, in the Phase 15 chart.
- **Scanner: the W03 page, which nobody will find.** `#scanner/W/W03` (`scanner-W03-1440-light-full.png`) shows a bot from the *winning* pool tied 5th to 7th most crowded of 625 active bots (score 10.6). Its five nearest bots all trade with it, and all come from other pools: R03 +0.86, R07 +0.85, R14 +0.80, R20 +0.80 and W2's W205 +0.79. In `scanner.json`, W04 trades like classic design C26 (+0.89). The critic only decorrelated each bot from earlier bots *in its own pool*. That is the most interesting thing on the scanner, and nothing points to it.
- **Entry:** no device, and it does not need one. Its one job is to carry the result, and it puts the result second, in smaller type (see "What misleads", item 5).

### What misleads
1. **Trap (a): the two 0.637s are conflated. This fails.**
   - The re-check figure plots "W, first 16 slots 0.637", which is the exploratory W first-16 cut (`explore_search.references.W_first16.score` = 0.63707).
   - The caption beside it then says: "The pre-registered overfitting check makes the same comparison: the winner's search score 0.844, W's held-out score 0.637."
   - That is a different quantity. It is the full 40-bot pool's score, 25.47/40 = 0.63674 (`final.secondary.overfitting_check.W_heldout_score`).
   - It is not the same comparison. By the page's own search caption, "this score falls as a pool grows". So the pre-registered check compares a 16-bot score with a 40-bot score, and part of its 0.844→0.637 drop is pool size, not overfitting.
   - The two numbers coincide at three decimals. Printing them identically, side by side, with "same comparison" between them, will mislead any reader who checks.
   - "How lucky the search was" also quotes 0.637 (W's first 16), with no word that the pre-registered 0.637 is something else.
2. **The page never says that the critic screens for the measured quantity.**
   - "How the diversity was made" explains the loop: revise if the correlation with an earlier bot is above 0.2.
   - It does not draw the consequence: the recipe was selected and built to minimise the pairwise correlation that N_eff_w aggregates, measured on other tapes.
   - So the held-out test shows that the screen carries over to new market paths. It does not show that the model "thinks" more independently.
   - This is the first question in a technical interview, and the scanner shows why it matters: W bots crowd with bots outside their pool (see "The one memorable thing", scanner).
3. **H5 depends on the measure, and only the collapsed table says so.**
   - On part 1's unweighted measure, the persona bots score *higher* per bot than W: 0.754 (of 38) against 0.661 (of 40), in "Show the pre-specified secondary measures".
   - H5 is pre-registered on the activity-weighted measure, for a stated reason, so this is not a contradiction.
   - But "W also beats the persona bots" without that sentence nearby is the part a skeptic will find first.
4. **The closed loop: trap (b) passes, but the page leaves out context it already has.**
   - "−0.54 points (95% CI −1.10 to 0.01). The interval includes zero: no difference detected." is correct, and "So this is not evidence that diverse bots prevent crashes" is the right sentence.
   - Three problems remain:
     - **The band-only "stayed closer to value" sits in the same paragraph as the pre-registered null.** It reads as the second half of one finding.
     - **`v2.json final-cl*.aggregate` already carries `excess_max_dev_mean`, `shock_filled_mean` and `recovery_mean`.** The lead's uncommitted `tables_v2.md` now prints them. They change the reading:

       | Engine | Measure | W | C |
       |---|---|---|---|
       | Locked | Excess over the no-shock twin | 0.0200 | 0.0199 |
       | Band-only | Excess over the no-shock twin | 0.0056 | 0.0070 |
       | Band-only | Shock shares filled | 1150 | 1568 |
       | Band-only | Recovery, steps | 365 | 200 |

       On the locked engine the excess is the same, so W's lower raw gap comes from its baseline, not from its response to the shock. In the band-only variant, less of the shock order was filled and recovery took longer. "Stayed closer to value" without these numbers overstates the exploratory result.
     - **The W2 rows** (−1.71, −1.20 at most) are the largest significant-looking effect in the locked table, and they are set in the same bold label type as the pre-registered rows. "(exploratory)" is there, but visually they compete.
5. **Trap (c), qualifiers near the headline: passes at the verdict, partly at the top.**
   - **At the verdict block:** "In this simulator, with bots written by claude-opus-5-5 in December 2026" is the first line under the h3. The definition list right below gives the critic, intervals over tapes not bots, and profit not measured. Good, and the finding is not buried under them.
   - **The top-of-page result line and the story-page entry** carry "in this simulator", the critic and the model. They leave out "intervals over tapes" and "profitability not measured", and "December 2026" appears only in the next paragraph.
   - **"(H4 supported, H5 supported; run final)"** appears before H4 and H5 are defined.
   - **On the story page,** the entry's "Forty plain-prompt bots … still behave like 3.5" follows 3,000 px that say "3.6 of 40" for the same bots. The 3.5 is activity-weighted on held-out tapes; the 3.6 is unweighted on part 1's tapes. `#v2` labels the measure; the entry does not, so it reads as a typo.
   - **The entry's result paragraph is set at 17 px, after an 18 px process paragraph** (`entry-1440-light.png`). The result reads as a footnote.
6. **Trap (d), exploratory labelling: passes, with one ordering problem.**
   - The re-check heading says "(exploratory, post-hoc)". The W2 closed-loop rows say "(exploratory)" with a sentence explaining why. The band-only table is labelled.
   - **But "How lucky the search was"** sits inside the verdict block's definition list, among pre-registered context. It states its verdicts first ("did not overfit", "a lucky draw of bots") and its status last ("Exploratory, run after the primary results").
7. **Truncated quotes shown as verbatim.**
   - 345 of the 660 scanner summaries are exactly 240 characters, cut by the aggregate.
   - The scanner prints them as "Its own one-line description: '…decays holdings on a fixed c'" (`scanner-W03-1440-light-full.png`), with a closing quote and no ellipsis.
8. **A stale date in the footer.**
   - Every route, `#v2` and the scanner included, says the data files were "generated on 16 December 2026". That comes from `meta.json`.
   - The v2 data and the scanner archive were built on 17 December, and `v2.json` has no generation timestamp of its own.

### What looks generic
1. **`#v2` is a 7,225 px memo** (`v2-1440-light-full.png`).
   - It uses the same "bold label | paragraph" definition list twice: H4/H5/floor at the top, and the four verdict-context items. That is a docs-site pattern.
   - The H4 and H5 paragraphs then restate every number the interval chart below already prints.
2. **The fold of `#v2`** (`v2-fold-1440-light-fold.png`, `v2-fold-390-light-fold.png`): an h1 question and two serif paragraphs. The right 55% of the screen is empty at 1440.
3. **Tables with a clipped last column on phones** (`v2-390-light-full.png`, bottom, and `v2-final-390-light.png`). The column heads read "Closec loop minds" and "Close loop mind". The tables are 367 and 375 px wide inside 350 px boxes at 390, and 320 px boxes at 360. They scroll sideways with no cue.
4. **The scanner at 1440, unchanged** (`scanner-fold-1440-light-fold.png`):
   - a select, a search box, a segmented toggle, then an inner-scrolling list with right-aligned scores;
   - "What it trades on" still floats its values about 230 px from the bars.

There are no eyebrows, gradients, cards, shadows, "→" on buttons, monospace labels, scroll reveals or Signal red. The only "→" is data notation ("0.844 → 0.844"). Uppercase appears only on badges.

### What to remove
1. **The top "Result, …" paragraph on `#v2`, once the verdict block moves up (fix 2).** It duplicates the verdict lede word for word in places.
2. **"That test is pre-registered, and its result is shown in the same place whether it is a win or not."** in the entry. It was written for the pending state and now reads as a disclaimer in front of a win.
3. **"W beats both C and P: yes (this needs H4 and H5 both supported)."** The two labels directly above already say it.
4. **The "fresh bots scored lower" point, which is made three times:**
   - in the search section ("The held-out test below bears this out…");
   - in "How lucky the search was";
   - in the re-check figure.
   Keep the figure and one sentence.
5. **The robustness-check numbers in the H4 and H5 paragraphs.** The interval chart directly below prints every one of them. Keep the label, the main CI and the Bonferroni CI in prose.

### Mobile (390 and 360)
- **Overflow:** none at 360 on `#v2`, the scanner, `#scanner/W/W03` or the story page.
- **Order:** the verdict is six screens down at 390 (y = 5,406), and the pools chart about eight (fix 2).
- **Tables:** the closed-loop tables clip "Closed-loop minds" at 390 and 360 (generic 3).
- **Interval chart:** the H4 chart's dashed zero line breaks into fragments between the stacked label rows. That is acceptable, but it looks unfinished next to the solid gridlines.
- **Scanner:** fine on phones. The detail comes first, the list shows 8 rows behind a "Show all 660 bots" button, and the exposure labels have their minus signs.
- **Collision at 1440, not a mobile issue:** in the re-check figure, the value label "0.262 (0.070 to 0.447)" ends at x ≈ 972. The margin caption starts at x = 976 (`v2-final-1440-light.png`).

---

### Fixes, ranked by impact (each under 30 minutes)

1. **Separate the two 0.637s.** *Designer, plus lead.*
   - In `v2.ts` (around line 869), replace "The pre-registered overfitting check makes the same comparison: …" with: "The pre-registered overfitting check is a different comparison: the winner's search score, 0.844, against the full 40-bot pool's held-out score, 0.637 (final.secondary, run final). It is not the first-16 cut drawn above, and because this score falls as a pool grows, part of that drop is pool size."
   - In "How lucky the search was", write "W's first 16 slots" every time 0.637 appears. Never write a bare "W's held-out score".
   - *Lead:* add to `tables_v2.md`'s "overfitting check" line that W's score is N_eff_w/40 on 40 bots, and print both values to 4 decimals (0.6367 and 0.6371), so a reader can check the difference. The page may then print 4 decimals for those two values only.
2. **Put the result first on `#v2`.** *Designer.*
   - Move `finalSection`, from the verdict h3 to the closed loop, directly after the intro. Then come "First, change the simulator" and "The search".
   - Within the verdict block, place the pools chart directly under the lede, before the definition list and the H4/H5 paragraphs.
   - Delete the top "Result, …" paragraph (remove 1).
   - The pools chart becomes the page's picture, and the verdict moves from about 3,500 to about 900 px at 1440.
3. **Say that the critic targets the metric.** *Designer, copy; lead to approve the wording.*
   - Append to "How the diversity was made": "The critic screens for exactly what this measure counts, the correlation between bots, on separate test markets. So the held-out test shows that the screen carries over to new market paths; it does not show that the model writes from more independent ideas, and it only checked each bot against bots in its own pool."
   - Optional *lead* line, if the lead verifies it from `scanner.json`: on the scanner, give W bots a generated sentence when a top neighbour is from outside W. Example: "W03 is among the ten most crowded of 625 active bots; its nearest bots come from other pools." Or link W03 from `#v2` as "one of the winning pool's bots, in the archive".
4. **Closed loop: separate the null and print the context the data already has.** *Designer; the fields are in `v2.json`.*
   - End the locked-engine paragraph at "…no difference detected." Then add: "The shock's excess over the same market without it was the same for both (2.00% against 1.99%)."
   - Give the band-only result its own paragraph starting "Exploratory:". Add: "fewer of the shock's 2000 shares were filled (1150 against 1568), and recovery took longer (365 against 200 steps)."
   - Set the W2 rows' labels in `--slate`, not bold.
   - *Lead:* commit the `aggregate_v2.py` and `tables_v2.md` change that prints these columns, so the page's new numbers have a table to check against.
5. **Fix the entry and the top line: order, size and the two missing qualifiers.** *Designer.*
   - On the story page, put the result paragraph first, at body size and in the same face as the paragraph it now follows.
   - Write "3.5 on part 2's activity-weighted measure" (the part 1 page says 3.6, unweighted).
   - Append: "Intervals cover market paths, not which bots were drawn; profit was not measured."
   - Delete remove 2.
   - Drop "(H4 supported, H5 supported; run final)" from the line; keep the run ID as "(run final)".
6. **Put H5's measure dependence next to H5.** *Designer, generated from `final.secondary`.*
   - After the H5 paragraph: "On part 1's unweighted measure the persona bots score higher per bot (0.754 of 38 active, against W's 0.661 of 40); H5 is pre-registered on the activity-weighted measure because most persona bots barely trade."
7. **Phone tables and the 1440 collision.** *Designer, in `styles.css` and `v2.ts`.*
   - Rename the columns "Largest gap", "Minus classic, points (95% CI)" and "Minds", so both closed-loop tables fit in 320 px. If they still do not fit, drop the "Minds" column below 420 px and keep it in the caption.
   - Move the C subset's range "(0.070 to 0.447)" onto a second line, or into the caption, so the value column stays clear of the margin caption.
8. **Truncated quotes, the stale date, and the exploratory item's order.**
   - *Lead:* store full summaries in `scanner.json`, or a `summary_truncated` flag. *Designer, in the meantime:* append "…" inside the quote when a summary is 240 characters long.
   - *Lead:* add `generated_at` to `v2.json`. *Designer:* print it in the footer on `#v2` and the scanner, in place of `meta.json`'s 16 December.
   - *Designer:* start "How lucky the search was" with "Exploratory, after the primary results:" and drop the trailing sentence.

### Quality-floor checklist

| Item | Result |
|---|---|
| Responsive to 360 px, no horizontal overflow | **Pass at page level** (`scrollWidth` equals the viewport on every route). Closed-loop tables clip inside their scroll boxes (fix 7) |
| Visible keyboard focus | **Pass.** A 2 px outline on every HTML stop. SVG badge links draw a visible ring (`v2-1440-light-focus-svg-badge.png`). The scanner list is one tab stop |
| `prefers-reduced-motion` | **Pass / not applicable.** `getAnimations()` is 0 on `#v2`, `#scanner` and `/`, with and without `reduce` |
| Contrast AA | **Pass.** 0 failures among 239 text nodes on `#v2` and 2,026 on the scanner, light and dark. The 1.02:1 hits on badge letters in dark mode are the known artefact (letters measured against the page instead of the jacket) |
| Light and dark | **Pass** (`v2-1440-dark-full.png`, `scanner-1440-dark-full.png`, `entry-390-dark.png`) |
| Console errors | **Pass.** 0 errors, 0 warnings |
| JS budget | **Pass.** Initial 54.0 KB gz |
| Every number matches `tables_v2.md` at printed precision | **Pass on values; fail on context** (misleads 1: two different 0.637s presented as one comparison). "9 of 50 seeds" is not in the tables |
| Locked closed loop reads "no difference detected" | **Pass.** Context missing (misleads 4) |
| Qualifiers near the headline | **Pass at the verdict; partial at the top line and the entry** (misleads 5) |
| Exploratory items labelled (W2 closed loop, re-check, band-only) | **Pass.** Ordering nit in "How lucky the search was" |
| No real-market or real-money claims | **Pass.** "In this simulator" on both pages; the scanner says "it says nothing about real markets" |
| No tells | **Pass.** The memo length and the 1440 scanner layout are the generic patterns |
| Signal red only for the crash and clones | **Pass.** None on these surfaces |
| Uppercase only on badges | **Pass** |
| The one memorable device used | **Weak.** `#v2`: one badge (SPQ), and the result's figure is buried. Scanner: badges in the list and neighbour rows, but the W03 story is invisible |

---

## Round v2-1 (Part 2 + scanner), 16 December 2026: commit 4f9ea9c (designer iteration 8)

Scope: the `#v2` page (`src/v2.ts`), the crowding scanner (`#scanner`, `#scanner/<pool>/<id>`, `src/scanner.ts`) and the "Part 2: can we fix it?" entry section on the story page (`index.html`, between Results and Method). Everything else on the site was out of scope this round.

Build: `npm run build` passes check-dist. JS is 76.6 KB gz in total: initial 52.6 KB, `v2` chunk 10.0 KB, `scanner` chunk 5.7 KB. `scanner.json` is 649 KB raw and is fetched only when the route opens. I served `dist/` with `vite preview` on port 4291. For the null fixture I also ran the dev server on 4292 (`?mock=v2`). Both are stopped. Console: 0 errors and 0 warnings on `#v2`, `#scanner`, `#scanner/P/P40` and the story page, at 1440 and 390, light and dark.

Heights: `#v2` is 3,831 px at 1440 and 5,682 at 390. The scanner (default bot) is 2,121 at 1440 and 3,493 at 390.

Screenshots in `site/screenshots/critique-v2-1/`:
- **v2, full pages:** `v2-1440-light-full.png`, `v2-1440-dark-full.png`, `v2-390-light-full.png`, `v2-390-dark-full.png`, `v2-360-light-full.png`
- **v2, details:** `v2-1440-light-fold.png`, `v2-390-light-fold.png`, `v2-1440-light-simchart.png`, `v2-1440-light-board.png`, `v2-390-light-v2-p15.png`, `v2-390-light-v2-board.png`, `v2-390-light-v2-final.png`, `v2-390-light-v2-hyp.png`, `v2-1440-light-focus-summary.png`, `v2-1440-light-recipes-open.png`
- **Scanner, full pages:** `scanner-1440-light-full.png`, `scanner-1440-dark-full.png`, `scanner-390-light-full.png`, `scanner-390-dark-full.png`, `scanner-P40-{1440-dark,390-light,390-dark}-full.png`
- **Scanner, details:** `scanner-1440-light-fold.png`, `scanner-390-light-fold.png`, `scanner-1440-light-P40.png`, `scanner-390-light-detail.png`, `scanner-390-light-picker.png`, `scanner-1440-light-focus.png`, `scanner-1440-light-focus-after-enter.png`
- **Entry section:** `entry-1440-dark.png`, `entry-390-light.png`, `entry-390-dark.png`
- **Final-test fixture (synthetic, dev only), re-rendered from the current build:** `FIXTURE-null-final-1440-light.png`, `FIXTURE-null-final-390-light.png`

### Verdict in one paragraph
Both pages are honest in their bones:
- every number I checked traces to `v2.json`, `scanner.json`, `e1.json` or `e2.json`;
- "in this simulator" is in both ledes;
- the Phase 15 figure and the scanner say they are exploratory or not a test;
- the pending state does not fake a result.

They are also the least designed pages on the site. `#v2` is a 3,800 px research memo: three text sections and two dot plots, no badge anywhere, and nothing above the fold except prose (`v2-1440-light-fold.png`). The scanner is a stock master-detail admin panel (select, search box, segmented toggle, scrolling list, detail pane) with snake_case ids as headlines.

There are three honesty problems that matter more than the look:
- The search leaderboard visually shows 13 of 15 recipes beating the classic designs by 2 to 5 times. That comparison is not like-for-like, and the only warning is the margin caption.
- The scanner calls anti-correlated bots ones that "trade like it".
- Neither the page top nor the story-page entry says the answer does not exist yet.

### The one memorable thing
- **`#v2`: there isn't one.** The nearest candidate is the search leaderboard (`v2-1440-light-board.png`), and it is a generic forest plot with a grey "round 1/round 2" tag on every row. The pit badges, the site's one device, appear nowhere on the page, not even where they are earned: SPQ is named twice in the Phase 15 section, and the "Persona bots without SPQ" row has no badge. The H3 chart on the story page set that precedent in round 4.
- **Scanner: the idea, not the picture.** "Pick a bot, see its crowd" is the best interaction idea on the site. The best moment in the data is hidden: SPQ P40's third-nearest neighbour is **SPQ P40 again**, the same persona card written in a different session (correlation +0.69, `scanner-1440-light-P40.png`). It is shown as an identical, confusing label, not as the point. The 64 px badge only appears when the selected bot is a card-pool bot, and the default bot (R01_persona_active_s03) is not one, so a first-time visitor sees no badge at all (`scanner-1440-light-fold.png`).
- **The paired position traces** (ink against blue, five panels) are the scanner's signature figure. At about 300 px wide over a whole 5,000-step tape, for bots that hold positions for about 2 steps, they are two overlapping scribbles. You cannot see a −0.81 correlation in them (`scanner-1440-light-full.png`, rows 2 to 4).
- **Entry section:** quiet and correctly placed, with two plain links and no arrows (`entry-1440-dark.png`, `entry-390-dark.png`). It does its job, except that it does not say the test is pending (fix 3).

### Null vs win: same prominence?
**Yes, structurally.** Both outcomes use the same `h3` in the same slot, at the same size (24 px at 1440, 20.8 px at 390). Both have the same verdict paragraphs, the same bolded labels, both charts and the same filled and hollow rule (`FIXTURE-null-final-1440-light.png` against `iter8/FIXTURE-v2-final-win-1440-light.png`). Three caveats:
1. **`iter8/FIXTURE-v2-final-null-1440-light.png` is a stale render and should not be used as evidence.** Its closed-loop tables are unstyled, centred serif, and its pool caption starts with a lower-case "the fresh pool". The win fixture, shot 18 s later, has neither problem. My re-render from the current build (`FIXTURE-null-final-1440-light.png`) is styled correctly. Replace the iter8 file.
2. **The null heading silently drops H5.** `finalSection` appends the H5 clause with a regex that ends in `independent traders than the classic designs$`. The null H4 sentence ends "more diverse than the classic designs", so the regex never matches. With H4 null and H5 supported, the null heading omits a positive result, while the win heading names both. This is not unfair to the null, but the two templates are asymmetric. Match on `than the classic designs$`.
3. **The win heading is 7 lines of heading type** because both qualifiers are appended to it (round 4 made the same complaint about the H3 heading). The null heading is 3 lines. The win does not look *more important* for being longer, but it reads as a paragraph. Cap the heading at about 2 lines (wording in fix 9). The qualifiers must stay in the heading.

### What looks generic
1. **`#v2` above the fold is a memo** (`v2-1440-light-fold.png`, `v2-390-light-fold.png`). At 1440 the fold holds an h1, a 5-line lede, a three-row definition list and a 4-line grey caption. The right half of the screen is empty, and there is no figure or badge. A stranger gets the question in ten seconds but not the state of the answer.
2. **The leaderboard's grey "round 1/round 2" tag on every row** (`v2-1440-light-board.png`). Rounds matter only for the winner rule, which the paragraph already explains. Fifteen tags turn the chart into a table of metadata.
3. **The pending block's left-rule callout** (`v2-1440-light-full.png`, bottom). It is the blog "note" box. It is acceptable only because the real verdict uses the same box, which keeps parity.
4. **The scanner as an admin panel** (`scanner-1440-light-fold.png`):
   - a bordered select reading "All pools (420)";
   - a bordered search input;
   - an underline segmented control;
   - a 300 px inner-scrolling list with right-aligned scores and a clipped last row;
   - a detail pane.
   It is the CRUD layout every generated dashboard uses.
5. **Machine ids as headlines.** "R01_persona_active_s03" is set in the 2rem h2, with the meta line "V2 search: R01_persona_active." and neighbour links like "R10_crowd_aware_s03". The v2 page writes the same recipes as "R13 critic strict". There are two naming schemes for one thing (`scanner-1440-light-fold.png`, `v2-1440-light-board.png`).
6. **The trace sparkline wall** (`scanner-1440-dark-full.png`): five identical scribble panels. It reads as texture.
7. **The "What it trades on" factor bars** are a stock factor-exposure widget, and the labels sit far from their bars at 1440. This is acceptable but anonymous.

There are no eyebrows, gradients, shadows, cards, "→" on buttons, monospace labels, scroll reveals or Signal red on any of the three surfaces. The only "→" is inside the Phase 15 value labels ("11.3% → 3.7%"). That is data notation, not a button, so it is acceptable. Caps appear only on badges.

### What to remove
1. **The three "reference pool" rows in the leaderboard** (classic 0.18, persona 0.01, plain prompt 0.09), as they stand. See fix 1.
2. **The 15 "round N" tags** on the leaderboard rows. Keep "winner" once there is one.
3. **The duplicated crowding sentence on the scanner.** The verbatim explanation says "Crowding score 21/100: 55 of 387 active archived bots trade like it". The rug caption directly below says "Crowding score 20.6 of 100: 55 bots trade like it". That is the same fact twice, at two precisions, and with two denominators (the lede says 388). Keep the caption. Ask the aggregate to drop the crowding clause from `explanation`.
4. **"…that is the headline, here, in this place and in this type."** The fixtures already prove parity, and the sentence reads as protesting too much. Replace it with: "A null result will appear here, in the same place and type as a win."
5. **On phones: the 300 px inner-scrolling bot list above the detail** (fix 6).

### What misleads (honesty)
1. **The leaderboard puts 16-bot recipe scores on the same axis as 40-bot reference pools** (`v2-1440-light-board.png`, `v2-390-light-v2-board.png`). Thirteen of fifteen recipes sit at 0.41 to 0.84 against a classic tick at 0.18, so a screenshot says "the search beat classic designs by up to 4.7 times, before any test". Only the margin caption says minds per bot fall as a pool grows, so the ticks are "a rough guide, not a like-for-like comparison". On phones the caption sits under an 18-row chart. Activity-weighted minds per bot is strongly size-dependent, which is exactly why the held-out test uses equal pools. A rough guide that is off by an unknown factor in the flattering direction should not be drawn.
2. **The scanner counts anti-correlated bots as the crowd.**
   - The score uses |correlation| > 0.5, and the lede says so ("or below −0.5").
   - Every sentence that interprets it then says "N bots trade like it".
   - For the default bot, three of its five "nearest neighbours" have correlations of −0.81, −0.80 and −0.77. Those bots trade *against* it: they are its counterparties, the opposite of a crowd.
   - In crowding language a crowded trade is a same-side trade. As built, a bot surrounded by its mirror images scores as "crowded".
3. **No status at the top.** Neither the `#v2` lede nor the story-page entry says the held-out test has not run. The entry ends "its result is shown in the same place whether it is a win or not", which implies there is a result to show. A recruiter who reads the entry, opens Part 2 and sees a leaderboard topping out at 0.84 against a classic tick of 0.18 leaves thinking Part 2 succeeded. You have to scroll 3,100 px to the word "Pending".
4. **"On the locked engine, persona markets were no further from value than classic ones"** (`v2-1440-light-simchart.png`).
   - This is true, but half of the reason is that **classic markets got worse**: 2.3% rose to 3.5%, and 9 of 50 seeds went more than 5% off value (`v2.json phase15.e2-v1fixed.aggregate.C`).
   - The chart shows it. The prose never says it, and the section title, "First, fix the simulator", claims a fix that the next paragraph partly takes back (the plain-prompt market became volatile).
   - "+8.99 points in part 1" has no interval, and two decimals disagree with the story page's "+9.0 [5.5, 12.8]" for the same quantity (`e2.json verdicts.H3.ci95`).
5. **The scanner archive stops at search round 1.** It holds R01 to R10 only. The `#v2` page's three leaders (R13, R11, R12) and all of round 2 are absent, yet `#v2` links to the scanner as "Pick a bot, see its crowd" right after the leaderboard. Nothing on the scanner says when the archive was frozen.
6. **Traceability of the scanner.** The caption cites the path `v2/results/scan_archive`, not a run ID. Per the git status at the start of this session, both `v2/results/scan_archive/` and `site/data/scanner.json` are untracked. The page cites an artefact that is not in the repository yet (lead item: commit it and give the scan a run ID that the caption prints).
7. **Minor:** the lede's "a fresh 40-bot pool" takes its 40 from `search.reference.C.n_slots`, the classic pool's size, not from any field describing W. Read it from the pre-registered W size in `v2.json`, or say "a pool the size of part 1's".

### Mobile problems (390 and 360)
- No horizontal overflow at 360 on `#v2`, three scanner bots or the story page.
- **The scanner puts the payoff 1.3 screens down.** The detail starts at y = 1,078 at 390, after the lede, the models caption, three controls and a 300 px inner-scrolling list (`scanner-390-light-fold.png`, `scanner-390-light-picker.png`). An inner scroll box inside a scrolling page is a scroll trap on touch.
- **The exposure axis clips "−0.8" to "0.8"** at the left edge (`scanner-390-light-detail.png`, bottom left). It reads as positive. Edge tick labels are also clipped on the Phase 15 axis ("12%") and the leaderboard axis ("0.0").
- **The leaderboard is about 930 px of 18 stacked rows** at 390 (`v2-390-light-v2-board.png`). The persona reference tick at 0.01 sits on the axis origin and is nearly invisible.
- **Final state, from the fixture** (`FIXTURE-null-final-390-light.png`):
  - the closed-loop tables' "Minus classic" cells wrap one word per line ("+1.00 / points / (95% / CI / 0.00 / to / 2.00)"), giving about 120 px rows;
  - the "Band-only variant (exploratory), run final-cl-band" caption runs off the right edge.
  This is not visible today because `final` is null, but it will be on launch day.
- `#v2` at 390 is 5,682 px. That is acceptable for its content once the leaderboard is shorter.

---

### Fixes, ranked by impact (each under 30 minutes)

1. **Take the 40-bot reference ticks off the 16-bot leaderboard** (`v2.ts searchSection`).
   - Delete the `refRows` block. Replace it with one sentence in the caption: "Part 1's pools are not drawn: they have 40 bots against 16, and this score falls as a pool grows. The held-out test compares pools of equal size."
   - *Lead follow-up:* if a reference is wanted, `aggregate_v2.py` should score C, P and N on random 16-bot subsets (mean and spread over draws) and write them. Only then draw them, as ticks with that spread.
2. **Stop calling counterparties "the crowd"** (copy in `scanner.ts`; `explanation` comes verbatim from `aggregate_v2.py scanner()`).
   - Minimum, copy only:
     - replace "N bots trade like it" with "N bots move with or against it";
     - lede: "…done by bots whose trading moves with it or against it (correlation above 0.5 or below −0.5)";
     - mark each negative neighbour row with "trades against it" beside the correlation.
   - *Better, lead:* compute crowding on same-side bots only (corr > 0.5) and show "against it" as a second number. That matches what a quant means by crowding.
3. **Say "pending" at the top, generated from `final === null`.**
   - Under the `#v2` h1: "The held-out test has not run yet. Below: the simulator check, and the search so far (N recipes, not a test)."
   - Entry section, last sentence: "The held-out test has not run yet; this section will say how it came out, win or not." That needs a small hook in `main.ts` that reads `v2.json`. Otherwise use static text until `final` exists, and treat a failure to update it as a launch blocker.
4. **Phase 15 copy and title** (`v2.ts phase15Section`).
   - Retitle the section "First, check the simulator".
   - Add the clause, from the same fields: "classic markets were also further from value than in part 1 (2.3% to 3.5%; more than 5% off in 9 of 50 seeds), so part of the gap closed from below."
   - Print part 1 as "+9.0 points (95% CI 5.5 to 12.8)" from `e2.verdicts.H3.ci95`, at the story page's precision.
5. **Date the scanner archive and point it at a run.**
   - Lede, generated from the pools present: "The archive holds part 1's pools and part 2's search round 1 (R01 to R10); later rounds are not scanned yet."
   - Caption: the scan run ID, not a path.
   - *Lead:* commit `v2/results/scan_archive` and `site/data/scanner.json`, or rescan with rounds 2 and 3 before launch.
6. **Phone scanner: detail first, list below, no inner scroll** (`styles.css` media query below 700 px, about 15 lines).
   - Order the detail above the picker. Drop `max-height: 300px` on `.scan-list` and show 8 rows with a "Show all N bots" button.
   - Fix the clipped edge labels: in `drawExposures`, anchor the first tick `start` and the last tick `end` when narrow, and do the same in `phase15Chart` and the leaderboard axis.
7. **Keyboard and contrast on the scanner list.**
   - The list puts up to 420 links in the tab order between the controls and the detail. Use a roving tabindex: only the current item gets `tabindex=0`, and Up/Down move between items. Alternatively, add a "Skip to the chosen bot" link after the order toggle.
   - The selected row's summary and score (`.sl-sum`, `.sl-c` on `aria-current`) are 4.26:1 in light and 3.88:1 in dark at 13 to 14 px, which fails AA. Use `--ink` on the selected row.
8. **Put the badge device where it is earned.**
   - Scanner: draw a 20 px badge beside every card-pool bot in the list and in the neighbour rows (`badgeSvg` is already imported).
   - Disambiguate the same-card neighbour: "SPQ P40, replication session". Add one generated sentence when a neighbour shares the bot's persona card: "Its own persona card, written in another session, is neighbour 3 (+0.69)." That sentence is the scanner's best story.
   - `#v2`: put SPQ's badge on the "Persona bots without SPQ" row, as the H3 chart does on the story page.
   - Pick the default bot as the most crowded **card-pool** bot, so the first view has a badge, and say so ("Default: the most crowded persona bot").
9. **Final-state template, before it is needed** (`v2.ts finalSection`, `styles.css`).
   - Fix the H5 regex (see "Null vs win" above).
   - Shorten the qualified win heading to two lines: "…more independent traders than the classic designs and the persona bots, but only by spreading its trading more evenly, and not under every robustness check."
   - Below 560 px, put the closed-loop CI on its own line (`.ci-cell { display: block }`), drop "points" and "95% CI" inside cells (keep them in the column header) and let the caption wrap.
   - Replace the stale iter8 null fixture PNG.
10. **One name per recipe, and the rug's pile at zero.**
    - Scanner: run ids through the same `recipeName`: h2 "R01 persona active, bot 3", meta "Part 2 search batch R01 persona active".
    - Remove the "round N" tags from the leaderboard.
    - The crowding rug hides that 163 of the 388 active bots score exactly 0 (42%); they collapse into one hairline at the origin. Add to the caption, generated: "163 of 388 active bots score 0". Or stack the zero bin as a short bar.

### Quality-floor checklist

| Item | Result |
|---|---|
| Responsive to 360 px, no horizontal overflow | **Pass.** `scrollWidth` 360 on `#v2`, `#scanner/P/P40`, `#scanner/R01…s03`, `#scanner/C/C01` and the story page. Clipped edge tick labels noted (fix 6) |
| Visible keyboard focus | **Pass.** A 2 px solid outline on every tab stop on both pages, including `summary`, the select, the input, the radios, list links and the focused detail `h2` after Enter (`scanner-1440-light-focus.png`, `scanner-1440-light-focus-after-enter.png`, `v2-1440-light-focus-summary.png`). Mouse selection shows no ring on the heading (correct) |
| Keyboard usability | **Fail (scanner).** Up to 420 sequential tab stops in the list (fix 7) |
| `prefers-reduced-motion` | **Pass / not applicable.** `document.getAnimations()` is 0 on both pages with and without the preference. Neither page animates |
| Contrast AA | **Fail (scanner, selected row only):** 4.26:1 light and 3.88:1 dark (fix 7). `#v2`: 0 failures of 567 text nodes, both modes. The script also flagged "SPQ" at 1.02:1 in dark; that is an artefact (letters measured against the page instead of the jacket rect) |
| Light and dark | **Pass.** Both pages render correctly in both (`v2-1440-dark-full.png`, `scanner-1440-dark-full.png`) |
| Console errors | **Pass.** 0 errors and 0 warnings across all routes, widths and modes |
| JS budget (≤ 200 KB gz initial) | **Pass.** Initial 52.6 KB, route chunks 10.0 and 5.7 KB |
| Every number from `site/data` | **Pass with one nit:** "40-bot pool" is read from the classic pool's size (misleads 7). No placeholders in the production build. Fixture numbers appear only under `?mock=` in dev, with a banner |
| "In this simulator", no real-market claims | **Pass.** Both ledes. The scanner adds "it says nothing about real markets" |
| Exploratory items labelled | **Pass.** Phase 15 is tagged in the heading, caption and band-only paragraph. The scanner says "research prototype … not a test, not pre-registered" twice. The leaderboard caption says "not a test", but the heading "The search" carries no qualifier; consider "The search (not a test)" |
| Null gets the same prominence as a win | **Pass structurally.** Template asymmetry and stale fixture noted (Null vs win, fix 9) |
| No tells (eyebrows, "A · B · C", arrows on buttons, monospace labels, gradients, cards, scroll reveals) | **Pass.** The admin-panel layout of the scanner is the one generic pattern (generic 4) |
| Signal red only for crash and clones | **Pass.** No Signal on any of the three surfaces |
| Uppercase only on badges | **Pass** |
| The one memorable device used | **Fail on `#v2`** (no badge anywhere). **Weak on the scanner** (badge only when a card-pool bot is selected; not on the default view) |

---

## Critique round 4 (16 December 2026): site iteration 6 (commit d6812f1). Last Phase 10 round

Build: `npm run build` passes check-dist. JS is 59.2 KB gz in total: the initial chunk is 51.0 KB, the explorer chunk 6.9 KB and the mixer chunk 3.3 KB. CSS is 6.0 KB gz. The only build warning is the known empty `SITE_ORIGIN`. I served `dist/` with `vite preview` on port 4191 and stopped it afterwards. Console: 0 errors and 0 warnings across the story page, `#mixer`, `#bot/P/P40` and `#compare`, in both modes, with the replay played into the shock window.

Heights:

| Width | Height | Last round |
|---|---|---|
| 1440 | 7,197 px | 7,768 |
| 390 | 12,112 px | 13,041 |
| 360 | 12,712 px | n/a |

Results start at y = 5,411 at 390 (was 6,726). The `#mixer` page is 1,177 px at 1440 and 1,366 at 390.

Screenshots are in `site/screenshots/critique-4/`:
- Full pages: `1440-light-full.png`, `1440-dark-full.png`, `390-light-full.png`, `390-dark-full.png`
- Hero: `1440-light-hero.png` (end state), `1440-light-hero-mid.png` (true mid-merge), `390-light-hero.png`, `390-dark-hero.png`
- Story sections: `1440-light-twins.png`, `1440-light-shock.png`, `1440-light-shock-playing.png`, `1440-light-shock-playing-inshock.png` (step 1546), `1440-light-h3-replicate.png`, `1440-light-replicate.png`, `1440-dark-replicate.png`, `390-light-shock.png`, `390-dark-shock.png`, `390-light-replicate.png`
- Routes: `1440-light-mixer.png`, `390-light-mixer.png`, `1440-light-bot-P40.png`, `390-dark-bot-P40.png`, `1440-light-compare.png`
- Focus: `1440-light-focus-play.png`

### Verdict in one paragraph
Iteration 6 did what round 3 asked. The mixer is off the story page, Method is generated from `meta.json`, the H3 exploratory rows are hollow, the phone legend no longer overlaps, and the page is 570 px shorter. All four round-3 must-fixes are resolved. What is left is smaller and more specific:
- **One encoding clash introduced by the fixes.** The replication chart now draws the pre-registered rows hollow and the exploratory rows filled. That is the opposite of the H3 chart 60 px above it.
- **Three copy and number slips found by checking against data:**
  - the twins "13% of distinct tokens" is really 13% of token 4-grams;
  - the Haiku pool's 5 silent bots are unexplained, although the field now exists;
  - the mixer sentence counts runaways under two different definitions.

None of these is a design rework. All four are under 30 minutes each.

### The one memorable thing
**It is still the grey 24-bot pile beside the coloured persona badges, and it holds up.**
- At 1440 × 900 the headline, dek, both fields and the first line of the persona note are above the fold (`1440-light-hero.png`). At 390 × 844 the plain-prompt pile and the first persona band are visible without scrolling (`390-light-hero.png`, `390-dark-hero.png`).
- The mid-merge frame is still the best image on the site (`1440-light-hero-mid.png`). The N badges collapse into a deck while the persona badges scatter towards their bands.
- The badge rows in the H3 chart (SPQ, RTQ and PGX) are the device's best second use (`1440-light-h3-replicate.png`).
- The replay strip is the worst: 29 chips in a row (see SHOULD-4).

---

### Round 3 must-fixes: resolved?

| Round 3 item | Status | Evidence |
|---|---|---|
| MUST-1, mixer off the story page | **Resolved.** It is on its own lazy route `#mixer` (3.3 KB chunk), linked from one sentence under the replication module and from the footer. The recovery chart and "crash depth" are gone, and there is no Signal on it | `1440-light-mixer.png`. But the reconciliation sentence has a new definitional slip (**MUST-4**) |
| MUST-2, Method copy and call count | **Resolved.** "82 model calls for the pre-registered pools (cap 120), then 146 exploratory calls, 228 in all (raised cap 250)". Limits names claude-opus-5-5 for the pre-registered pools and Haiku/Sonnet for the exploratory ones, both from `meta.json` | `1440-light-full.png` (Method). Wording nit in SHOULD-9 |
| MUST-3, exploratory rows in the H3 chart | **Resolved.** Hollow dots, `--ink-2` bars, regular-weight `--ink-2` values, coloured badges, and a caption that opens "Hollow rows are exploratory and post-hoc". The heading carries "in an exploratory re-run" | `1440-light-h3-replicate.png`. The replication chart now inverts this convention (**MUST-1**) |
| MUST-4, phone replay legend | **Resolved.** Two rows with short labels, measured before the plot. Nothing overlaps at 390 or 360 | `390-light-shock.png`, `390-dark-shock.png` |

Round 3 should-fixes:
- **Done:**
  - classic line drawn only to the playhead (SHOULD-1, `1440-light-shock-playing-inshock.png`);
  - phone grid drawn in row bands (SHOULD-2; checked on the replication chart, which uses the same code path);
  - caption overhang (SHOULD-3; measured: H3 caption ends at y 5,296 and the next heading starts at 5,315; replication caption ends at 5,944 and Method starts at 6,047; no collisions);
  - one margin voice (SHOULD-5);
  - sandbox note in the main column (SHOULD-7);
  - H3 points to the replication (SHOULD-8);
  - H3 paragraph cut to 7 lines (SHOULD-9);
  - hero dek with "(correlation 0.5 or more)" (SHOULD-10);
  - step number on the scrubber and footer wording (NICE).
- **Half done:** replication reference rows (SHOULD-6). They are drawn at reference weight, but with the wrong mark (MUST-1), and the Haiku n = 15 is still unexplained (MUST-3).
- **Not done:**
  - replay caption 450 px from the strip at 1440 (SHOULD-4);
  - phone length (SHOULD-11, 12,112 px);
  - twins bracket, quieter strip, Speed and Market labels (NICE).

---

### MUST-FIX

**MUST-1. "Hollow" means pre-registered in one chart and exploratory in the chart directly above it.** (`1440-light-h3-replicate.png` then `1440-light-replicate.png`; `390-light-replicate.png`)
- In the H3 chart, filled means pre-registered and hollow means exploratory.
- 60 px lower, in "Does it replicate?", hollow grey means pre-registered (for reference) and filled ink with bold values means the new exploratory pools.
- A reader who just learned the H3 key reads the replication chart backwards. A screenshot of the replication chart alone shows the exploratory pools as the bold, primary results and the pre-registered pool as faded background, which is exactly the "exploratory replaces pre-registered" look the brief forbids.
- On top of this, the H1 chart uses hollow for "inside the shock markets (pre-registered sensitivity)", and the mixer page uses hollow for "plain-prompt bots". That is four meanings of one mark on one site.

Fix (about 20 minutes, `results.ts`, `stretch.ts`):
- Site rule: **a filled ink dot appears only for a pre-registered primary estimate; hollow always means exploratory.**
- In the replication chart, draw the new pools as hollow dots with `--ink-2` bars. That is the same `Row.secondary` style as the H3 exploratory rows, but keep their values in `--ink`, since they are this figure's subject.
- Draw the pre-registered reference rows as a 10 px vertical tick in `--ink`, with no dot and no bar. That is the same mark as the "shuffled" reference in H1, so tick means reference everywhere.
- Change the caption to: "Hollow: new pools (exploratory). Tick: the pre-registered pool, for reference."
- For H1 and the mixer, see SHOULD-1.

**MUST-2. The twins sentence describes the code-overlap metric wrongly.** (`1440-light-twins.png`)
- The page says "Of the distinct tokens in their code, 13% appear in both."
- The 0.13 is `token_jaccard` from `scripts/analyze_e3.py`. That is the Jaccard index of **token 4-gram shingles** (`token_shingles(src, n=4)`), not of distinct tokens. Single-token overlap between two Python files that both start `import math / import numpy as np / class Strategy / def on_tick(self, obs)` would be far higher than 13%.
- The current wording makes the two files sound more different than they are. A quant who opens `#compare` and sees the shared skeleton will catch it. `#compare` and every bot page say "their code shares 13% of its token 4-grams", which names the right unit but has the wrong denominator: Jaccard divides by the union of both files, not by one file.

Fix, one sentence in `made.ts` and one in `explorer.ts`: "Of the four-token sequences in either file, 13% appear in both (Jaccard)." In the explorer, write "their code overlaps 10% (Jaccard of token 4-grams)". The E3 intro's "similar code did not mean similar behavior (0.08, 666 pairs)" is correct.

**MUST-3. The Haiku row, "14.0 of 15", still hides that a quarter of the pool never traded, and the data to say so now exists.** (`1440-light-replicate.png`)
- `stretch.json zero_variance_excluded.PH` = `{n_bots: 20, excluded_zero_variance: 5}`, added in d6812f1.
- The page makes exactly this caveat for the main persona pool ("the three persona bots that never traded are left out; dividing by 40 gives 0.70"). It does not make it for a pool where 5 of 20 never traded, and that pool scores 0.94 minds per bot, the second-highest row in the figure.
- Persona-card Haiku bots look almost perfectly independent largely because silent bots are dropped and the rest rarely trade (median activity 0.091).

Fix:
- Generate a clause per row from `zero_variance_excluded`: "Bots that never traded are left out of each pool: 5 of 20 Haiku bots, 3 of 40 in the pre-registered persona pool, 1 in the new sessions, 1 in each of the one-line and be-original pools; none in the others."
- Or append "(5 never traded)" to the Haiku row's value label.
- Remove the NEEDS-LEAD note from DESIGN_NOTES.

**MUST-4. The mixer page counts runaways under two definitions in one sentence.** (`1440-light-mixer.png`)
- "In 30 of the 180 mixed persona runs the price ran more than 50% from value; all thirty contained SPQ (P40), but the same runaway also happened in 2 of 50 markets of a prompt-variant pool with no SPQ … so it comes from the simulated market maker following orders that rest far from the price."
- **Where the 30 comes from.** `mixer.ts runaways()` = `runaway + shock_runaway`, which is 22 shock-independent runs (before the shock or in the no-shock twin) plus 8 shock-only runs. This matches `results/aggregate/tables.md` (4/4/4/4/2/0/2/2 plus 0/0/0/1/2/1/0/4).
- **Where the 2 comes from.** It is `e2.pools.A1.runaway.seeds_pre_or_twin_above` = [5005, 5044], the shock-independent kind only. Under the definition used for the 30, A1 is **3 of 50**: seed 5003 reached 10.2× F after the shock (`seeds_max_above`).
- **What "so it comes from the simulated market maker…" covers.** The explanation is the DEVIATIONS.md finding about shock-independent runaways. It is applied here to all 30, but 8 of them passed the no-shock test and are therefore caused by the shock by construction.

Fix (copy only, from the same fields): "In 30 of the 180 mixed persona runs the price left 50% of value: 22 before the shock or in the same seed without it, 8 only after the shock. All 30 contained SPQ (P40). A prompt-variant pool without SPQ did the same in 3 of 50 (2 and 1). The runs that left before the shock or without it come from the simulated market maker following orders that rest far from the price (paper, section 5.7)."

**Launch blocker (lead, carried since round 2):** `SITE_ORIGIN` and `meta.repo_url` are still empty. The build warns that `og:image` is relative, and Method still says "paths in the project repository, not linked from this page yet". The page cannot do its second job (verify in two minutes) once deployed until these are set. This is not a designer item, but nothing should ship without it.

---

### SHOULD-FIX

1. **Finish the mark rule from MUST-1 on the other two charts.**
   - H1: draw "inside the shock markets (pre-registered sensitivity)" as a smaller filled dot in `--ink-2` (r 3), not hollow. It is pre-registered, so it should not wear the exploratory mark.
   - Mixer: persona as a filled ink dot and plain prompt as a filled Slate dot, with the legend in the caption. All the mixer data is exploratory, so either mark is acceptable once the page says so, but do not reuse hollow for "plain prompt".
2. **SPQ's own page does not say why SPQ matters.** (`1440-light-bot-P40.png`) The H3 badge rows link to `#bot/P/P40`. A reader who follows the link gets activity, a twin and a position chart, and not one word about deep bids, the best bid at the peak, or the leave-one-out result. For bots listed in `e2.peak_owners_P` or `robustness.leave_one_out_top`, add one generated sentence: "In the sell-shock test its bid was the best bid at the largest gap in 35 of 50 persona seeds; without it, persona minus classic was −0.01 points (exploratory, runs e2-peaks-fix and e2-loo-fix)." Do the same for RTQ (3 seeds, +4.30) and PGX (+4.46).
3. **The bot and compare pages replay seed 5012, but the story page replays seed 5022.** (`1440-light-bot-P40.png`, `1440-light-compare.png`) `explorer.json crash.seed` is 5012, which was the median persona seed of the **pre-fix** run `e2-main`. After the fix, the story picked 5022 as the median. The caption is not false, but it is a stale choice that a careful reader will notice ("why a different seed?"). Lead: regenerate `explorer.json` with `crash.seed` taken from `replay_P.json`.
4. **Replay strip: oxblood jackets and Signal "selling" outlines are indistinguishable at 33 px.** (`1440-light-shock-playing-inshock.png`, `1440-light-focus-play.png`)
   - ANQ, GLZ, LGQ, HXQ, ARJ and HDZ are oxblood `#8C3B3B`. SPQ and BDZ selling inside the window get a 2 px `#D2342A` frame. At this size they read as the same red.
   - Two fixes, each about 15 minutes:
     - Show only bots that traded in the last 10 steps plus the best-bid holder, as the phone already does (`390-light-shock.png`, 4 chips at step 1559). This also quietens the device.
     - Mark "selling" with a 3 px Signal bar under the chip, not a frame recolour.
5. **The replay key is still 450 px below the strip at 1440** (round 3 SHOULD-4, `1440-light-shock.png`). The phone has the right solution: "Ringed: holds the best bid. Red outline: selling now", directly under the strip. Use it at 1440 too, and cut the margin caption to its source sentence.
6. **"Neutral prompt" in the replication chart; "plain-prompt bots" everywhere else.** The caption has to translate ("'Neutral prompt' is the request with no persona (the plain-prompt bots)"). Map the `pool_labels` strings to the page's own words ("Plain prompt", "Plain prompt + 'be original'") in `stretch.ts`, and delete the translation sentence from the caption.
7. **The H3 heading is four lines at 1440 and seven at 390.** It is a paragraph set in heading type. The badge rows and the paragraph already carry RTQ and PGX. Write: "After the same sell shock, persona-bot markets showed a larger price gap on both pre-registered measures; in an exploratory re-run without SPQ the difference disappears." That is three lines at 1440 and still names the qualifier.
8. **The skip link on sub-routes leaves the page.** On `#mixer`, `#bot/…` and `#compare`, "Skip to the results" navigates to `#results` on the story page, and the title changes back. On routes, retarget it to the route's `h1` ("Skip to the content"), or hide it.
9. **Method wording: "228 in all (raised cap 250)".** Who raised it, and why, is the interview question. Write: "…228 in all, after the owner raised the cap to 250 for the exploratory pools (DEVIATIONS.md, D3)."
10. **Phone length, 12,112 px** (carried). Put the replication chart's twenty-bot group behind "Show the twenty-bot pools" below 700 px wide (about 330 px saved). The rest of the phone length is honest content.

### NICE
- The "Exploratory, post-hoc." grey run-in still opens three paragraphs (twins, H1 subsets, H3). Set it in body italic at body size, so it reads as a qualifier rather than an eyebrow.
- Twins bracket: still an unlabelled empty U between LRQ and WMX (`1440-light-twins.png`). Delete it, because the sentence says 0.98.
- Chart annotation "RTQ's bid sets the price, −4.0%" vs readout "−4.05%". Use the same precision in both (two decimals in the annotation).
- `#bot` "Nearest twin: Overall and in its own pool: PNZ" reads as a template. When both are the same bot, write "Nearest twin: PNZ".
- `#bot` shock panel: the caption sits above the summary sentence ("Over fifty seeds…"), so the body sentence comes after its caption. Swap them.
- Speed and Market labels on the replay controls (carried).
- E3 intro: "its risk appetite predicted almost nothing (−0.05)". Add "about how often it traded", because risk vs turnover is 0.22 (n = 38) in the same table.

---

### What is still generic or confusing
1. **Mark semantics** (MUST-1, SHOULD-1): four meanings of a hollow dot. This is the most confusing thing left, and it confuses exactly the distinction the brief cares most about.
2. **The replay strip as a 29-chip tag row** (`1440-light-shock.png`). With red frames that blend into oxblood jackets, it is wallpaper. The phone version is better than the desktop one.
3. **The label/value readout strip** ("Price 96.57 / Gap from value −4.05% / Best bid 94.04, RTQ"). It still reads as a dashboard row. It is acceptable because it updates with the scrubber, but it is the last stat-strip on the page.
4. **The Tufte margin.** It now works mechanically (no holes, no collisions), but it remains a recognisable research-page template. It is acceptable for this audience.
5. **Grey run-in labels** (NICE).

There are no eyebrows above headings, no "A · B · C" strings, no arrows on buttons, no gradients, no shadows, no card grid, no scroll reveals, and no monospace outside code. Signal appears only for the shock bar, the in-window sell outlines and the shock band on bot pages. The mixer's red triangles are gone. Caps appear only on badges, apart from the `<title>` "ONE MIND" (acceptable) and the code.

### What to REMOVE this round (ranked)
1. **The two diagnostic rows in the H3 chart: "Largest 5-step median gap +2.14" and "Average gap over the window −0.21"** (about 56 px at 1440, about 90 at 390). Since the H3 paragraph was cut in iteration 6, no sentence refers to them. The paragraph quotes the *without-SPQ* 5-step median (−0.60), not the +2.14 with SPQ. Two unexplained exploratory rows under three badge rows make the chart harder to read. Replace them with one caption clause: "On spike-robust measures the difference is smaller: +2.14 points on the largest 5-step median gap and −0.21 averaged over the window (exploratory, run e2-diag-fix)." The chart then shows H3, H3b, and the three bots that carry it.
2. **The desktop replay strip down to active bots only** (SHOULD-4): from 29 chips to about 3 to 6.
3. **The twins bracket** (NICE).
4. **The "Neutral prompt" translation sentence** in the replication caption, once the labels match (SHOULD-6).
5. **On phones, the twenty-bot group** behind a details element (SHOULD-10).

### Number and sentence audit (against `results/aggregate/tables.md` and `site/data`)
Every number on the story page and the three routes traces to `site/data`. I checked:
- **Hero:** 3.6 and 6.4 of 40; 24 / 10 / 4 / 1 / 1 N piles (e1 `points` clusters 36, 33, 35); persona "3 alike" = cluster 13 {P16, P24, P39} = VGQ, RVZ, PNZ; "2 alike" = LRQ and WMX; 3 never traded; 27.9 of 37; median activity 5%.
- **Made and twins:** E3 −0.55 (−0.549), −0.05 (−0.0453, n = 38) and 0.08 (0.083, 666 pairs); LRQ–WMX 0.98 (0.983), 0.13 Jaccard (wording wrong, MUST-2); 211 lines.
- **Replay:** seed 5022; step 1559; RTQ 2 shares at 94.04 (6.56% below 100.64); mid 96.57; −4.05%; peak owners SPQ 35 (88.7%) and RTQ 3.
- **H1 and H2:** −0.39 [−0.39, −0.38], Bonferroni −0.39 to −0.37; 0.75 / 0.36 / 0.09; 0.70 = 27.85/40; subsets 69% at ≥ 50%; H2 +0.66 [0.65, 0.66] and +0.47 [0.46, 0.49].
- **H3:** 11.30% vs 2.30%; +8.99 [5.51, 12.84]; +9.38 [5.83, 13.29].
- **Leave-one-out:** SPQ −0.01 (−0.00014); RTQ +4.30 (P28 0.04297); PGX +4.46 (P14 0.04455; tables.md rounds it to 0.0445, the site to 4.46, both correct); others +5.5 (P39 0.0549) to +13.0 (P01 0.1299); without SPQ −0.60 [−0.72, −0.48] on the 5-step median.
- **H3 caption:** 7.8 mean steps above 5% (median 0); 75 no-bid steps; 1,572 of 2,000.
- **Replication:** P2 0.69 (26.7 of 39); P2 − C +0.33 [0.09, 0.58], 4% of +8.99; A3 0.27 vs N[1–20] 0.18; Sonnet 15.1 of 20; Haiku 14.0 of 15; A1 13.6 of 19; A2 18.7 of 19; same-card 0.31 (median 0.17), different 0.01.
- **Method:** 82 + 146 = 228 of 250 (DEVIATIONS D3); prereg 0a1b797faa9d; fix note 27.0 → 27.9 and +14.2 [9.7, 19.0] → +9.0 [5.5, 12.8].
- **Mixer:** medians 2.2 → 3.1% (plain prompt) and 2.1–2.9% to 40%, then 14.7% at 90% (persona); per-share counts 4/4/4/5/4/1/2/6 = 30. Mixing definitions: MUST-4.
- **Bot page SPQ:** 96%, 8.8 shares, 16,838 per tape, twin PNZ 0.58, 6.16 shares, 54% of seeds (from `explorer.json`; seed issue in SHOULD-3).

Does exploratory work ever look like it replaces the pre-registered results?
- **H3 chart:** no, fixed.
- **Hero, H1 and H2:** no. Every exploratory sentence carries its label.
- **Mixer:** no. It is off the page and labelled on its own page.
- **Replication module:** yes, visually (MUST-1). Its copy is careful ("These pools do not replace the pre-registered results above"), but the marks contradict it.

Real markets and money: nothing claims real markets, real money or live trading. "In this simulator" is in the headline, and Limits and the footer say it again. The persona cards still name historical venues ("New York stock exchange specialist post" on SPQ's card and page). That is the frozen-card issue from round 2, and it is for the lead's Limits line.

### Final quality-floor checklist
| Item | Result | Note |
|---|---|---|
| Responsive to 360 px, no horizontal overflow | **Pass** | scrollWidth 360 on the story page; 390 on `#mixer` and `#bot/P/P40`. Only the code block scrolls, inside its own box. No SVG text outside the viewport at 390 |
| Visible keyboard focus | **Pass** | `:focus-visible` gives a 2 px ink outline with a 3 px offset, including on the filled "Play the shock" button (`1440-light-focus-play.png`); 80 focusable elements on the story page. Sub-route skip link target is wrong (SHOULD-8) |
| `prefers-reduced-motion` | **Pass** | Sampled every 40 ms after "Sort by behavior": the badge transform takes 2 distinct values (grid, then sorted) with no intermediate positions, so a crossfade replaces the slide |
| Text contrast AA | **Pass** | Scripted scan of 252 visible text nodes (HTML and SVG) in light and 252 in dark: 0 below AA. Badge letters were checked in earlier rounds and are unchanged |
| Light and dark via `prefers-color-scheme` | **Pass** | `1440-dark-full.png`, `390-dark-full.png`, `1440-dark-replicate.png` |
| Console errors | **Pass** | 0 errors and 0 warnings on all four routes |
| Initial JS ≤ 200 KB gz | **Pass** | 51.0 KB initial; 59.2 KB with the lazy explorer and mixer chunks |
| Canvas replay, SVG badges | **Pass** | |
| No placeholder numbers; every number from `site/data` with a run ID | **Pass** | All traced (audit above) |
| One orchestrated motion | **Pass** | Replay motion only on Play or scrub |
| Signal only for the shock | **Pass** | It collides visually with the oxblood jacket in the strip (SHOULD-4) |
| No monospace small labels, no caps outside badges | **Pass** | |
| Exploratory clearly secondary to pre-registered | **Fail** | Replication chart mark inversion (MUST-1). Everything else passes |
| Copy honest and consistent with data | **Fail (minor)** | Jaccard description (MUST-2), Haiku exclusions (MUST-3), mixer definitions (MUST-4) |
| Verifiable from the page (repo links, og) | **Fail** | `repo_url` and `SITE_ORIGIN` empty (lead, launch blocker) |
| Page length proportionate | **Pass (near)** | 7,197 at 1440 against about 7,000. Removal 1 plus SHOULD-7 brings it under 7,150. 12,112 at 390 |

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
