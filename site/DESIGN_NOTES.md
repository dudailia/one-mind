# ONE MIND site: design notes

## Sprint round 3 (19 Dec 2026): true failure copy, selection is not focus, phones open on the picture, routes load only their data

Answers `CRITIQUE.md` "Sprint round 2" (must fix 1–8, remove 1–3) and the lead's stranger tests on the round-2 build
(Lighthouse per route, WebKit preload warnings, axe, links). No number changed; every number is still read from
`site/data/*.json` at load time. Screenshots ("after" set, viewport only): `screenshots/sprint-r3/`.

### Removed (named, as the sprint rule asks)
1. **The pre-filled readouts on phones** (critique remove 1). Below 761 px the two readouts are empty (and take no
   room, `.readout:empty`) until a badge is tapped. The persona field rises: three full persona rows stand above an
   844 px fold at 390 (measured in `scripts/shoot-hero.mjs`, `phone-fold-390x844`), and "It stands in a stack of 24"
   no longer appears before any stack exists. The pre-filled readout stays at 761 px and wider (inset in the corner at
   1024+, under the figure at 768), without a ring.
2. **The selection ring on load, at every width** (critique remove 2). The ring is drawn only for a badge the reader
   chose (hover, focus or tap: `Side.picked`). Tabbing to N01 now changes the screen: 0 rings on load, 1 after the
   third Tab (`focus-1440-tab3.png`).
3. **The readout's grey sans stats style** (critique remove 3). Persona line, quote and stats are one serif paragraph
   in ink, the quote italic; three treatments remain (bold ID, the paragraph, the link).
4. Also gone: the four `<link rel="preload" as="fetch">` tags (replaced, see WebKit below), the static figure titles in
   `index.html` ("The same request, again and again" over empty space), the empty figure frame in the static shell,
   and the third "did not load" note under the figure when e1.json fails (the dek and the plain side already say it).

### Must fix 1: the missing-data copy is true
- `load()` (src/data.ts) records every file that was requested and did not arrive (network error, HTTP error, not
  JSON); `didNotLoad(name)` reads it. Copy that used to say "not measured yet: experiment E1 has not written its
  results" or "fills in once … writes site/data/…" now checks first: a file that did not load is described as such.
- Hero dek when e1.json does not load: "The results file did not load, so this page cannot show the measurement. The
  study’s numbers are in the paper (PDF) and the repository." (links: `docs/paper.pdf` and the repository, from
  `REPO_URL` / `PAPER_PDF` in `src/config.ts`, so they work when meta.json fails too). The plain side says "The
  plain-prompt bots did not load (site/data/e1.json)."; the source line "Source: site/data/e1.json, which did not
  load. In this simulator." (`data-fails-e1-{1440,390}-light.png`.)
- Every other section and sub-page (`missing()`, `missingV2()`, explorer, mixer, scanner) uses `notLoadedNote()`:
  "<What> did not load. The data file site/data/<file> did not reach this page, so this part cannot be drawn. The
  study’s numbers are in the paper (PDF) and the repository." The old "not available yet" text stays only where the
  file loaded and the block is genuinely absent.
- Static shell: the dek in `index.html` reads "The figure did not load. The study’s numbers are in the paper (PDF) and
  the repository." The inline 4 s fallback now reveals it only when the page's script has not started
  (`html.booted` is set first thing in `main()`); a slow but running script keeps the hero hidden until the data has
  written it, so the shell sentence never flashes over a page that is still loading. Without `booted` the empty figure
  is not drawn (`script-fails-1440-light.png`).

### Must fix 2–8
2. Selection is not focus: see removed 2.
3. Phones: see removed 1 (`hero-390-light-fold.png`, three persona rows above the fold).
4. Focus order follows the picture at 1440: `#readout` and `#readout-p` come before `#fig-src` in the DOM (the grid
   places them). Measured Tab order: skip link, Replay, N01, PZK, "Open PZK’s page", e1.json.
5. Caption link ring: `.hero-more .cap` line-height 1.6 and `.cap a:focus-visible { outline-offset: 1px }`; the ring
   clears the line above (`focus-caption-1440-light.png`).
6. One serif paragraph in the readout: see removed 3.
7. The five-stacks explanation is its own two-sentence paragraph after the numbers; the parenthesis is "(the
   participation ratio)". The method section still carries "of the eigenvalues λ of a pool's correlation matrix".
8. Polish: the model name never breaks at its hyphens (`mname()` in copy.ts, used by `modelPhrase`, the part 2 model
   phrase and the scanner's source line); between 761 and 1000 px the readout sits above the source line
   (`.stacks.ro-below` areas); on phones the tapped readout sits directly under its floor, then the source line; the
   source line is `text-wrap: pretty` (no one-word "simulator." line at 390/360).

### Lead's findings
1. **Routes load only their data, and nothing shifts.**
   - The inline script in `index.html` adds `html.sub` before the first paint when the hash is a sub-page; CSS hides
     `<main>` and gives the sub-page at least a screen of height, so the footer starts below the fold.
   - `main.ts` builds the story page only when it is shown (`initStory`, once). On `#v2`, `#scanner` and the bot pages
     the story's sections, and so bots.json, the replays, e3, stretch, are never requested. `whenNear()` ignores an
     element that is not rendered (it used to fire at once inside the hidden `<main>`), and the router re-checks after
     showing the story. The footer is written for every route (`initFoot`).
   - The remaining shift on `/#v2` mobile (0.20, `p.v2-lead`) was the serif face arriving late (discovered only when
     the page's text rendered) and reflowing the lead; the roman Newsreader is now preloaded next to the sans.
   - Code in code blocks is 12 px (`pre.code code { font-size: inherit }`, `pre.code` 0.75rem); it was 11.2 px, which
     Lighthouse flagged as illegible on the bot pages (best practices 96).
2. **WebKit preload warnings.** WebKit never matched `<link rel="preload" as="fetch" crossorigin>` to the later
   `fetch()` and warned on every route. The preloads are replaced by an inline script (added by `vite.config.ts`,
   `startHeroData`) that starts the downloads itself and leaves the promises on `window.__omData`; `load()` takes each
   one once and fetches again if it failed. It also starts the route's own big file early (`#v2`: v2.json;
   `#scanner`: scanner.json and v2.json; bot pages: explorer.json and bots.json). Checked in WebKit (Playwright 1.66
   in Docker): every data file and font is requested once on `/`, `/#v2`, `/#scanner`, `/#bot/P/P01`, and the console
   is empty.
3. **axe (WCAG 2.0/2.1 A and AA):** charts whose rows carry badge links are `role="group"` with their name
   (`intervalChart`, part 2's pools chart); charts without links stay `role="img"`. The twin badge link on bot pages
   (a duplicate of the text link next to it) is `tabindex="-1" aria-hidden="true"`. The classic designs on `#bots`
   have no aria-label: their name is the visible id plus visually hidden text. Result: 0 violations on `/`, `/#v2`,
   `/#scanner`, `/#bot/P/P01`, `/#bots` at 1440, 1024, 768, 390 and 360, light, light with reduced motion, and dark
   (75 page states). The keyboard walk finds a visible ring on every stop.
4. **Links:** `repoLink()` uses `/tree/main/` for directories (no extension in the last path segment: generation/raw,
   bots) and `/blob/main/` for files. The paper PDF is linked next to the paper in Method ("docs/paper.md (also as a
   PDF)") and in the footer ("the paper as a PDF").

### Lighthouse (12, headless Chrome for Testing, behind `gzserve.mjs`)
Performance / accessibility / best practices / SEO; CLS in brackets. Before = the round-2 build (dist as of a5c08d5).

| Route | Preset | Before | After |
|---|---|---|---|
| `/` | mobile | 98 / 100 / 100 / 100 (0) | 97 / 100 / 100 / 100 (0) |
| `/` | desktop | 100 / 100 / 100 / 100 (0) | 100 / 100 / 100 / 100 (0) |
| `/#v2` | mobile | 73 / 100 / 100 / 100 (0.355) | 96 / 100 / 100 / 100 (0) |
| `/#v2` | desktop | 75 / 100 / 100 / 100 (0.951) | 100 / 100 / 100 / 100 (0) |
| `/#scanner` | mobile | 59 / 100 / 100 / 100 (0.497) | 91 / 100 / 100 / 100 (0) |
| `/#scanner` | desktop | 74 / 100 / 100 / 100 (0.983) | 100 / 100 / 100 / 100 (0) |
| `/#bot/P/P01` | mobile | 77 / 96 / 96 / 100 (0.475) | 92 / 100 / 100 / 100 (0) |
| `/#bot/P/P01` | desktop | 76 / 96 / 100 / 100 (0.999) | 100 / 100 / 100 / 100 (0) |

Bytes per route after: `/` 213 KB, `/#v2` 234 KB (was 539), `/#scanner` 426 KB (was 732), `/#bot/P/P01` 410 KB (was
576). Mobile LCP: `/` 2.5 s, `/#v2` 2.6 s, `/#scanner` 3.5 s (scanner.json is 1.25 MB raw; the page needs it),
`/#bot/P/P01` 3.3 s. `/` mobile moved 98 → 97 within run-to-run noise (LCP 2.2–2.5 s over three runs).

### Not done
- The plain side is still drawn as stacked badges whose back badges read as a ladder of strips (critique generic 5);
  the critique treats it as polish and does not ask for it in the last round.
- The stale static headline ("One model, many personas.") still shows in the script-fails shell; the critique accepts
  it. No headline is put into the HTML, because the headline is written from data.

## Sprint round 2 (19 Dec 2026): the readout where the eye is, a run ID on the first screen, five stacks explained, self-hosted fonts

Answers `CRITIQUE.md` "Sprint round 1" (must fix 1–9, remove 1–3) and the lead's Lighthouse findings. No number
changed; every number is still read from `site/data/*.json` at load time. Screenshots: `screenshots/sprint-r2/`.

### Removed (the sprint rule: each round removes at least one thing)
1. **The instruction line** ("Hover or tap a badge to meet that bot; … dashed badges never traded."). The readout now
   opens on a bot: the front badge of the tallest plain-prompt stack (N01 in e1-fix, chosen in code as `seq[0]`, not
   hard-coded). The legend half moved into the caption under the paragraphs.
2. **The dead band above the persona floor row.** The persona field now has one even row gap (see below).
3. **Replay's border box.** It is a text button after the title, on its baseline.
4. Also gone: the bold count labels (the figure's second label style), `.btn.small` and the `.side-actions` slot, the
   three Google Fonts requests, and the e1 run repeated in the caption (it is in the source line now).

### What changed
1. **Readout where the reader is looking** (must fix 1). Three placements, chosen in `placeReadout()`:
   - side by side, when it fits: in the plain side's empty corner, right of the 24-stack, top-aligned with it, above
     the 10-stack. JS measures every one of the 80 bot texts at 16, 15 and 14 px in that box and uses the largest
     size at which the tallest one fits (1440: 16 px; 1024: 14 px), so a long persona never runs into a stack. While
     the forty separate badges stand there before the collapse, the readout waits and arrives with the count labels.
   - side by side without room (761–1000 px or so): under the figure, as before.
   - phones: one readout per side, directly under that side's floor (plain: under the source line; persona: under
     the persona floor). After a tap, if the readout is cut off by the bottom of the screen it scrolls up just enough
     (`block: 'nearest'`, instant under reduced motion). Checked at 1440×820 and 390×664.
   The ring marks the bot the readout describes (on phones one ring per side).
2. **Run ID on the first screen** (must fix 2). Directly under the floor: "From e1.json, run e1-fix (pre-registered).
   In this simulator." Built from `e1.run_id`; falls back to the generic source sentence when it is missing.
3. **Five stacks against "about four"** (must fix 3), end of the first paragraph under the figure, from data (stack
   count from `e1.points`, linkage and cut parsed from `e1.embedding_method`): "The figure’s five stacks come from one
   cut: average-linkage clustering that merges bots while their average behavior correlation is 0.5 or more. The 3.6
   instead counts all the correlations at once (the participation ratio of the correlation matrix’s eigenvalues), so
   it need not equal the number of stacks." Average linkage on 1 − corr cut at 0.5 merges while the average
   between-group correlation is at least 0.5, hence "average behavior correlation". The paragraph's first sentence now
   says "stand in one stack" (the cut moved to the new sentence).
4. **Collapse sooner** (must fix 4): the font wait is capped at 0.6 s (the headline face is preloaded) and the extra
   delay is 120 ms, down from 1.5 s and 700 ms. The count labels start 600 ms after the last badge starts and finish
   with it (they used to arrive about 0.5 s after it). Reduced motion: the same crossfade.
5. **Replay** (must fix 5): `<button class="replay">` inside the title paragraph, underlined text in `--ink-2`,
   500 weight, 24 px tall target (44 px on coarse pointers via padding with negative margin, so the line box does
   not grow). At 768 it sits after "The same request, forty times", on the plain side.
6. **Persona field** (must fix 6). Columns are chosen from [8, 7] so the lone bots fill whole rows (32 = 4 × 8 in
   e1-fix); the floor row holds the stacks, each followed by a free cell while cells are spare (room for "3 alike"),
   and the never-traded bots right-aligned under one label. If no choice divides evenly, the partial top row is
   right-aligned. One even gap for every row, `max(0.45 bh, (mP − 1)·off + 0.2 bh)`, so the 3-stack rises into a
   normal gap with 0.2 bh of air; the offset is solved so the 24-stack is still exactly as tall as the field.
   Eight columns make badges smaller on phones (letters about 10 px at 390, 9.7 px at 360), so below 440 px the
   badge takes 0.88 of its cell instead of 0.84. `og.png` uses the same rules.
7. **Run IDs never break** (must fix 7): `rid()` in `copy.ts` wraps an escaped run ID in `.nowrap`; every
   `run ${…}` / `runs ${…}` in the site's copy uses it (42 places plus the joined lists).
8. **Readout link focus ring** (must fix 8): the link is on its own line (`.go`, 6 px top margin); the ring no longer
   touches the line above (`focus-readout-link-1440x820-light.png`).
9. **One label style** (must fix 9): every figure label is `.stack-note`, Schibsted 500 14 px (12.5 px on phones)
   in `--ink-2`. The words are one vocabulary on both sides: "24 alike", "alone", "3 alike", "never traded".
10. Smaller: the dek is `text-wrap: balance` (no one-word last line at 1440); the readout capitalizes the venue
    ("Co-located high-frequency trading rack"); the caption now carries the legend.

### Lighthouse findings (lead's run)
- **CLS 0.63 → 0.** Rather than guessing the figure's height per breakpoint in CSS (it depends on the data: rows,
  stack sizes), the hero is hidden (`visibility`) and holds `100svh` until `initHero` has written headline, dek and
  figure (`.js .hero:not(.ready)`; a 4 s inline fallback adds `ready` if the script fails; without JS the static text
  shows). Everything below the hero starts below the fold, so nothing on screen moves. Measured with a
  layout-shift observer in `scripts/shoot-hero.mjs`: 0 to 0.009 at all widths, 0.0016 and 0 under throttling.
- **Render-blocking Google Fonts → self-hosted.** `public/fonts/`: Schibsted Grotesk (variable 400–900, latin,
  47 KB) and Newsreader roman (400–500) and italic (400), latin. Both SIL OFL 1.1 with no Reserved Font Name; the
  licences are next to the files. Source: Fontsource 5.3.1 (`@fontsource-variable/*`, installed in a scratch
  directory, not a site dependency). Newsreader was instanced with fontTools at its default optical size, 18, which
  is the body size, cutting it from 132 KB to 37 KB (italic 147 → 23 KB). `font-display: swap`; only the headline face
  is preloaded. Fallback faces `Schibsted Fallback` (Arial, size-adjust 103.4 %, ascent 94.5 %) and `Newsreader
  Fallback` (Georgia, 91.3 %, 80.5 %), metrics measured with fontTools, so the swap barely moves a line.
- **LCP (the dek).** The four files the hero reads (e1, personas, meta, e2) are preloaded; the tags are injected
  after Vite's HTML step by `preloadHeroData()` in `vite.config.ts` (written in `index.html`, Vite bundled them as
  hashed assets and the preloads went unused). In production `fetch` uses the default cache mode so the preloads
  are reused (Vercel already revalidates). `main.ts` writes the hero before awaiting e3. No number is put into the HTML.
- **heading-order:** the persona card and code pane used `<h4>` under an `<h2>`; now `<h3>`.
- **label-content-name-mismatch:** the hidden-twin links (`a.one`) lose their `aria-label`; their name is their
  content, the badge letters (visually hidden text) plus the visible archetype.
- `public/robots.txt` (allow all): Lighthouse SEO flagged the missing file (the preview server answered with HTML).
- Local Lighthouse after the changes (headless Chrome for Testing, `vite preview`): mobile 97 / 100 / 100 / 91,
  desktop 100 / 100 / 100 / 91 (performance, accessibility, best practices, SEO), before robots.txt. CLS 0, mobile
  LCP 2.5 s, desktop 0.5 s. Remaining: 300 ms render-blocking CSS on mobile (8 KB, our only stylesheet), 23 KB unused JS.

### Not done, or done differently
- The critique asked for the corner readout "at 1024 and wider"; it is used wherever the measured text fits, which
  includes 1024 (at 14 px). Between about 761 and 1000 px it stays under the figure, which is on the first screen at
  768×1024.
- On phones the persona side is still below the fold (the two sides stack). Side by side at 390 px the badges would
  be about 18 px wide.

## Sprint round 1 (19 Dec 2026): one encoding for the hero, the short headline, the share image

Owner's critique of the 1440 px hero (`screenshots/sprint-before/hero-chromium-1440-light-fold.png`), item by item.
No number changed; every number is still read from `site/data/*.json` at load time.

### Plan, checked against the rules before building
- **Encoding.** One badge size, one stack rule (each badge in a behavior cluster sits a constant `off` px above the
  one in front of it, no slant, no rotation), one floor line under both pools. Plain-prompt pool on the **left**: it
  is what the headline says, so it comes first in reading order (and first on phones). Persona pool on the right:
  seven columns, lone bots in card order, then the stacks, then the never-traded bots, so the stacks and the dashed
  badges stand on the floor in the bottom row, exactly like the plain-prompt stacks.
- **Equal weight, no empty space.** `off` is solved so the tallest plain-prompt stack is exactly as tall as the
  persona field: `bh + (24 − 1)·off = rows·bh + (rows − 1)·gap + (3 − 1)·off` (clamped to 0.18–0.36 of the badge
  height). The 24-bot stack is the tallest thing on the page and touches the top of the persona field; nothing
  floats above or below it. Count labels ("24 bots", Schibsted 600, ink) sit under the floor, attached to each stack.
- **Front badge last.** Within a stack the front (bottom) badge is drawn last; the ones behind show only their jacket
  band and clip slot, so the 24-stack reads as 24 countable badges, not a grey slab.
- **Motion.** The only motion on the page: on load the plain side is forty separate badges in a grid as tall as the
  stacks, then each slides into its stack, front badge first (26 ms per badge, 70 ms per stack, 900 ms, cubic in-out).
  Reduced motion: a crossfade. The persona side never moves.
- **First instincts revised.** (1) A "40 → 4" arrow between the two sides: cut, the headline already says it and an
  arrow is decoration. (2) Counts as big numerals on top of each stack (bar-chart value labels): cut, they turn the
  hero into a stat chart; the counts stay small and under the floor. (3) Darker jacket for the plain badges to add
  weight: rejected, the height does that and grey keeps meaning "no persona".

### What changed
1. **One encoding** (items 1, 2). `src/hero.ts` rewritten. The persona activity bands ("Trade in half the bins or
   more" etc.) are gone from the figure; the activity caveat is now a paragraph under it, worded plainly: persona bots
   count as 27.9 minds, "but much of that spread comes from bots that barely trade: the median persona bot changed
   position in only 5% of ten-step stretches", and weighted by activity they are worth 5.4 against 3.6 (plain) and
   6.7 (classic), exploratory, runs e1-subsets-fix and e1-activity. Gated as before by `rareTradersCarry`.
2. **Data note.** The brief said persona stacks of 3, 3, 2. `e1.json` points give one stack of 3 (VGQ, P16/P24/P39),
   one of 2 (P25/P33) and three bots with no cluster (P10, P28, P29, never traded); a quick count that treats "no
   cluster" as a cluster reads 3, 3, 2. The figure draws what the points say: 32 lone, 3 alike, 2 alike, 3 dashed.
3. **Headline** (item 4). `heroHeadline` prints "Ask an AI for a trading bot forty times. You get about four." only
   when `Math.round` of the plain-prompt CI bounds equals `Math.round(neff)` (3.54 and 3.73 → 4) and all bots traded;
   otherwise the older hedged headline. One sentence per line (`.h1-line`), Schibsted 700.
4. **Dek** (item 5): one number. "Each request went to a fresh session of claude-opus-5-5, in December 2026, with no
   trader persona. In this simulator, the bots it wrote behave like 3.6 independent minds." The 24, the 0.5 cut, the
   CI, 6.4 closed loop and "pre-registered" moved to the first paragraph under the figure, with runs e1-fix and e2-fix.
5. **Bugs** (item 6). (a) The old readout column, button row and caption stack are gone; the readout is one block
   under the whole figure with no fixed height (`min-height` only), so it cannot clip. (b) "Show them unsorted" is
   now "Replay" in the plain-prompt side's title row: it resets the forty badges and plays the collapse again.
   (c) "bins" is gone from user-facing copy: hero, explorer, results (sensitivity table rows now "One-step stretches",
   "Fifty-step stretches", "Primary (ten-step stretches)"), Method and Part 2. A helper `stretches(bin_size)` in
   `copy.ts` writes "ten-step stretches" from `e1.bin_size`. Checked by scanning the rendered text of ten routes.
   (d) The stray grey pill could not be reproduced in Chromium or Firefox; the markup it lived in is replaced. WebKit
   still needs a look (the lead shoots WebKit separately).
6. **Share image** (item 7). `scripts/make-og.mjs` now draws the hero's own picture: headline in two lines at 58 px,
   the plain-prompt stacks with "24 bots" … labels at 22 px, the persona field (eight columns here so it fits under
   the headline), one floor, a 16 px source line with the runs and the site origin. Headline, `og:title`,
   `og:description` and `og:image:alt` come from one module, `scripts/share-copy.mjs` (same rounding rule as the
   site), injected at build by `vite.config.ts`. **Rasterize:** `npm run og`, then
   `PLAYWRIGHT_MODULE=… node scripts/raster-og.mjs [preview.png]` (opens og.svg in headless Chromium so the Google
   font loads, screenshots 1200×630 to `public/og.png`, optionally writes a 550 px preview). Checked at 550 px:
   `screenshots/sprint-r1/og-550.png`.

### Removed
- The three persona activity bands and their labels (the figure's second encoding).
- The per-field summary paragraph under the persona badges (its numbers moved to the paragraphs under the figure).
- The right-column readout / button / caption stack, and the slight rotation and jitter of badges in the loose grid.
- From the first screen: 24, correlation 0.5, 6.4 and "pre-registered" (all still on the page, under the figure).

### Checks
JS 89.3 KB gzipped in total (initial chunk about 55 KB), CSS 7.8 KB. Screenshots (viewport only) in
`screenshots/sprint-r1/`: hero at 1440/1024/768/390/360 light and dark (Chromium), 1440 and 390 light and dark
(Firefox), the start frame at 1440 and 390, a reduced-motion frame, and the paragraphs under the figure. No horizontal
overflow and no console errors at any width. Keyboard: skip link → Replay → plain-prompt badges (one tab stop, arrows
walk stack by stack) → persona badges → the readout's "Open …'s page" link; the outline is drawn on top of the stack
so a half-hidden badge still shows which one is selected.


## 1. Token plan (iteration 1, written before any code)

### Subject, audience, job
Forty AI-written "traders" that may be one mind. Readers: quants, fintech founders, AI
researchers, recruiters on a phone. Job: get the finding in ten seconds, check every number
in two minutes.

### Color
| Token | Light | Dark | Use |
|---|---|---|---|
| `--ground` | Fog `#E4E8EB` | Night `#1A2530` | page |
| `--ink` | Navy ink `#1B2733` | Fog `#E4E8EB` | text, price line |
| `--ink-2` | `#55626E` (revised, see below) | Slate `#8A96A1` | secondary text, captions |
| `--rule` | Slate `#8A96A1` | `#3A4855` | axes, gridlines, field edges |
| `--plate` | `#F6F7F8` | `#E4E8EB` | the badge plate (stays light in both modes: it is a physical object) |
| jackets | mustard `#C79A2B`, oxblood `#8C3B3B`, pine `#2F6B57`, cobalt `#3555A3`, plum `#6C4A7E` | same | persona jackets only |
| `--signal` | `#D2342A` | `#D2342A` | crash window, sell pulses, hidden-twin highlight. Nothing else. |

Contrast checks (WCAG relative luminance, computed by hand):
- Ink on Fog 13.9:1. Fog on Night 12.6:1.
- Slate `#8A96A1` on Fog is only 2.5:1, so it fails AA for text. **Revised:** light-mode
  secondary text uses `#55626E` (5.1:1). Slate stays for rules and axes. In dark mode Slate on
  Night is 5.2:1 and is used for secondary text.
- Signal on Fog 4.0:1, on Night 3.2:1: fine for graphics (3:1), not for body text, so Signal is
  never used for text.
- Badge letters are always ink on the light plate (about 15:1), so the mustard jacket (which
  would fail with white letters) is no problem.

### Type
- Schibsted Grotesk (600/700): headline, headings, UI, badges, figures, captions. Tabular
  numerals (`font-variant-numeric: tabular-nums`) everywhere a number appears.
- Newsreader (400, italic for persona voices): body copy, 1.6 line-height, measure 62-68ch.
- Raw bot code: the system monospace stack. That is code, not a label style; no other text is
  monospace.
- Scale (classic typographic scale, px): 13 / 15 / 17 / 19 / 24 / 32 / 44 / 64.
  Body 19 desktop, 17.5 phone. Headline `clamp(2.4rem, 5.6vw, 4.25rem)`, tracking -0.02em,
  line-height 1.04. Section heads 32/24. Captions 13-15 Schibsted.

### Layout
```
| 6vw |  text column (max 66ch), left-aligned                  |
        HEADLINE (from e1.json verdicts, two lines max)
        one Newsreader sentence on what was done
  ┌──────────────── badge field, full container width ────────────────┐
  │  PZK ANQ RPX MKZ BKJ CDQ GLZ RNJ     (8x5 on desktop, 5x8 on phone)│
  │  ...                                                               │
  │      → merge: badges slide to their E1 behavior clusters           │
  └────────────────────────────────────────────────────────────────────┘
  readout line: badge, archetype, voice of the hovered/tapped persona
  [Show the grid again]  caption with file + run id

  How they were made     persona card (left)   raw code (right, scrolls)
                         hidden twins: two cards, one Signal bracket, the correlation

  The crash              canvas: price vs fundamental + depth ladder + badge strip
                         [Play the crash] [speed 1x 4x 16x] [scrubber] [AI bots | classic]

  Results                H1 sentence → CI interval chart
                         H2 sentence → CI interval chart
                         H3 sentence → CI interval chart + per-seed strip
                         exploratory (labelled exploratory in the sentence)

  Method, limits, and how to reproduce   three short paragraphs + links, run ids
```
Text is left-aligned in one column that starts at the same x as the badge field. Figures may
run to the full container width. No cards, no grid of tiles; sections are separated by space,
not rules.

### Three principles
1. **The badge is the only ornament.** Everything else is ink on fog: no gradients, no
   shadows, no tinted panels, no hairline rule system.
2. **Every number names its file and run.** A figure caption always says which
   `site/data/*.json` and which `run_id` it came from. A missing file renders a sentence that
   says what is missing and which experiment produces it.
3. **Motion happens once on its own.** The merge plays once when the hero is in view.
   Everything else moves only when a hand moves it (scrubber, toggle, hover, button).

## 2. Plan checked against DESIGN.md rules

| Rule | First instinct | Decision |
|---|---|---|
| no cream/terracotta, acid-green, broadsheet, SaaS cards | Fog ground is cool grey, not cream. My first sketch put the crash replay in a dark rounded panel with a shadow. | **Revised:** the canvas sits directly on the page ground with a Slate frame line only; no shadow, radius 2px only on badges. |
| no eyebrow labels, no "A · B · C" | DESIGN.md's own section name is "Method · limits · reproduce". My first replay readout was "Step 1534 · mid 98.2 · f 100". | **Revised:** heading is "Method, limits, and how to reproduce". Readout is three labelled values in a definition list. Footer meta is written as a sentence. |
| no monospace small labels | First instinct: run IDs in monospace. | **Revised:** run IDs are Schibsted with tabular numerals inside caption sentences. Only bot code is monospace. |
| no single highlighted word | Tempting to color the N_eff number in the headline. | Headline is one color, one weight. |
| no stat-card hero | Pool N_eff values want to be three big tiles. | **Revised:** they are a dot-and-interval chart in Results; the hero shows the number by the merge. |
| one orchestrated motion | Badge hover scale, section fade-ins. | Hover gives a static outline, no transition. No scroll reveals. |
| numbered markers only for sequences | Sections are a story but not a procedure. | No section numbers. The reproduce steps are a real sequence and get an ordered list. |
| Signal only for crash and clones | Bids/asks in red/green is the default. | Depth ladder: bids ink, asks outlined Slate. Signal only marks the shock window, sell pulses and twin bracket. |
| buttons say what happens, no arrows | | "Play the crash", "Pause", "Show the twins", "Show the grid again", "Sort by behavior". |
| no placeholder numbers in the build | Need data to lay out. | Dev-only fixtures in `site/fixtures/`, loaded only with `?fixtures=1` in dev; values are 0/1 and labels say FIXTURE; a fixed banner says so. Production build is grepped for "FIXTURE". |

## 3. Data wiring
- All result text is composed at runtime in `src/copy.ts` from `site/data/*.json`
  (see `site/data/SCHEMA.md`, written by the lead).
- Each loader returns `null` on a missing file; each section has an explicit "not available
  yet" rendering that names the missing file and the experiment that writes it.
- Links to `PREREGISTRATION.md`, `docs/paper.md`, `docs/limitations.md` are built from
  `meta.json` `repo_url` (`<repo_url>/blob/main/<path>`). If `repo_url` is missing they fall
  back to relative paths (`../PREREGISTRATION.md`). **The lead sets `repo_url` in meta.json.**

## 4. Iteration log

### Iteration 1 (16 Dec 2026), built against fixtures; no real data exists yet

Build: Vite 8 + TypeScript + d3-selection/transition/ease/scale/interpolate. `npm run build` runs
`tsc`, `vite build`, then `scripts/check-dist.mjs`, which fails the build if any fixture text or
fixture path reaches `dist/` or if JS exceeds 200 KB gzipped. Result: **JS 34.5 KB gzipped,
CSS 3.3 KB gzipped**, no fixture strings in `dist/`. `dist/data/` receives copies of
`site/data/*.json` at build time (currently none exist).

Fixtures: `npm run fixtures` writes `site/fixtures/*.json` (0/1 values, FIXTURE labels). They load
only when `import.meta.env.DEV` and `?fixtures=1`; the production build ignores the flag (checked
by serving `dist/` with `?fixtures=1`: no banner, eight honest "not available yet" blocks, no
console errors).

Screenshots (fixtures on, so every number on them is 0 or 1 and means nothing):
`screenshots/iter1/1440-light.png`, `1440-dark.png`, `390-light.png`, `390-dark.png`, plus
detail shots and `1440-light-nodata.png` (the honest empty state, no fixtures).

Changes made during the pass, and why:
1. **Tabular numerals narrowed.** Schibsted Grotesk's `tnum` gives the period and comma a full
   figure width ("personas , about", "1 .00"). Tabular figures now apply only to the crash
   readout (numbers change in place during playback) and the trait table. Newsreader's default
   figures are already tabular. This is a deliberate deviation from "tabular numerals for all
   numbers" in DESIGN.md; the rule's purpose (numbers that don't jitter or misalign) is kept
   where it matters.
2. **Force layout replaced by cluster blocks.** Raw MDS + collision made overlapping heaps at
   the field edges. Each cluster is now a tight, unrotated block of badges placed at its
   members' embedding centroid (aspect ratio preserved), blocks nudged apart, with a shelf
   packing fallback on phones. Badges go from a loose, slightly rotated grid to straight,
   aligned blocks: the "forty become a few" story reads at a glance. Dropped d3-force.
3. **Clip slot moved into the jacket band** so it no longer touches the letters on small badges.
4. **Phone ladder split into two columns** (bids, asks); 17 stacked rows were 8 px tall.
   Legend wraps instead of clipping.
5. **Axis notes moved out of SVG into HTML** so they wrap at 390 px; dashed zero line no longer
   runs through the row label in stacked mode.
6. **Copy:** no-data headline no longer says "Dozens of" (an invented count); missing-state
   sentences read "Not available yet: the hidden twins." (no "is/are" agreement bugs); the
   exploratory sentence has a separate variant when the correlation is negligible, so it never
   says "behaved more alike, with a negligible correlation".

Self-critique, iteration 1:
- *The one memorable thing:* the badge field and its merge into aligned blocks. It works; the
  badge (jacket + light plate + punched slot) is legible at 52 px and 92 px and in both modes.
- *What can be removed:* the badge strip under the crash chart duplicates the hero visually and
  is busy on phones (four rows). Candidate: show only badges that sold in the last N steps, or
  shrink to jacket swatches. Also the "Previous/Next" buttons duplicate the select.
- *Open issues for iteration 2:*
  - On 1440x900 the badge field starts at y = 588, so only two rows are above the fold. Reduce
    hero top padding and headline size, or let the field start beside the dek.
  - Real cluster sizes are unknown; a single 35-badge cluster will look like a grid again.
    Revisit once `personas.json` has real `cluster/x/y`.
  - The headline's "about N" rounding needs a check against real numbers (e.g. 6.5).
  - The fixture replay is a step function, so the crash wedge and ladder were not exercised with
    realistic shapes. Re-screenshot with real `replay_*.json`.
  - `site/CRITIQUE.md` does not exist yet; address it when the design-critic writes it.

### Questions for the lead (data contract)
- `replay_*.json` ladder prices: price units or integer ticks? The site converts with `tick` if
  ladder prices are more than 10x the mid; an explicit field would be safer.
- Replays carry only `bot_ids`. For pool C the strip shows "C01".. on a neutral jacket. If the
  family code (e.g. "MOM") is wanted there, add `bot_badges` to the replay files.
- `repo_url` in `meta.json` drives all repo links (`<repo_url>/blob/main/<path>`); until it is
  set, links are relative (`../PREREGISTRATION.md`), which work only when browsing the repo.
- The method section says "rebuild every number ... with scripts/aggregate.py"; please confirm
  the exact command once it exists so the page can show it.

## Iteration 2a: locked verdict schema (skeptic R8)
- Every verdict sentence (results and hero dek) is now chosen by the `outcome` label from
  `onemind/verdicts.py`, and the label is printed word for word in bold with its 95% CI. The page no
  longer works a verdict out from a CI. A missing or unknown label shows as "not available yet".
  Every outcome gets the same markup (`strong.outcome`, same weight, no color), so "no difference
  detected", "inconclusive" and "supported" look equally prominent. Signal red is not used.
- H2: one plain sentence explains the margin rule, and the margin is drawn as a solid line on the
  chart. When the outcome is "supported" and the CI sits above 0, the line adds "a small positive
  difference, below the margin".
- H3 and H3b sit side by side under one heading chosen by `H3_summary`, and the summary label is
  printed word for word. One difference chart has two rows (largest gap, excess over the no-shock run).
- Next to each verdict: the Bonferroni 98.75% CI. "Survives / does not survive" is printed only for
  "supported".
- New compact table of the four pre-registered sensitivity analyses next to H1/H2, never called
  exploratory. The table does not use tabular figures (Schibsted's tnum spaces out the decimal point).
- Captions show timeouts, exceptions and init failures per pool (E1 `activity`, E2 `pools`).
- Fixture variants: `?fixtures`, `?fixtures=nulls`, `?fixtures=reverse`, `?fixtures=both`
  (see `data/SCHEMA.md`). Screenshots: `screenshots/iter2-verdicts/`.

## Iteration 2b: real data (e1-main, e2-main, e2-diag; 16 Dec 2026)

### What the data said, and what that did to the design
The pre-registered story was "persona bots secretly share one mind". The data reversed it: persona bots
were the *most* independent pool (27.0 minds among the 36 that traded; H1 opposite), classic designs 14.6 of
40, and the plain-prompt pool collapsed to 3.6 of 40 (H2 contradicted). Persona-bot markets also fell much
further after the same shock (H3 and H3b supported). The one mind is real, but it is what the model writes
when it is given *no* persona. The hero was rebuilt around that, with the same prominence a confirmation
would have had.

### Hero (token plan revision)
- **Two badge fields side by side** (one above the other on phones): the forty persona bots, and forty grey
  badges for the plain-prompt bots (grey = no trader behind it, a new `--plain` jacket token: `#6B7782`
  light, 3.7:1 on Fog; `#8A96A1` dark, 5.1:1 on Night). With one field, the real clusters (33 groups among
  36 trading persona bots) made the merge look like nothing happened.
- **The merge is now a pile-up.** Badges whose trading correlates above the clustering threshold slide onto
  one diagonal stack, so a 24-bot cluster reads as a thick deck of identical badges. Persona badges barely
  move: lone bots straighten into rows, the twins (2) and one trio pile at the bottom, the four bots that
  never traded are dimmed and piled as "never traded". Same single orchestrated motion, played once;
  reduced motion gets the crossfade.
- **Headline from verdicts**: when H2 is "contradicted" with P more diverse, the h1 leads with the
  plain-prompt collapse ("Without a persona, forty AI-written trading bots behaved like about four minds.")
  and the dek states the H1 reversal ("We had pre-registered the opposite.") and the H3 summary. Other
  outcome combinations fall back to the iteration-1 templates. No number is in the source; all from e1/e2.
- **Above the fold**: headline 3 lines at 1440 (own 26ch measure; the 66ch text column was squeezing it to
  4), top padding cut, headline `clamp(1.875rem, 3.5vw, 3.25rem)`. Headline, dek, both fields and their
  summaries fit in 1440x900; headline, dek and both fields fit in 390x844.
- Each field has one plain sentence under it ("36 of 40 traded on the test tapes and behave like 27.0
  independent minds (95% CI ...)"), small sans, not a stat card. Caption names e1.json and personas.json
  runs and says the piles illustrate clusters while the count of minds comes from the eigenvalues.
- Tapping a grey badge offers "Read N07's code"; the code viewer now lists plain-prompt bots under
  "No persona" so readers can see what the one mind wrote.

### The crash
- Default view unchanged (persona market, seed 5000, playhead at the largest gap). New **"Zoom to the drop"**
  narrows the chart to 40 steps around the largest gap, marks each step, slows playback to 4 steps/s and
  labels the chart itself: "ANQ, GLZ and RNJ sell 211" at step 1700 and "largest gap, −11.8%" at 1705.
  The zoom window is kept in simulated steps when switching markets, so the same steps can be compared.
- A paragraph under the readout is written from the replay itself: largest gap, best bid and ask at that
  step (why the midpoint falls when the bid side empties), the largest one-step burst of bot selling in the
  ten steps before it, how fast the gap halved, and where this seed ranks among all 50 (22 had a larger
  gap; from e2.json `per_seed_max_dev_by_seed`).
- Fourth market: "Background only" (replay_none.json).
- **Phone badge strip**: one row of only the bots that sold in the last few steps ("... 5 more not shown"),
  instead of four rows of every bot. Desktop keeps the full strip (DESIGN.md: badges pulse when they sell).
- Market toggle is a 2x2 grid on phones (it wrapped "Plain-prompt bots" onto three lines).

### Results
- New pre-registered sensitivity block (never called exploratory): closed-loop minds per bot inside the
  crash markets, heading written from the ordering ("the ordering held: persona bots 0.61, classic designs
  0.28, plain-prompt bots 0.16"), interval chart, e2.json run id.
- New block headed "Exploratory, post-hoc: ..." from e2.json `diagnostics` (run e2-diag): P−C by price
  measure (midpoint 14.2, VWAP 6.0, last trade 41.3 points) as an interval chart; selling concentration
  (top-5 share 54% vs 34% classic, 45% plain); and the counter-evidence printed next to the reading
  (one-sided-book steps were *more* frequent in classic markets, 104.8 vs 12.4), ending "None of this is a
  tested mechanism; it describes this simulator only."
- E3 block fixed for the per-pool `code_vs_behavior` schema (it said "not available" before); heading is
  now a short sentence, statistics moved to the lede; scatter axis shows two decimals.
- Twins caption uses `token_jaccard` ("their code shares 13% of its tokens").

### Self-critique against DESIGN.md, and fixes made in this pass
| Check | Finding | Fix |
|---|---|---|
| One memorable thing | The 24-badge grey pile next to forty scattered colored badges. It carries the finding alone. | Kept everything else quiet. |
| Stat-card hero | Field summaries could drift into big-number cards. | Kept as 14px sentences under each field. |
| Eyebrow labels | Field titles above badges | Sentence case, normal tracking, they name the figure; acceptable. |
| Signal red | Used for shock window, deviation wedge, sell pulses, twin bracket only. | No change. |
| 360 px | Pre-registration hash widened the page to 419 px. | `overflow-wrap: anywhere` on code in prose; page is 390 wide. |
| Pile labels on phone | "2 alike / 3 alike / never traded" collided. | Piles take two cells on narrow fields. |
| Chart labels | Long measure names ran into the plot; stacked labels crossed the dashed zero line. | Shorter labels; ground-colored halo on row labels. |
| Copy | "Of the forty persona bots, forty passed validation" | "All forty persona bots passed validation." |
| Concentration sentence | Repeated "of all bot taker selling in ... markets" three times. | One sentence with "against ... and ...". |

Build: JS 41.4 KB gzipped, CSS 3.7 KB gzipped; check-dist passes (no fixture text in dist).
Screenshots: `screenshots/iter2/` (1440/390 x light/dark, viewport hero shots and full pages, plus zoomed
crash at step 1700 for 1440 and 390; `before-1440-light.png` is the iteration-1 build on real data).

### Open
- `meta.json` `repo_url` is empty, so repo links are relative (`../PREREGISTRATION.md`).
- Page is long (about 11,400 px at 1440). Candidates to cut or fold: the trait table, the H3 rule text in
  captions, the sensitivity table's "bots in the matrix" lines.
- The top-5 seller share wording assumes `taker_sell_total_mean` counts bot taker selling only; the lead
  should confirm.
- Hero motion waits for web fonts (capped at 1.5 s) plus 0.9 s.

## Iteration 3 (16 Dec 2026): critique round 1, skeptic M1-M3, exploratory data (e1-subsets, e2-loo, e2-replay)

Inputs: `site/CRITIQUE.md` (round 1, top-10 list and removals), `reviews/phase-4.md`, `results/aggregate/tables.md`,
regenerated `site/data/*.json`. Build: `npm run build` passes check-dist; **JS 42.9 KB gzipped, CSS 4.0 KB gzipped**.
Page height: **7,978 px at 1440** (was 11,481) and **11,009 px at 390** (was 15,796); no horizontal overflow at 360.
Screenshots: `screenshots/iter3/` (1440 and 390, light and dark, hero viewport and full page; shock section at
1440 light/dark, zoomed shock, 390 shock and leave-one-out, sensitivity table open with keyboard focus, 360 with
reduced motion).

### The story the page now tells (all numbers from site/data)
1. Hero: "Without a persona, forty AI-written trading bots behaved like four to six minds in this simulator." Four
   and six are `round(e1.pools.N.neff)` and `round(e2.closed_loop_neff.pools.N.neff)` (H-a). The dek is one finding:
   the same request with no persona produced mostly the same passive market maker; 24 of 40 trade as one (largest N
   cluster from `e1.points`); 3.6 of 40 on the test tapes (pre-registered), 6.4 when they trade together. The crash
   clause is gone from the hero.
2. Persona field summary: 27.0 minds among the 36 that traded, "but the median persona bot traded in only 5% of
   10-step bins: much of that spread is bots that rarely trade" (H-b). Results add the size-matched subset chart:
   at ≥ 50% activity, 69% of classic subsets score at least as high (M2). Classic pool named everywhere as "eight
   classic strategy designs at five settings each, written by hand" (H-c), computed from the family count.
3. Sell shock: section renamed "The sell shock", button "Play the shock" (H-d). Default replay is seed 5012, the
   typical persona market (`selection`: median P max deviation; run e2-replay), playhead at its peak (step 1548,
   inside the shock). The chart labels the peak "SPQ's bid sets the price, −11.5%"; the ladder names the owner of
   every level; the readout shows "Best bid 78.05, SPQ"; the strip rings the best-bid holder. The paragraph under it
   is written from the replay: the only bids left were SPQ's, 1 share at 78.05; best ask 98.12; midpoint 88.08 vs
   99.54; back within 1.5% one step later; 24 of 50 seeds had a larger gap (H-e). The "ANQ, GLZ and RNJ sell 211"
   zoom label, the burst-of-selling sentence and the "few bots selling at once" reading are deleted (H-f).
4. Leave-one-out figure under the replay (exploratory, post-hoc, e2-loo): one dot per removed persona bot, SPQ drawn
   as its own pit badge at +0.34 points, the other 39 between +2.8 and +17.3, a line at +14.2 for all 40.
5. Results H3 heading: "After the same sell shock, persona-bot markets showed a larger price gap on both pre-registered
   measures, but almost all of the difference comes from one bot, SPQ." The qualifier is generated only when removing
   the top leave-one-out bot erases ≥ 80% of P − C (here 97.6%). Same block, same size: the verbatim labels, then an
   exploratory paragraph: without SPQ +0.34; median persona market > 5% off value for 1 step; time-averaged gap
   P − C −0.11 points (CI −0.21 to 0.01), "no further from value than classic ones"; classic markets had no bids on
   75 steps per seed and filled 1,572 of 2,000 shock shares, which the midpoint measure scores as calm (H-g). The
   VWAP / last-trade chart is gone (H-h). The difference chart has the two pre-registered rows plus an
   "Exploratory, post-hoc" group (largest 5-step median gap, average gap over the window).
6. Twins: "What they share: both buy their position limit at the start of every tape and then hold; their code
   shares 13% of its tokens" (H-i), printed only when both twins are in `subsets.buy_and_hold_like.P`.
7. "Conditional on these 40 bots per pool" in the Results lede and in each verdict caption (H-j).

### Top-10 fixes from CRITIQUE.md
| # | Fix | Done |
|---|---|---|
| 1 | Hero dek and H3 sentence for M1 | Yes, with e2-loo numbers rendered from data |
| 2 | Headline magnitude, open and closed loop | Yes ("four to six") |
| 3 | Rename "The crash" | Section, button, H3 heading; no "crashed harder" / "fell further" anywhere |
| 4 | Replay default and labels | Seed 5012 from e2-replay; best-bid owner labelled; sell label removed |
| 5 | C's hidden distress next to H3 | Yes; "our reading" and "one check cuts the other way" deleted; last-trade row removed |
| 6 | Cut Results length | Closed-loop block merged into the H1 chart (hollow dots) and the H2 chart (second row); H3/H3b two-up replaced by one lede + one chart; rule text moved to Method (`<details>`); second Results-intro paragraph and commit hash removed; sensitivity table behind `<details>`; spacing 184 → 104 px between sections, 88 → 68 between results; sensitivity and exploratory headings at 19 px |
| 7 | No decorative Signal in the replay | Gap fill is Slate at 22%; Signal is a 4 px bar on the shock window plus an 8% wash; sellers get a Signal outline that fades over about 300 ms of playback (one step when paused), never a lingering fill; legend split into "Sell shock" and "Gap from value" |
| 8 | No monospace captions; readout not tabular | `source()` prints file names as plain caption text; commit hash and file paths in Schibsted; only bot code is monospace. Readout values in Newsreader (its figures are already tabular), no `tnum` |
| 9 | Honest twins and H2 framing | H2: "Pre-registered verdict for H2: contradicted. We had predicted that personas would add no more than 0.05 minds per bot ...; they added +0.66 on the test tapes ... and +0.45 inside the shock markets" |
| 10 | Phone crash layout, hero tail, og tags, repo links | Below 760 px the replay is chart → controls → readout → order book → strip (two canvases, CSS `order`); hero caption two lines, clustering method in Method; "Show them unsorted" sits left, under the plain-prompt field; og/twitter tags plus `og.png`; repo links degrade to plain file paths while `repo_url` is empty |

Removals list: trait table behind `<details>` with a one-sentence summary (horizon ρ −0.54, risk −0.05); the
code-vs-behavior scatter dropped, its sentence kept (ρ 0.09); Previous/Next buttons removed; hidden twins folded into
"How they were made" (no own heading).

### Design changes beyond the list, and why
- **The persona field's motion now means something.** Critique: the persona side "goes from a slightly jittered grid
  to a tidy grid". Sorted, persona badges now line up in three bands by how often they traded on the test tapes
  (`activity.P.frac_active_bins`): half the bins or more (6), 5–50% (14), under 5% or never (20), most active first,
  clusters still piled (the trio VGQ/RVZ/PNZ in the top band, the twins in the bottom band, "never traded" last). The
  motion now shows finding 2 (the spread lives in bots that rarely trade) next to the grey pile (finding 1). Still one
  orchestrated motion, played once; reduced motion still gets the crossfade.
- **Hero uses its dead space.** The readout and the sort button moved into the right column under the grey field
  (CSS grid areas). On phones the plain-prompt field comes first, so the headline and the grey pile are above the fold
  at 390x844 (focus order stays persona-first; noted below).
- **Never-traded badges** lose the jacket color instead of being drawn at 45% opacity: full plate, `#4A5967` letters
  (about 6:1 on the plate in both modes), `--silent` frame. Fixes the dark-mode contrast note.
- **Exploratory tag.** DESIGN.md bans all-caps outside badges, so the tag is not small caps: it is an inline,
  sentence-case run-in, "Exploratory, post-hoc" (E3: "Exploratory"), Schibsted 500 in `--ink-2`, used identically in
  every heading, lede and chart group that is not pre-registered. It sits inside the heading line, so it is not an
  eyebrow.
- **Share image.** `scripts/make-og.mjs` draws `public/og.svg` from personas/e1/e2/meta (the same headline logic, the
  same 40 badges and the 24/10/4/1/1 piles), labelled "Share image drawn from the site's data (e1-main, e2-main).
  Simulation only". `public/og.png` is a 1200x630 browser screenshot of that SVG.
- Body text 19 → 18 px and Method one step smaller (17 px): Method is reference material.
- Strip badges 36 px wide so all 28 trading persona bots fit one row at 1440.

### Self-critique, iteration 3
- *The one memorable thing:* still the grey pile next to the colored badges, now with the persona badges sorting into
  activity bands. Nothing else competes: Signal appears only on the shock bar, sell outlines and the twin bracket.
- *What could still go:* the H3 seed strip and the leave-one-out chart overlap in purpose a little (both show that a
  few seeds or one bot carry the mean). Kept both: the strip is the pre-registered data, the LOO is the explanation.
- *Height:* 7,978 px at 1440, about 1,000 px over the critic's ~7,000 target. The three new items requested this
  round (subset chart about 490 px, leave-one-out figure about 350 px, H3 exploratory paragraph about 200 px) account
  for it. Next candidates if it must go lower: fold the subset chart into the H1 chart as a second panel, or drop the
  H3 seed strip.

### Open issues
- **`meta.json` `model` is now a list** (`["claude-haiku-5-5", "claude-opus-5-5"]`), because replication pools P2/PH
  were added. The site cannot tell which model wrote the primary pools, so it says "one Claude model" in the hero and
  "bots written in December 2026 by claude-haiku-5-5 or claude-opus-5-5 (meta.json does not yet say which)" in
  Method. The lead should write the P/N model into `model` or add `models_by_pool` (SCHEMA.md), then rerun
  `npm run og` and re-screenshot `og.png` (the share image omits the model name until then). `calls_used` is now 84.
- `og:image` is relative (`og.png`). LinkedIn needs an absolute URL; set it once the deploy URL exists.
- `repo_url` is still empty: paths render as text and the footer has no repository link.
- On phones the plain-prompt field is shown first but the persona badges come first in tab order.
- I ran two read-only git commands (`git status`, `git diff --stat`) while checking why `meta.json` changed;
  no writes.

## Iteration 4 (16 Dec 2026): critique round 2, Phase 8 explorer, Phase 9 mixer prep, sandbox-fix note

Context: the post-lock sandbox fix (DEVIATIONS.md) means every number will change when the lead regenerates
`site/data/*.json` from e1-fix / e2-fix and the `-fix` exploratory runs. So this pass made the copy fully data-driven:
no result number, bot name or badge is typed in `site/src`; sentences whose truth depends on a value are printed only
under a data condition (listed under TODO-LEAD below). `explorer.json` is already from e1-fix / e2-fix; the other
files are still from e1-main / e2-main, so the explorer and the story page disagree on details (for example the
never-traded persona bots: 3 in explorer.json, 4 in e1.json) until the regeneration.

Build: `npm run build` passes check-dist. **Initial JS 48.7 KB gzipped**, plus two lazy chunks (explorer 6.9 KB,
mixer 2.7 KB); all JS together 56.4 KB; CSS 5.5 KB. Data no longer loads eagerly: meta/personas/e1/e2/e3 at start;
replay_P and replay_C when the sell-shock section comes within 1,200 px (also after a jump past it); replay_N and
replay_none on their first toggle; bots.json near "How they were made" or on the explorer; explorer.json on the
explorer; mixer.json near the sell shock. Page height: **7,611 px at 1440** (was 7,952) and **11,180 px at 390**
(was 10,957), without the mixer and the fix note, whose data do not exist yet; with the fixture versions of both it is
about 8,400 at 1440. No horizontal overflow at 360 on the page, the index or the compare view. 0 console errors or
warnings. Automated text-contrast scan: 0 failures among about 200 to 250 text nodes per view (story, bot page,
compare) in dark; light uses the same tokens as iteration 3, which passed.

Screenshots (`screenshots/iter4/`): `1440-light-full`, `1440-dark-full`, `390-light-full`, `390-dark-full`, hero shots
(`1440-dark-hero`, `390-light-hero`, `390-dark-hero`), `390-dark-h3`, explorer (`1440-light-bot-P40`,
`1440-dark-bot-P40`, `390-dark-bot-silent` (GVQ, never traded), `390-light-index`, `1440-dark-compare`,
`390-dark-compare`). Files starting `FIXTURE-` were taken on the dev server with `?mock=mixer,fix_comparison`: their
mixer and fix-note numbers are synthetic layout filler, not results.

### Critique round 2: what was done
| Item | Done |
|---|---|
| MUST-1 twins copy | No claim about what the cards share. The sentence names the closest pair with eras, quotes both cards' `beliefs` from personas.json, gives token overlap and (only if both are in `buy_and_hold_like`) "both buy their position limit ... and then hold", then the correlation. "Hidden" is gone; the bracket is `--ink-2`. The code comparison moved to the explorer's compare view ("Compare their code and trading"). |
| MUST-2 second deep bidder | `copy.looBots()`: every bot whose removal moves P − C by more than half of the full effect. On today's data that is SPQ, RTQ and HDZ (HDZ's removal leaves +6.11 of +14.16). Each is a linked pit badge on the leave-one-out strip; the heading and the H3 sentence name them ("removing a single bot, SPQ, RTQ or HDZ, erases most of the difference"); the LOO paragraph gives each value with its CI, then the range for all other bots, then "the effects are not additive". The mechanism word "deep bids" is not in a heading because no field says it; the replay paragraph now states the bid's distance below value from the replay itself ("1 share at 78.05, 21.6% below fundamental value"), and the hand-written "spaces out by its own volatility estimate" is deleted. |
| MUST-3 median-only "1 step" | Median and mean are both printed, plus "because a few seeds stayed far off for longer" only when mean > 2 × median, plus the top bot's 5-step-median result with CI-based wording ("slightly calmer than / no different from / rougher than classic"). |
| MUST-4 per-seed strip | A note under the strip, from the data: in the median seed the price was over 5% off value for N step(s); the mean largest gap without each labelled bot (`leave_one_out_P.<bot>.mean_max`) against the mean with all. |
| MUST-5 links and og | `SITE_ORIGIN` in `src/config.ts` makes og:image/og:url absolute at build time (Vite plugin; warns while empty). Every caption's data file links to `data/<file>.json` shipped with the page, so numbers can be checked on any origin. Repository paths still wait for `meta.repo_url`. |
| MUST-6 grey means two things | Silent persona badges keep their jacket colour on a dashed frame with a hollow plate and `--ink-2` letters. Legend: "Grey badges have no persona; dashed badges never traded." |
| SHOULD-1 classic line | In the persona view, the classic market of the same seed (only if `replay_C.seed === replay_P.seed`) is a thin blue line (`--line-b`) behind the price, in the legend as "Classic designs, same seed" and in the caption. The not-yet-played price is now faint ink, so the two cannot be confused. |
| SHOULD-2 zero line on phones | In stacked charts the dashed zero line is drawn per row, starting below the row label. |
| SHOULD-3 Signal on routine selling | Sell outlines are Signal only inside the shock window, ink otherwise; the phone legend says "Red outline" only then. |
| SHOULD-4 default bot | The code viewer opens on `largest_drop_when_removed.P[0]` (today SPQ). |
| SHOULD-5 "right column" | "The percentage after each row is ...". |
| SHOULD-6 two caption edges | The chart's axis note is now the first sentence of the one caption at the text column. |
| SHOULD-7 detached values | Values sit 16 px right of the plot. |
| SHOULD-8 CI narrower than the dot | No caps drawn; the Results lede says "Where no bar is visible, the interval is narrower than the dot." |
| SHOULD-9 denominator | H1 caption: "Minds per bot divide by the bots that traded: the N persona bots that never traded are left out; dividing by 40 gives X" (all computed). |
| SHOULD-10 badge letters at 360 | Persona field uses 6 columns below 480 px (letters about 16 px tall at 360). The plain-prompt field keeps 8 (6 left a screen of empty space above its piles). |
| SHOULD-11 eager data | Lazy loading as above. |
| NICE | Readout is Price, Gap from value, Best bid (Step and Fundamental value gone). Ladder names only bot-owned levels and the maker. "(exploratory, post-hoc)" moved to the end of headings in `--ink-2` (a leading tag read as an eyebrow); ledes keep the run-in. Formula at body size (subscript no longer opens the line), "1 − corr" with a real minus, "82 model calls (cap 120)". Footer says "One Mind". Segmented pills replaced by plain radio text with an underline on the selected item (generic item 1). |

### Removed this round (Phase 10)
1. The H2 difference chart (its rows were distances already visible in the H1 chart); the H2 sentence and numbers stay.
2. The E3 block from Results (heading, sentence, trait table, caption): one sentence now sits under the "How they were
   made" intro, built from e3.json (horizon, risk, code vs behaviour, with strength words from the values).
3. The plain-prompt field's summary sentence in the hero (it repeated the dek).
4. The replay readout's Step and Fundamental value pairs; the ladder's "background" labels.
5. The twins' inline two-pane code comparison and their badge pair on phones (the compare view replaces both).
6. The activity-subset chart now sits behind "Show every activity threshold"; its sentence carries the finding with
   the top-threshold numbers.
7. Shorter Results intro; archetypes dropped from the leave-one-out paragraph (badges link to them); smaller section
   and footer spacing.

### New: bot explorer (Phase 8), `src/explorer.ts`, lazy chunk
- Routes `#bots`, `#bot/P/P07`, `#compare/P/P25/P/P33` (`#compare` alone opens the persona pair with the highest
  within-pool correlation in explorer.json). The story page is hidden, not unloaded; "Back to the page" restores the
  scroll position; section anchors still work.
- Bot page: badge, persona card (or a plain/classic note; classic designs are named from their docstring and setting
  number), behaviour sentence (activity, mean |position|, turnover), fingerprint small multiples (position on the four
  tapes with the tape's mid as a faint line on its own scale), nearest twin overall and in-pool with correlation, token
  4-gram Jaccard and a compare link, the sell-shock position panel (Signal band only for the shock) with the 50-seed
  mean net change and share of seeds that bought, the raw code with line numbers (CSS counters, not copied), the full
  prompt behind details, previous/next in the pool, and a sources caption ("Descriptive, not a test").
  Never-traded bots say they never changed position at the bin edges and have no twin.
- Compare: two grouped selects, both badges, the correlation sentence (source rules in SCHEMA.md), overlaid
  fingerprints and shock panels (A ink, B `--line-b`), side-by-side code with an LCS line diff (lines in only one bot
  shaded `--diff` with an ink-2 edge; no dependency).
- Index: all bots as linked badges grouped by pool, a "compare any two" form.
- Entry points: hero badges (mouse click, second tap on touch, Enter), "Open X's page" in the readout, the persona
  card badge and "How X traded" link, the twins' badges and button, leave-one-out badges, the replay strip (click a
  badge on the canvas), the mixer's carrier-bot link, the fix note's silenced bots, and links in captions.
- New tokens: `--line-b` (cobalt `#3555A3` light, `#8FA6E0` dark), `--diff`.

### New: market mixer (Phase 9 prep), `src/mixer.ts`, lazy chunk
Renders nothing until `site/data/mixer.json` exists. Then: heading "What if part of a classic market were
AI-written? (exploratory, post-hoc)", a lede with the market size (n_ai / share) and seeds, a slider over the shares in
the file (keyboard native, `aria-valuetext`), a Persona/Plain-prompt toggle, one sentence for the chosen cell (largest
gap with CI, 5-step median gap, recovery with CI, censored runs, runs that included a named bot and the gap without
them), and two small dot-and-interval charts against share (chosen pool filled, the other hollow, chosen mix ringed).
User-driven only; no animation.

### New: sandbox-fix note
One paragraph in Method, small sans in `--ink-2`, from `meta.fix_comparison`: what the bug did, the runs before → after,
minds per bot per pool, P − C with CIs, verdicts (collapsed to "verdicts unchanged (...)" when none changed), link to
DEVIATIONS.md. It is absent until the field exists.

### TODO-LEAD (re-check after the regeneration)
1. Hero dek, "and most wrote the same passive market maker": printed only while the largest N pile is more than half
   the pool and `activity.N.passive_share` > 0.5. It is a reading of code and behaviour; confirm it still holds.
2. H1 heading "... but much of the gap comes from bots that rarely trade" and the persona field's "much of that spread
   is bots that rarely trade": printed only when, at the top activity threshold of `subsets`, at least 2.5% of
   size-matched classic subsets score as high (`copy.rareTradersCarry`).
3. H3 heading qualifier and the leave-one-out heading: chosen from `looBots` (> 50% of P − C erased per removed bot;
   "almost all" if a single bot erases ≥ 80%). Check that the wording reads right with the new numbers.
4. H3 exploratory paragraph: "because a few seeds stayed far off for longer" (mean > 2 × median steps above 5%); the
   classic-distress sentence (printed only if classic markets average ≥ 1 no-bid step per seed).
5. Twins sentence: the "both buy their position limit ... then hold" clause depends on `subsets.buy_and_hold_like.P`.
   If the closest pair stays LRQ/WMX, the critic's suggested line ("share one thesis on their cards") could be added
   by hand only as an editorial judgement; the site currently quotes both cards instead.
6. Replay paragraph: "One step later the midpoint was back within X%" and "N of 50 seeds had a larger gap" are computed;
   the selection sentence ("picked as the persona market with the median largest gap") depends on `selection` text
   containing "median".
7. `fix_comparison.silenced` (ids) is optional; without it the note says "some persona bots". Please add it.
8. Mixer: confirm how censored runs enter `recovery.mean`.
9. Set `meta.repo_url` and `SITE_ORIGIN` (src/config.ts), then rebuild; rerun `npm run og` and rasterize `og.png`
   (the share image still shows e1-main data).

### Open issues
- Page height is 7,611 px at 1440 against the ~7,000 target, and the mixer (about 560 px) and fix note (about 130 px)
  will add to it. Next cuts if needed: fold the per-seed strip and the H3 difference chart into one figure, move the
  replay paragraph under the canvas into the caption, or put the sensitivity table and rules in one details block.
- On dark ground, a dashed plum or oxblood frame of a never-traded badge is below 3:1; its letters (`--ink-2`, 5.2:1)
  carry identification. Acceptable but worth a look.
- The replay strip's canvas badges open bot pages by mouse/touch only; keyboard users reach the same bots from the
  readout, the index and the leave-one-out badges.
- The Playwright MCP writes its own snapshot logs to `.playwright-mcp/` at the repository root (outside site/);
  I did not create or edit anything there myself.

## Iteration 5 (16 Dec 2026): fixed runs (e1-fix, e2-fix), mixer-twin, peak owners, replication module, Phase 10

Inputs: regenerated `site/data/*.json` (e1-fix / e2-fix primary; e2-loo-fix, e2-diag-fix, e2-replay-fix, e2-peaks-fix,
mixer-twin, stretch exploratory), the lead's brief for this round, CRITIQUE.md round 2 (already addressed in iteration 4).
Build: `npm run build` passes check-dist. **Initial JS 49.3 KB gzipped**; lazy chunks mixer 3.5 KB and explorer 6.9 KB;
all JS 57.7 KB; CSS 5.9 KB. 0 console errors or warnings on the story page (all four replay markets toggled, explorer
routes visited). No horizontal overflow at 390 or 360 (story, `#bot/P/P40`, `#compare`).
**Page height: 7,567 px at 1440** (iteration 4: 7,611 without the mixer; 8,482 at the start of this round with the
mixer; 9,201 after adding the replication module, before the cuts). **12,697 px at 390** (iteration 4: 11,180 without
the mixer); the margin-note layout below only applies from 1180 px, so phones paid for the two new modules.
Screenshots: `screenshots/iter5/` (`1440-light-full`, `1440-dark-full`, `390-light-full`, `390-dark-full`, hero
viewports `1440-light-hero`, `1440-dark-hero`, `390-light-hero`, `390-dark-hero`, details `1440-light-mixer`,
`1440-light-replicate`, `1440-light-h3-focus-badge`, `1440-light-strip-focus`, and `before-1440-light-full` (start of
the round)); `screenshots/readme-hero.png` (1440 light hero, for the README).

### Data changes handled
1. **Mixer (run mixer-twin), rebuilt as a static figure.** The means were in the thousands in some persona cells, so the
   left chart plots `max.median` over all runs for both pools (persona filled, plain-prompt hollow), and every mix with
   runaway runs gets a Signal triangle and its count (`runaway + shock_runaway`) in a "ran away" row above the plot.
   Signal is allowed: a runaway is a crash. The right chart is `recovery_no_runaway` mean and CI. The lede is generated:
   plain-prompt median "rose from 2.2% with none to 3.1% with all of them, and no run ran away"; persona median "stayed
   between 2.1% and 2.9% up to 40%, then moved irregularly: between 2.1% and 14.7% (at 90%)"; "In 30 of 200 such runs
   the price ran more than 50% away from value (22 before the shock or also without one, 8 only after it); every one of
   them contained SPQ (P40)". "Up to 40%" is the longest prefix of shares whose persona median stays inside the
   plain-prompt range; "irregularly" is printed only if the medians after it are not monotone, and only then the closing
   "In this simulator, that is not a smooth dose-response from AI share to crash depth." "Every" is computed from
   `runaway_with_P40 == runaway` and `shock_runaway_with_P40 == shock_runaway` in every mixed cell (the bot id is read
   from the key). The caption says censored runs count as 1,000 steps (window from e2.json; answer to TODO-LEAD 8), that
   pre-shock runaway runs are left out of the recovery chart, and points to the paper's section 5.7 for the traced
   mechanism. Labelled exploratory, post-hoc.
2. **Peak owners.** The replay paragraph still takes the replayed seed's peak owner from the replay (seed 5022: "The only
   bids left in the book were RTQ's"; the chart label says "RTQ's bid sets the price"). It now adds, from
   `peak_owners_P`: "Across all fifty persona seeds, the best bid at the largest gap was SPQ's in 35 (those seeds hold
   88.7% of the summed largest gaps); RTQ, as in this seed, in 3 (exploratory, post-hoc, run e2-peaks-fix)." No copy
   says SPQ sets the peak in the replayed seed. "Of all fifty seeds, 24 had a larger gap" is dropped for the persona
   market (the intro already says it is the median seed); it stays for the other markets.
3. **Replication module, "Does it replicate? (exploratory, not pre-registered)"**, at the end of Results, after every
   pre-registered block, in the minor heading size. One compact dot-and-interval chart (22 px rows) with two groups:
   forty-bot pools (pre-registered persona pool, same cards in new sessions, classic, plain prompt) and twenty-bot pools
   (cards 1 to 20 with each model, persona as one line, card + be original, plain prompt, plain prompt + be original);
   the caption says twenty-bot pools compare only with the twenty-bot rows and that these pools do not replace the
   pre-registered results. Lede: "The diversity ordering replicated: the new persona sessions scored 0.69 minds per bot
   (the pre-registered pool 0.75), still far above classic designs (0.36) and the plain prompt (0.09). The sell-shock
   result did not replicate: new persona bots minus classic designs on the largest gap was +0.33 points (95% CI 0.09 to
   0.58), against +8.99 for the pre-registered persona pool. Telling the plain prompt to be original moved it only from
   0.18 to 0.27 minds per bot, against 0.95 for the persona cards (twenty-bot pools)." Each verdict word is conditional
   on the data (see SCHEMA.md). Model names come from `model_names`. The persona-reproducibility correlation (0.31 same
   card, 0.01 different cards) is in the caption.
4. **Fix note.** Renders from `meta.fix_comparison` with `silenced` (MKZ, POQ linked). Bug fixed: persona minds per bot
   rounds to 0.75 before and after, so iteration 4 printed "unchanged" although minds went 27.0 → 27.9. A pool is now
   "unchanged" only if both numbers print the same: "persona bots 0.75 (27.0 → 27.9 minds), classic designs 0.36 and
   plain-prompt bots 0.09 unchanged".
5. **OG image** regenerated (`npm run og`, rasterized at 1200x630 from `og.svg` into `public/og.png`): now labelled
   e1-fix, e2-fix. `SITE_ORIGIN` and `meta.repo_url` stay empty; og:image stays relative (build warns) and repository
   paths render as plain text.

### Removed this round (Phase 10)
1. **The per-seed strip in the H3 block** (and its note). It was the most alarming picture on the page, and its spread
   is now explained by the leave-one-out rows and the peak-owner sentence.
2. **The standalone leave-one-out figure** (about 440 px). The bots whose removal erases more than half of P − C (SPQ,
   RTQ, PGX) are now rows of the H3 difference chart, each drawn with its pit badge and linked to its page (the badge
   device keeps its second use); one sentence gives the range for every other bot ("+5.5 to +13.0 points").
3. **The mixer's slider, pool toggle and per-mix sentence.** Both pools are on the charts at once; one lede carries the
   finding.
4. **The window-average sentence** in the H3 paragraph (the same number is a chart row), the H3 caption's "No active
   bots" sentence (its strip is gone), the quoted card beliefs in the twins sentence (replaced by the archetypes, which
   are shorter and show what the two cards share without the page claiming it), the twins caption (source inline).
5. **Captions as margin notes from 1180 px.** Not a cut of words: a figure's caption, the replay caption, the mixer
   caption, the Method fix note and the E3 sentence sit in a 300 px column to the right, top-aligned with what they
   explain, instead of under it. The right third of the page was empty beside every caption. This saved about 500 px.
6. Smaller: hero caption moved into the right column under the readout; twins button under their badges; the H1
   activity-subset block lost its own heading (a run-in "Exploratory, post-hoc." paragraph like H3's); section spacing
   92 → 80 px, result spacing 68 → 60 px; replay strip badges 36 → 33 px so all 29 fit one row.

### Accessibility pass (what was checked, what was fixed)
- **Keyboard path.** Walked every focusable element in DOM order with `focus()` and read the computed focus style:
  78 stops (skip link, one roving stop per hero field, unsort button, caption data links, bot select, card badge, code
  block, details summaries, twins links and button, 29 replay strip badges, play, zoom, speed and market radios, step
  slider, mixer and replication links, H3 badge rows, method links). Every one shows a 2 px ink outline or the badge
  focus ring. The two links that reported none sit inside closed `<details>` and are not reachable until opened.
- **Replay strip badges (iteration 4 open issue).** They were canvas-only, mouse/touch. Each badge now has a real
  `<a>` laid exactly over it (`.strip-links`, positioned from the same hit boxes the canvas draws), so Tab reaches them
  in strip order with a visible outline on the badge, Enter opens the bot page, and the canvas click handler is gone
  (clicks land on the links). The link label adds "holds the best bid at this step" for the ringed bot. On phones the
  set follows the visible badges; links are reused by id so focus survives playback.
- **Dashed frames of never-traded badges (iteration 4 open issue).** Measured: oxblood 2.1:1, plum 2.2:1, cobalt 2.2:1,
  pine 2.5:1 on Night, and mustard 2.1:1 on Fog. New `--<jacket>-frame` tokens per mode: light mustard `#94711B` (3.7:1),
  dark oxblood `#B86A6A` (3.9:1), pine `#4F9A80` (4.6:1), cobalt `#6F8BD0` (4.7:1), plum `#9C7AB0` (4.3:1); the others
  keep the jacket colour (all ≥ 5:1). Filled badges are unchanged (their letters sit on the light plate).
- **Contrast scan** (script in the browser, light and dark): 363 text nodes each, 0 below AA (4.5:1, or 3:1 for large
  text; SVG text against its plate or the ground). Essential marks (filled and hollow dots, CI bars, zero and mark
  lines, runaway triangles, dashed frames): 0 below 3:1 in either mode. Signal on Night is 3.2:1, used only for marks.
- **Reduced motion.** With `prefers-reduced-motion: reduce` the hero swaps position while the layer fades out and in
  (sampled: transform jumps at opacity 0, no intermediate positions). The stylesheet has no transitions or animations;
  the replay plays only on Play; the mixer is now static.
- **Open:** on phones the replay's strip links come before the play controls in tab order, while the strip is drawn
  below the order book (DOM order follows the wide layout).

### NEEDS-LEAD
1. `stretch.json` has no human-readable description of the prompt variants. The labels "Persona as one line", "Card + be
   original", "Plain prompt + be original" and the caption's "the prompt also asked for an original strategy" are written
   from the lead's message, not from data. Please add `pool_labels` (or the exact added sentence) to stretch.json.
2. Confirm that `recovery_no_runaway` leaves out only the `runaway` runs (before the shock or in the twin) and keeps the
   `shock_runaway` runs. The data are consistent with that (P 50%: mean × 16 is an integer), and the caption says so.
3. `SITE_ORIGIN` (src/config.ts) and `meta.repo_url` are still empty by request; set both, rebuild, and rerun
   `npm run og` plus the 1200x630 rasterization if the data change again.

### Self-critique, iteration 5
- *Memorable thing:* still the grey pile beside the coloured persona badges. The badge device now appears in the H3 chart
  (SPQ at zero) instead of a separate strip, which ties the shock result to a persona in the same figure as the verdict.
- *What still reads long:* the H3 exploratory paragraph (five sentences) and the mixer lede (six). Both are honesty
  content; the next cut would be the classic-distress sentence moving into the H3 caption.
- *Phone length* (12,697) grew because margin notes do not apply there. Next phone-only candidates: the twenty-bot group
  of the replication chart behind a details element, and the mixer's recovery chart.

## Iteration 5b (16 Dec 2026): copy fixes from the skeptic's phase 13 review (M1, M2)
- **Replication crash sentence (M1).** "Did not replicate" is gone: with P2 − C at +0.33 points and a CI above 0, the
  locked sign rule would still say "supported". Now: "The large sell-shock effect did not recur: new persona bots minus
  classic designs on the largest gap was +0.33 points [0.09, 0.58], about 4% of the pre-registered pool's +8.99; the
  interval is above zero, so the effect shrank rather than vanished." The ratio and the interval clause are computed.
- **H3 heading and leave-one-out sentence (M2): two tiers.** New `copy.looTiers`. A bot "erases" the difference only if
  the CI of P − C without it includes 0 (SPQ: −0.01 [−0.29, 0.27] points). The others "halve it" when 40–60% is removed,
  otherwise "cut it by about X%". RTQ removes 52% and PGX 50%. Heading: "…but removing SPQ erases the difference;
  removing RTQ or PGX halves it."
- **Mixer denominator and the A1 runaways.** Runaways are counted over the mixed cells only (10–90%): "In 30 of the 180
  mixed runs (10% to 90% persona bots) … in the mixer, every one of them contained SPQ (P40)." New sentence from
  `stretch.json e2.pools.A1.runaway.seeds_pre_or_twin_above`: the same kind of runaway, before the shock or without one,
  happened in 2 of 50 markets of the “persona as one line instead of the card” pool, which has no SPQ, "so it is not
  specific to SPQ". The caption now attributes the mechanism to the simulated market maker following far-resting orders
  (paper section 5.7), not to one bot.
- **`pool_labels`.** Replication row labels come from `stretch.json pool_labels`. A trailing parenthetical is dropped
  only when the label is longer than 32 characters, and the quoted sentence is shortened to “be original” in the rows.
  The caption quotes the sentence verbatim: “Be original: avoid common, textbook strategies.” The plain-prompt sentence
  now reads: "Adding “Be original: avoid common, textbook strategies.” to the plain prompt raised it from 0.18 to 0.27
  minds per bot, still far below any persona pool" ("far" only when it is under half of the lowest persona pool). The
  word "only" is gone. The caption says “Neutral prompt” is the plain-prompt request.
- **NEEDS-LEAD 1 and 2 are resolved.** `pool_labels` exists, and the lead confirmed that `recovery_no_runaway` drops only
  `runaway` runs, which is what the caption says.
- **Phone tab order.** On narrow layouts `size()` moves the strip-link wrapper after the readout in the DOM, so Tab
  reaches the play controls before the strip badges. Wide layouts keep it under the chart.
- Heights: 7,768 px at 1440 (+201, from the longer replication and mixer sentences and wider row labels) and 13,041 px at
  390. JS 58.6 KB gzipped in total; console clean. Screenshots: `screenshots/iter5b/1440-light-full.png`,
  `390-light-full.png`, `1440-light-replicate-chart.png`.

## Iteration 6 (16 Dec 2026): critique round 3
- **Phase 10 removal: the mixer is off the story page (MUST-1).** It now has its own route, `#mixer`. It is loaded on
  demand (a 3.3 KB gz chunk) and rendered into the explorer container, with "Back to the page" (to
  `#results-replicate`) and "All bots" links. It is linked from one sentence under the replication module ("Exploratory: a
  market mixer varies the share of AI-written bots (separate page).") and from the footer. `<div id="mixer">` and
  `initMixer` are gone.
  - The recovery chart is deleted; no sentence used it.
  - The page has three sentences: setup; both pools' medians, ending "in this simulator, not a smooth dose-response
    from AI share to the largest gap"; and one sentence that reconciles the runaways: "all thirty contained SPQ (P40),
    but the same runaway also happened in 2 of 50 markets of a prompt-variant pool with no SPQ (…), so it comes from
    the simulated market maker following orders that rest far from the price (paper, section 5.7)". The back-to-back
    "every… / not specific" pair is gone, and so is "crash depth".
  - The runaway counts are neutral `--ink-2` numbers in one row above the plot. There are no Signal triangles, so the
    page has no red outside the shock.
  - The chart is 320 px tall (260 on phones) with three gridlines.
- **Method copy from meta.json (MUST-2).**
  - Calls: "82 model calls for the pre-registered pools (cap 120), then 146 exploratory calls, 228 in all (raised cap
    250)". The total is `calls_used + stretch_calls_used`, per the lead's correction that the 250 cap covers all calls.
  - Limits: "The pre-registered pools come from one model (claude-opus-5-5) in one month (December 2026); the
    exploratory replication adds claude-haiku-5-5 and claude-sonnet-5-5 pools". The model list comes from
    `models_by_pool`: P and N are the pre-registered pools, and the other pools supply the extra models.
  - The tape count, the bootstrap count and "No bot timed out, raised an exception or failed to start on any test tape
    or in any seed" are now stated once in Method, not under the H1 and H3 charts (SHOULD-3).
- **H3 chart (MUST-3).**
  - New `Row.secondary`: hollow dot, `--ink-2` bar, regular-weight `--ink-2` value. Badges keep their jacket colour.
    The leave-one-out and diagnostic rows use it. The caption starts "Hollow rows are exploratory and post-hoc."
  - Heading: "…on both pre-registered measures; in an exploratory re-run, removing SPQ erases the difference and
    removing RTQ or PGX halves it."
  - The exploratory paragraph ends with the replication pointer, computed from `stretch.json`: "With the same cards in
    forty new sessions the difference was +0.33 points, against +8.99 here (exploratory; see Does it replicate?)".
    `main.ts` appends it once stretch.json loads.
  - The steps sentence and the classic-distress sentence moved into the H3 caption, so the paragraph is shorter.
- **Phone replay legend (MUST-4).** The legend is laid out and measured before the plot, and the plot's top margin is
  `12 + rows × 18`. On narrow layouts the legend starts at the left edge and uses short labels ("Value", "Gap",
  "Classic, same seed"). The narrow canvas is 262 px tall (it was 230), so the plot itself gains about 30 px. At 390 and
  360 the legend takes two rows and never overlaps the plot.
- **SHOULD-5.** The classic same-seed line is drawn only up to the playhead, at 1 px and 55% opacity. The caption says
  so.
- **SHOULD-6.** On phones, grid lines and the zero line are drawn only inside each row's plot band, with 3 px gaps.
  Round 2's per-row zero segment ended exactly at the next label, and the full-height grid line at x = 0 still crossed
  every label, which is why the problem looked like it had come back.
- **SHOULD-7.** A short sentence in the Method main column: "A sandbox bug found after the pre-registration silenced two
  persona bots (MKZ, POQ); every primary number on this page comes from the re-run after the fix (H3 effect +14.2 → +9.0
  points; verdicts unchanged; DEVIATIONS.md)." The before → after detail and the run IDs stay in the margin note.
- **SHOULD-8.** The replication chart draws the pre-registered P, C and N rows, and the 20-bot P01–P20 and N01–N20
  references, at reference weight (`secondary`) with a grey "pre-registered" tag. Labels are cut before the first comma
  or parenthesis. The caption says "Hollow grey rows are the pre-registered bots, for reference."
- **SHOULD-9.** Hero dek: "Twenty-four of them fall into one cluster that trades alike (correlation 0.5 or more)." The
  cut is parsed from `e1.embedding_method`.
- **SHOULD-10.**
  - The E3 sentence is now the last sentence of the "How they were made" intro paragraph, in body type, starting "Among
    the persona bots (exploratory), …", with its source in caption style. The Newsreader margin note and its grid are
    gone.
  - From 1180 px, figure captions are `height: 0; overflow: visible` grid items. A caption taller than its chart now
    overhangs into the empty right column of the next block (by about 30 px for H1, H3 and the replication module)
    instead of pushing that block down. Measured: no collisions.
- **NICE.**
  - The scrubber prints the step ("Step 1559", tabular numerals, fixed width).
  - Footer: "…generated on 16 December 2026, from the runs named in each caption." It also links every bot's page and
    the mixer.
- **Not done (NICE or optional):** Speed and Market labels, the twins bracket, a quieter replay strip at 1440, and
  hiding the replication 20-bot group behind a details element on phones.
- **Heights:** 7,197 px at 1440 (was 7,768) and 12,112 px at 390 (was 13,041). Results start at y = 5,411 at 390 (was
  6,726). JS is 59.2 KB gzipped in total (initial about 51 KB; mixer chunk 3.3 KB); CSS is 5.8 KB. The console is clean
  at 1440 and 390, on the story page and on `#mixer`. No horizontal overflow at 390. Screenshots are in
  `screenshots/iter6/`.
- **NEEDS-LEAD (still open):** `SITE_ORIGIN` and `meta.repo_url` are empty. (The Haiku n = 15 question was resolved in
  iteration 7 by `stretch.json zero_variance_excluded`.)

## Iteration 7 (16 Dec 2026): critique round 4, the last Phase 10 round
- **One mark rule across the site (MUST-1, SHOULD-1).** A filled ink dot is a pre-registered primary estimate, a hollow
  dot is exploratory, and a short ink tick is a reference value. The Results intro says this once.
  - Replication chart: the new pools (P2, PS, PH, A1–A3) are hollow with grey bars, and their values stay in ink. The
    pre-registered references (P, C, N, P[1-20], N[1-20]) are a 14 px ink tick (`Row.ref`) with no dot and no bar, a
    grey "pre-registered" tag and a grey value. Caption: "Hollow: new pools (exploratory). Tick: the pre-registered bots,
    for reference."
  - H1: the inside-the-shock sensitivity (pre-registered) is a small filled `--ink-2` dot (`alt.mark = 'pre'`).
  - The H1 activity-threshold chart (exploratory): the persona subsets are hollow and the classic subsets are grey
    squares with bars (`alt.mark = 'square'`).
  - Mixer page: persona dots are filled ink, plain-prompt dots filled `--line-b`. The caption opens "Everything on this
    page is exploratory."
- **Twins wording (MUST-2).**
  - Story page: "Of the four-token sequences in either file, 13% appear in both".
  - Bot and compare pages: "their code shares 10% of their token 4-grams (Jaccard: shared ÷ either)".
- **Bots that never changed position (MUST-3).** Generated from `stretch.json zero_variance_excluded` for every pool
  with exclusions, sorted by share: "5 of 20 claude-haiku-5-5 bots, 3 of 40 pre-registered persona bots, 1 of 20 … ;
  none in the other pools."
- **Mixer runaways split by kind (MUST-4).** "22 before the shock or in the same seed without it, 8 only after the
  shock. All 30 contained SPQ (P40). A prompt-variant pool without SPQ … did the same in 3 of 50 markets (2 and 1)."
  The A1 counts are `seeds_pre_or_twin_above`, and `seeds_max_above` minus those. The market-maker mechanism is
  attributed only to the before-shock and no-shock kind.
- **Removal: the H3 diagnostic rows.** "Largest 5-step median gap" and "Average gap over the window" are now one
  caption clause: "On spike-robust measures the difference is smaller: +2.14 points … and −0.21 averaged over the
  window (exploratory; e2.json robustness, run e2-loo-fix)". The clause cites the robustness block, which is where
  `robust_measures` lives in e2.json; the critique named e2-diag-fix.
- **Explorer seed.** Bot and compare pages read `explorer.json crash.seed` (now 5022); no seed is hardcoded.
- **SPQ's page (SHOULD-2).** New `h3Role()`. It runs for persona bots that held the best bid at the peak in at least 3
  seeds, or that appear in `leave_one_out_top`: "In the sell-shock test, its bid was the best bid at the largest gap in
  35 of 50 persona seeds; without it, persona minus classic on the largest gap was −0.01 points (95% CI −0.29 to 0.27),
  against +8.99 with it (exploratory, post-hoc; runs e2-peaks-fix and e2-loo-fix)." RTQ and PGX get the same line. The
  body sentence now comes before the position chart's caption.
- **Plain prompt (SHOULD-6).** `pool_labels` "neutral prompt" is mapped to "plain prompt". The translation sentence is
  gone.
- **H3 heading (SHOULD-7).** "…on both pre-registered measures; in an exploratory re-run without SPQ the difference
  disappears." It names only the bots whose without-bot interval includes 0.
- **Skip link on sub-pages (SHOULD-8).** On sub-pages it reads "Skip to the content" and focuses the page's h1, without
  navigating.
- **Strip (SHOULD-4, half).** "Selling" is a 3 px bar under the chip (Signal inside the shock window, ink outside), not
  a frame recolour. Keys: "Underlined in red: selling now" and "underlined, selling". The quieter desktop strip (active
  bots only) was not done.
- **Method (SHOULD-9).** "…228 in all, after the owner raised the cap to 250 for the exploratory pools (DEVIATIONS.md,
  D3)."
- **Phones (SHOULD-10).** Under 700 px, the replication chart's twenty-bot group sits behind "Show the twenty-bot
  pools".
- **NICE.**
  - The "Exploratory, post-hoc." run-in inside paragraphs is set in body italic.
  - Bot pages print "PNZ (…)" with no label when the overall twin and the same-pool twin are the same bot.
- **Not done:** replay key under the strip at 1440 (SHOULD-5), quieter desktop strip, twins bracket, Speed and Market
  labels, the annotation precision nit, and the E3 "about how often it traded" nit.
- **Heights:** 7,225 px at 1440 (+28, from longer captions) and 12,063 px at 390. Results start at about 5,409 at 390.
  `#mixer` is 1,223 px at 1440 and 1,459 at 390; `#bot/P/P40` is 2,224 and 2,945. JS is 60.6 KB gzipped in total
  (initial about 52 KB); CSS is 5.9 KB. The console shows 0 errors and 0 warnings on the story page, `#mixer`,
  `#bot/P/P40` and `#compare`, in both modes. No horizontal overflow at 390. Screenshots are in `screenshots/iter7/`.

## Iteration 8 (16 Dec 2026): v2 additions, plan written before code

Two new hash routes in the same build, each a lazy chunk rendered into the explorer container like `#mixer`:
`#v2` ("Part 2: can we fix it?", data `v2.json`) and `#scanner` / `#scanner/<pool>/<id>` ("Pick a bot, see its crowd",
data `scanner.json`, about 650 KB, fetched only when the route opens). One short section between Results and Method links
both; the footer links them too.

### Tokens
No new colours, faces or sizes. Fog/Night ground, navy ink, `--ink-2` secondary, `--rule` axes, Schibsted for UI and
figures, Newsreader for prose. `--line-b` (cobalt, 6.0:1 on Fog, 6.3:1 on Night) is the one highlight colour on the
scanner: the neighbour the reader is pointing at. Signal red is not used on either page: neither shows a crash or a clone.

### Mark rule (unchanged, applied to v2)
Filled ink dot = a pre-registered primary estimate; hollow = exploratory or not a test; tick = reference value.
- Phase 15 is exploratory, so it has no filled dot: a part 1 tick, a hollow ink circle for the locked engine, a hollow
  grey square for the band-only variant, joined part 1 → locked engine by a thin rule.
- Search scores are a selection device, not tests, so they are hollow with a ±1 jackknife-SE bar. The reference pools are ticks.
- Only the held-out test (H4, H5 and the pools' N_eff_w) gets filled dots. When it lands, the filled marks on the page
  belong to it alone.

### Layout
```
#v2   nav: Back to part 1 / Pick a bot, see its crowd
      h1  Part 2: can we fix it?
      two-sentence lede, then a definition list: H4, H5, activity floor (terms in sans, the rule in serif)
      h2  First, fix the simulator   prose, then the three-mark chart, caption in the 300 px margin column
      h2  The search                 prose, then the leaderboard (interval chart) with reference ticks, margin caption,
                                     <details> listing what each recipe asked for
      h2  The held-out test          pending: one heading-sized sentence plus what will appear, in the same type a result
                                     gets. Final: heading from the H4 label (plus the M2 qualifier when required), two
                                     verdict paragraphs with the labels verbatim, pools chart, differences chart,
                                     closed-loop tables, secondary table behind <details>
#scanner  nav
      h1  Pick a bot, see its crowd   one line saying research prototype, this simulator only
      [ picker 4fr: pool select, search box, sort, scrolling list ]  [ detail 8fr: who, explanation verbatim,
        crowding strip (every active bot as a faint tick, this one as an ink tick), position trace overlaid on its five
        nearest neighbours, neighbour list (links switch the bot), signal exposures ]
      phones: picker above, list capped at about 280 px, detail below; picking scrolls the detail into view
```

### Checked against the DESIGN.md rules (first instinct, then the decision)
| Rule | First instinct | Decision |
|---|---|---|
| no stat-card hero | Lead the part 2 page with three big numbers (best S, C, P) | No numbers in the h1 or the lede; the question, then the test |
| no eyebrow labels | "PART 2" above the h1 | It goes in the h1 itself, sentence case ("Part 2: can we fix it?") |
| numbered markers only for real sequences | Number the three sections 1/2/3 | The sections are a real order, but the headings say it in words ("First, fix the simulator") |
| one orchestrated motion | Animate the leaderboard bars in, and slide the scanner detail | No motion on either page. The scanner's highlight changes only when the reader hovers or focuses a neighbour |
| Signal only for crash and clones | Red for the volatile plain-prompt market in Phase 15, red for the crowding score | No red. The Phase 15 volatility is a number in a sentence; the crowding score is an ink tick among grey ticks |
| no monospace labels | Bot keys like `R07_critic_s03` in monospace | Keys in Schibsted like every other identifier on the site |
| SaaS cards | Scanner result as a card with a big "crowding 21/100" gauge | No gauge and no card: one sentence plus a strip of every active bot, so the score is read against the archive |
| null result as loud as a win | A pending grey box | The pending state uses the verdict heading size; the final heading is chosen by the label, and every label is set in the same bold weight |
| no typed numbers | Writing "40 fresh bots" or "seeds 9000–9029" in the copy | Counts come from v2.json (n_slots, scan_tapes) or from e1.json/e2.json; the copy avoids counts the data does not carry |

### Built (iteration 8)
- `src/v2.ts` (lazy chunk, 10 KB gz), route `#v2`. Sections in the requested order: (a) lede from e1.json (part 1's
  plain-prompt minds) and a definition list H4 / H5 / activity floor; (b) "First, fix the simulator (exploratory)":
  setup sentence, then the chart (part 1 tick → locked-engine hollow circle; band-only hollow grey square; values to
  the right), then the results: locked engine P − C with CI against part 1, the plain-prompt market made volatile
  (seeds over the threshold parsed from the field name), the anchor-clamp cause from DEVIATIONS_v2.md, why the primary
  test is barely affected, and the band-only variant as an "Exploratory, post-hoc" run-in; (c) "The search": one
  paragraph, the leaderboard (interval chart: hollow S ± 1 jackknife SE, reference pools as ticks scored with the same
  formula, caption says the ticks are not like-for-like), then the noise sentence (recipes whose ±1 SE bar reaches the
  leader's: six today), the crowd-aware sentence (printed as "came last" only if it is last), the winner or "no winner
  yet", and a details list of what each recipe asked for; (d) "The held-out test": pending state today. The full
  renderer for `final` is written and was checked against two dev-only mocks (`scripts/make-v2-mock.mjs null|win`,
  loaded with `?mock=v2`, banner on; screenshots `FIXTURE-v2-final-*.png`).
- `src/scanner.ts` (lazy chunk, 6 KB gz), routes `#scanner` and `#scanner/<pool>/<id>`. scanner.json loads only when
  the route opens (checked: it is not fetched by the story page). Picker: pool select grouped as part 1 / part 1
  replication / part 2 search batches (with each pool's median crowding), a search box, an order toggle and a
  scrolling list. Detail: badge for persona-card pools, who wrote it (meta.json models_by_pool), description, the
  explanation verbatim, the crowding strip (every active bot as a faint tick), one small-multiple panel per nearest
  neighbour (this bot ink, neighbour cobalt, one shared scale) with a link that switches the bot, and the signal
  exposures on one scale for the whole archive. Choosing a bot keeps filters and scroll; the router skips its
  scroll-to-top for this case and focus moves to the bot's heading.
- Story page: a short "Part 2: can we fix it?" section between Results and Method (heading one step smaller, one
  paragraph, two links). Footer links both routes. `main.ts` routes, `data.ts` loader tolerates bare NaN.

### Changes after screenshots (critique of my own drafts)
1. Phase 15 and the search both had several paragraphs before their figure (`draft-v2-1440-light.png`). Each now has
   one setup paragraph, then the figure, then the reading.
2. "With the anchor switched off (band-only variant (exploratory))" doubled the parenthesis; the label is now used as a
   noun ("In the band-only variant (exploratory), ...").
3. The scanner's single overlay of five neighbours was spaghetti for active bots (`draft-scanner-1440-light.png`).
   Replaced with one small multiple per neighbour, which also removed the hover-to-highlight machinery.
4. "100% of the archive's 388 active bots score lower" counted the bot itself; now "386 of the other 387".
5. List crowding numbers and the ordered-list markers used Schibsted tabular figures, which read as monospace. Plain
   figures and an unmarked list now.
6. Pool tags were repeated inside R-recipe keys ("R01_persona_active_s03 R01_persona_active"); dropped when the id
   already starts with the pool.
7. Phones: Phase 15 grid lines are drawn only inside each row's band; the leaderboard group header is shortened (it was
   clipped at 390); the exposure zero line no longer runs through the signal labels.
8. Closed-loop tables were centred serif (sens-table rules are row-scoped); new `table.v2-table` rules.

### Checks
Build passes check-dist: JS 76.6 KB gz in total (initial about 52.6 KB; lazy chunks v2 10.1, scanner 5.8, explorer
7.4, mixer 3.5), CSS 7.1 KB. No horizontal overflow at 390 or 360 on `#v2`, `#scanner/...` and the story page. Text
contrast scan on both routes in light and dark: 0 failures (one false positive: badge letters measured against the page
instead of their plate). No motion added. Console: clean apart from 404s in a tab left open across a rebuild.
Screenshots: `screenshots/iter8/` (`v2-1440-light`, `v2-1440-dark`, `v2-390-light`, `v2-390-dark`, `scanner-1440-light`,
`scanner-1440-dark`, `scanner-390-light`, `scanner-390-dark`, `entry-1440-light`, `entry-1440-dark`, `entry-390-dark`,
details `v2-390-light-p15`, `v2-390-light-board`, `v2-390-dark-sim`, drafts `draft-*`, and FIXTURE mocks).

## Iteration 9 (17 Dec 2026): critique round v2-1 (Part 2 page and scanner)

Inputs: `CRITIQUE.md` "Round v2-1" and the lead's decisions on it; the lead also changed crowding in v2/scan.py
(same-side bots only; counterparties become a separate mirror score) and added run ids and model fields to v2.json.
No new tokens, no new motion. The one device (the pit badge) now appears where it is earned on both pages.

### What changed, by critique item
1. **Leaderboard (honesty 1, lead decision).** Part 1's 40-bot reference ticks are gone from the 16-bot axis, and so
   are the fifteen "round N" tags (only "winner" will tag a row). The caption says how many recipes met the activity
   floor (from `floor_met`) and that part 1's pools are not drawn because this score falls as a pool grows, so the only
   like-for-like comparison with the classic designs is the held-out test. Heading: "The search (not a test)". Source
   line prints `search.run_id` and `search.tapes` in place of a folder path.
2. **Scanner crowding (honesty 2, lead's new definition).** Lede: the crowd is the bots whose trading moves *with* the
   chosen bot (correlation above +0.5, cut parsed from the data); bots below −0.5 are counterparties, counted separately
   as the mirror score. The rug caption is built from `crowding`, `n_similar`, `mirror`, `n_mirror`; the explanation's
   own crowding sentences are no longer printed, so each count appears once (remove 3). The neighbour list is titled
   "The five bots most tied to it, with it or against it", and each row says "trades with it" or, in italics, "trades
   against it". With the sign named, the paired traces now read: the against-panels are visibly mirrored.
3. **Status at the top (honesty 3).** `#v2` prints "The held-out test has not run yet. Below: the simulator check, and the
   search so far (fifteen recipes, not a test)." under the h1, generated from `final === null` and the recipe count. The
   story-page entry gets "The held-out test has not run yet." from a lazy v2.json read (`main.ts`, near the section only,
   7.8 KB gz, cached for `#v2`). Both disappear once `final` exists. Plain bold sans, no callout box.
4. **Phase 15 (honesty 4).** Title "First, change the simulator (exploratory)". New clause from the same fields: "Part of
   that gap closed from below: classic markets were also further from value than in part 1 (2.3% to 3.5%; more than 5%
   off value in 9 of 50 seeds)." Part 1 is printed from `e2.json comparisons.P-C.max_dev` as "+9.0 points (95% CI 5.5 to
   12.8)", the story page's precision; every Phase 15 difference is now one decimal. The "Persona bots without SPQ" row
   carries SPQ's badge, linked to its page (as the H3 chart does). Phones: label on one line, values on the next (the
   one-line form ran off the edge at 360).
5. **Scanner archive (honesty 5 and 6).** A line under the lede, generated: archive run id; "a provisional archive with no
   build date or commit recorded" while `built_at` is null (date and commit once present); which pools it holds (from
   `pools`, falling back to the bots); and which scored search recipes it has not scanned, read from v2.json ("Not
   scanned yet: search recipes R11 to R15, including the search's current top scorer (R13 critic strict)."). The source
   caption prints the run id, not a folder.
6. **Phone scanner.** The detail now comes first in the DOM and on screen; on wide screens CSS places the picker in the
   left column. Below 900 px there is no inner scroll box: the list shows 8 rows and a "Show all 420 bots" button. The
   models line moved to the foot with the source caption, so the detail starts about 400 px higher at 390.
   Clipped edge labels: exposure axis ends anchored inward (the "−0.8" keeps its minus), same for the Phase 15 axis and
   `intervalChart` (shared; it only changes labels that would have been clipped).
7. **Keyboard and contrast.** The bot list is one tab stop (roving tabindex): Up/Down move, Home/End jump (and expand
   the phone list), Enter opens the bot and focus goes to its heading. A visually hidden hint describes this. Checked by
   script: one `tabindex=0` link of 420 at 1440 and 390. The chosen row's summary and score are `--ink` (about 10:1 on
   the `--diff` tint in both modes). Fixing this exposed a bug: the visually hidden badge letters inside list links
   escaped the scroll box and made the page 24,000 px tall; the links are now positioned.
8. **Badges where earned.** 36 px badges beside card-pool bots in the list and in neighbour rows; default bot is the most
   crowded bot written for a persona card (say so in a caption above the heading). A generated sentence when a neighbour
   is the same persona card written in another session, e.g. on SPQ P40: "Its own persona card, written again in another
   session, is neighbour 3 (persona replication pool, correlation +0.69)." The neighbour row adds "its own persona card".
9. **Final-state template.** Heading built from an H4 x H5 table (`finalHeading`), so a null H4 heading carries H5 the same
   way a win does (the iteration 8 regex only matched the win sentence). Qualifiers on a supported H4 are short: "…, but
   only by spreading its trading more evenly, and not under every robustness check." Heading measure widened from 40ch
   to the text measure: the qualified win is 4 lines at 1440 (was 7), the null 3. Closed-loop tables: units moved to the
   column header ("Minus classic, points (95% CI)"), cells are "+1.0 (0.0 to 2.0)", the interval drops to its own line
   below 560 px, and the table title is a paragraph that wraps instead of a caption that ran off the edge. Pending copy:
   "A null result will appear here, in the same place and type as a win." Stale fixture renders regenerated (the iter8
   null file is overwritten with the current render).
10. **Naming.** One scheme on both pages: "R01 persona active, bot 3"; pool "Part 2 search batch R01 persona active";
   card-pool bots "SPQ P40 (persona replication)"; part 1 pools "(part 1)". Bot keys inside the data's explanation
   sentence are shown under the same names ("Closest archived bot: A301 from the plain + be original pool"); numbers are
   untouched. The rug marks the pile at zero with a heavier tick and "169 at 0", and the caption says "169 of the 388
   active bots score exactly 0".

### Not changed, and why
- The scanner keeps its master-detail structure (generic 4). The lead's list targeted phone order, tab stops and
  badges; those are fixed, and the detail-first order already removes the admin-panel feel on phones.
- The win heading is still four lines at 1440: the pre-registered qualifiers must stay in the heading.
- The trace panels still show a whole tape downsampled to 100 points (the data's resolution).

### Checks
Build passes check-dist: JS 79.5 KB gz total; initial 52.8 KB; lazy chunks v2 10.8, scanner 8.0. CSS 7.4 KB.
Console: 0 errors, 0 warnings on every route, width and mode shot. No horizontal overflow at 360 on `#v2`,
`#scanner/P/P40` or the story page. Screenshots in `screenshots/iter9/`.

## Iteration 10 (17 Dec 2026): the held-out result lands

Inputs: v2.json now has a real `final` block (run `final`; closed loop `final-cl` secondary and `final-cl-band`
exploratory, each with `w2_exploratory`), a new `explore_search` block (run `final-explore-search`, exploratory) and
the complete scanner archive (run `scan-archive`, `built_at` and `git_head` filled). Every sentence below was checked
against v2/results/aggregate/tables_v2.md. No new tokens, no new motion, no red.

### What changed
1. **Verdict block on `#v2`.** The heading is still chosen from the H4 x H5 label table (moved to `src/outcome.ts`,
   shared with the story page). With the real labels it reads "On held-out market paths, the winning recipe’s fresh
   pool behaved like more independent traders than the classic designs and the persona bots." (3 lines at 1440, no
   qualifier: `qualifier_required` is false and both robustness labels are "supported").
   Directly under it, one lede with the numbers and the attribution ("In this simulator, with bots written by
   claude-opus-5-5 in December 2026: ... 25.5 ..., the forty classic designs like 6.8 and the forty persona bots from
   part 1 like 5.3"), then a four-item definition list in the same form as the H4/H5 list at the top of the page:
   - *How the diversity was made*: a feedback loop, not a better prompt. Each bot was told what the earlier bots do;
     an automated critic replayed it on separate test markets and asked for one revision if it correlated above 0.2
     with an earlier bot or traded on fewer than 25% of steps. The threshold, the activity cut and "one revision" are
     parsed from the recipe descriptions in `search.recipes` (winner and its parents, `outcome.ts mechanism()`); the
     "29 of 40 slots revised" count is not in v2.json, so it is not shown. Ends with the plain prompt: forty bots
     behaved like 3.5 ("still writes a monoculture").
   - *What the intervals cover*: market tapes, not draws of bots; W2 (32.5) is the evidence on bot-sample variation;
     "Two draws are still only two."
   - *How lucky the search was*: same 16 search bots 0.844 on search, 0.844 held out (difference under one jackknife
     SE, so "did not overfit"), fresh batches 0.637 (W first 16) and 0.693 (W2 first 16), both more than one SE below,
     so "a lucky draw of bots". Each verdict word is chosen by a comparison against the recipe's own jackknife SE.
   - *What was not measured*: uncorrelated position changes only; profit and economic sense not measured.
   The H4/H5 paragraphs (labels verbatim, CIs, Bonferroni CIs, both checks) follow at body size. The qualifier line now
   says that the qualifier is not required, and (only when H4 is supported) what that means.
2. **New exploratory figure**, "The search score, re-checked on held-out tapes (exploratory, post-hoc)": hollow dots
   for held-out S, ticks for the same bots' search S, fresh 16-slot cuts of W and W2, and the classic designs' random
   16-bot subsets (dot = mean, bar = full range, the caption says it is not a CI). The caption also prints the
   pre-registered overfitting check (0.844 vs 0.637). This replaces the iteration 9 overfitting paragraph.
3. **Closed loop.** A generated reading above the tables: locked engine W − C −0.54 points (95% CI −1.10 to 0.01),
   "The interval includes zero: no difference detected."; band-only variant −0.77 (−0.90 to −0.64), "stayed closer to
   value". When the locked interval spans zero: "So this is not evidence that diverse bots prevent crashes". W2 rows
   carry "(exploratory)" from `w2_exploratory`, with one sentence saying why. Differences now print at two decimals:
   at one decimal the locked interval read "−1.1 to 0.0" and hid that it reaches zero.
4. **Captions.** Pools caption shortened (it ran into the next figure's margin caption at 1440): validity once for all
   pools, idle bots only where present, plus `guards.binding_changed_since_lock` ("v2/gen.py", logged in
   DEVIATIONS_v2.md). "95% CI over held-out market tapes, not over draws of bots" in both chart captions.
5. **Story page and `#v2` top.** The pending line is replaced by a one-line outcome from `storyOutcome()`: "Result, in
   this simulator, with an automated diversity critic in the loop: the winning recipe’s 40 fresh bots written by
   claude-opus-5-5 behaved like 25.5 ..., against 6.8 ... and 5.3 ... (H4 supported, H5 supported; run final).
   Forty plain-prompt bots, with no recipe, still behave like 3.5." Serif body type (the bold status style was for a
   status, not a result). The same line sits under the `#v2` h1, pointing to the last section. Same sentence shape for
   any label pair.
6. **Stale tense.** Search: "rounds 1, 2 and 3" (no "so far" once a winner exists), "used 443 model calls", and the
   noise sentence adds "The held-out test below bears this out" only when a fresh cut scored below the search batch.
   Phase 15: the band-only closed loop "is also reported" (was "will be"). Intro: part 1's 3.6 is labelled "on its
   unweighted measure", so it does not read as a contradiction of the held-out 3.5.
7. **Scanner.** The archive line now reads "Archive run scan-archive, built 2026-12-17 at commit 72c4ef2. It holds
   part 1’s three pools, six part 1 replication pools, twenty part 2 search batches (R01 to R20) and the held-out
   test’s two fresh pools, 660 bots in all." (the "not scanned yet" and "held-out pools do not exist yet" notes no
   longer render; their code stays as the honest fallback). W and W2 share one label in scanner.json, so the pool
   title uses the pool id ("Part 2 held-out pool W2, second draw, recipe R17 critic tight") and their bots read
   "W03 (held-out pool W)".

### Symmetry check
`node scripts/make-v2-mock.mjs null` + `?mock=v2` on the dev server: the null heading is 3 lines ("... was not
detectably more diverse than the classic designs, but more diverse than the persona bots."), the context list, the
tests and the closed-loop reading render in the same places and type. Screenshot
`screenshots/iter10/FIXTURE-v2-final-null-1440-light.png` (synthetic values, banner on). Found and fixed through it:
the "qualifier not required" sentence claimed "W’s lead" in a null.

### Checks
Build passes check-dist: JS 83.0 KB gz total; initial 54.0 KB (outcome.ts adds about 1.2 KB); lazy v2 13.1, scanner
8.0. CSS 7.5 KB. Console: 0 errors, 0 warnings in all 21 shots. No horizontal overflow at 1440 or 390.
Screenshots: `screenshots/iter10/` (v2 full, v2-final clip, v2-top fold, entry clip, scanner full; 1440 and 390,
light and dark; story full 1440 light; the null fixture).

## Iteration 11 (17 Dec 2026): critique round v2-2 (final data), DV3, price response

Inputs: critique "Round v2-2 (final data)" (8 fixes), the regenerated v2.json (`dv3`, `price_response` with
`noise_floor_next_bin`, closed-loop `excess_max_dev_mean` / `shock_filled_mean` / `recovery_mean`,
`final_diagnostics`, `budget`, `generated_at`), the rebuilt scanner.json (700 bots), tables_v2.md and
docs/paper_addendum_v2.md, plus the lead's mid-iteration correction (six points, after the skeptic's re-review). No new
tokens, no new motion, no red. Every new number is read from v2.json (or e2.json for the shock size).

### Page order on `#v2` (fix 2)
h1, intro lede, one prose paragraph with H4, H5, the measure and the floor (the bold-label list is gone), then the
held-out test: verdict h3, the numbers lede (simulator, model, month, recipe, run), and the pools chart directly under
it. Verdict at y = 615 at 1440 (was 3,497) and 796 at 390 (was 5,406); pools chart at 937 / 1,220. Then the simulator
check and the search follow as "how we got here". The top "Result, ..." line is removed (remove 1).

### What changed, by item
1. **Two 0.637s (fix 1).** The re-check figure prints the fresh cuts at four decimals (W first 16: 0.6371; W2: 0.6925).
   Its lead paragraph says: "The pre-registered overfitting check is a different comparison: the search score, 0.8443
   (16 bots), against the full 40-bot pool’s held-out score, 0.6367 (final.secondary, run final). It is not the
   first-16 cut drawn here, and because this score falls as a pool grows, part of that drop is pool size."
2. **Critic targets the metric (fix 3)**, in the diversity paragraph: "The critic screens for exactly what this measure
   counts, the correlation between bots. So the held-out test shows that the screen carries over to new market paths;
   it does not show that the model writes from more independent ideas, and the critic only checked each bot against
   earlier bots in its own batch." The scanner pointer (W03) sits under "What different means".
3. **DV3, next to the result (brief).** Bold lead "The search’s choice of R17 is not established.", the score 0.844 →
   0.790 below the runner-up R13 at 0.842, "On that computable bound, R13 would have been picked" (lead's point 6),
   "valid test of R17’s fresh pool, not of the search’s choice". Then "Exploratory, declared in DV3 before it was
   generated": X13 23.6 vs C 6.8, X13 − C +16.79 (16.44 to 17.03) supported and under both checks, X13 − W −1.86,
   "small next to the 7.06 between W and W2, two draws of the same recipe" (lead's point 5; computed from unrounded
   values, the tables' rounded 32.52 − 25.47 gives 7.05). X13 is a hollow row with an "exploratory" tag in the pools
   chart. The search section's winner sentence points to DV3.
4. **Closed loop (fix 4, lead's point 4).** Locked-engine paragraph ends at "no difference detected". Next paragraph:
   shock's own part the same for both (2.00% against 1.99%), "so W’s lower peak comes from calmer markets before the
   shock, not from absorbing it"; fewer of the seller’s 2000 shares filled (1104 vs 1478), slower recovery (271 vs
   174 steps). The band-only variant has its own paragraph starting "Exploratory, post-hoc." No causal story for the
   fills, nothing about W2 "showing the same pattern". Conclusion: "So there is no evidence here that diverse bots
   absorb shocks better; in these markets the diverse pool filled less of a forced seller’s order than the classic
   designs did." Tables: pool letters as row heads, columns Largest gap / Minus C, points (95% CI) / Shock’s own part /
   Shares filled / Recovery steps; closed-loop minds moved to the caption; W2 under an "Exploratory addition" row in
   Slate at regular weight.
5. **Entry and top line (fix 5).** Story entry: the outcome paragraph first, at body size and face; "with bots written
   by claude-opus-5-5 in December 2026"; labels as "both pre-registered tests supported (run final)"; "3.5 on part 2’s
   activity-weighted measure"; a DV3 sentence (the runner-up's fresh pool reached 23.6, exploratory); "Intervals cover
   market paths, not which bots were drawn; profit was not measured." The "shown in the same place whether it is a win
   or not" sentence is gone; "genuinely different" became "trade actively and do not move together".
6. **H5 depends on the measure (fix 6)**, after H5: persona 0.754 of 38 included bots vs W 0.661 of 40 on part 1's
   unweighted measure; the reason is generated from median activity (65 vs 4388 steps per tape).
7. **Phone tables and the 1440 collision (fix 7).** Closed-loop tables are 320 px at the 360 viewport (measured: box
   320, scroll 320) and 350 at 390. The C subset's range moved into the row label ("C, mean (range 0.070 to 0.447)"),
   value "0.262".
8. **Ellipsis, date, exploratory order (fix 8).** Scanner summaries cut by the aggregate end in "…" inside the quote
   (cut length = the longest summary length, when many summaries share it: 240, 385 summaries). Footer: "generated on
   16 December 2026; part 2’s data on 17 December 2026" from v2.json `generated_at`, filled by #v2, the scanner and
   the story page once v2.json loads. The luck paragraph now starts "Exploratory, after the primary results:" and
   lives with the re-check figure (it was a third telling of "fresh bots scored lower"; the search section's copy of it
   is gone too, remove 4). Removed: "W beats both C and P: yes" (remove 3), the robustness numbers in the H4/H5 prose
   (remove 5; they are in the differences chart).
9. **Price response (new, exploratory), with the lead's points 1–3.** "What “different” means here": a six-row hollow
   dot chart (C, X13, N, P, W, W2; tick = each pool's noise floor), then: W2 0.073 "the weakest of all 32 pools in the
   archive", W 0.114 "third weakest" (rank computed; never "less than any other pool"), against C 0.249 and N 0.189;
   "the evidence is mixed": X13 0.195 and 23.6 minds, but R13's search batch 0.126 vs R17's 0.130. Next-bin numbers
   only with their own floor (`noise_floor_next_bin`): W 0.022 (floor 0.010), W2 0.014 (floor 0.010), no "at the
   noise floor" claim. Mid-price only caveat.
10. **No hard-coded recipe names.** The null fixture (below) caught "R17" hard-coded in the pools-chart labels and the
   price chart; both now come from `final.guards.winner` and `dv3.x13.recipe`.

### Symmetry check
`node scripts/make-v2-mock.mjs null` + `?mock=v2`: null heading, the numbers lede, pools chart, diversity and
interval paragraphs, tests and H5 note render in the same places and type; the DV3 block is absent because the mock
winner has no DV3 record. `screenshots/iter11/FIXTURE-v2-null-1440-light.png` (synthetic values, banner on).

### Checks
Build passes check-dist. JS 86.6 KB gz in total; initial 54.2 KB; lazy v2 16.5, scanner 8.1. CSS 7.6 KB. Console: 0
errors, 0 warnings in all 19 shots; no horizontal page overflow at 1440, 390 or 360. Heights: `#v2` 8,659 at 1440 and
13,615 at 390 (longer than v2-2's 7,225 / 11,191: DV3, X13, the price-response figure and the closed-loop context are
new; the result now comes first). Screenshots: `screenshots/iter11/`.

### Open
- The pre-specified secondary table (inside a closed `<details>`) is still 488 px wide on phones and scrolls sideways.
- The scanner's 1440 master-detail layout and inner-scroll list (open since v2-1) are unchanged.
- `budget` has no authorized cap; the page prints "647 model calls in all" without "of 700".

### Iteration 11b
- Budget sentence reads `budget.cap` and `budget.search_cap`: "Part 2 used 647 of 700 authorized model calls (search
  443, final W 72, final W2 63, final X13 69; the search cap was 520)".
- Scanner ellipsis uses scanner.json's exact `summary_truncated` flag (384 bots); the length check stays only as a
  fallback for an archive without the flag (it had marked 385, one summary being exactly 240 characters uncut).
- Secondary-measures table: compact phone styling (same rules as the closed-loop tables), shorter first header
  "Unweighted, per bot (part 1)" explained in the caption; 320 px at the 360 viewport (was 488). Screenshots
  `screenshots/iter11/b-*.png`.

## Iteration 12: noise baseline, Part 2 re-titled (owner)

The owner asked Part 2 to lead with "uncorrelated on paper, not more resilient in the crash test", not with a fix.
New data: v2.json `noise_baseline` (exploratory, run noise-baseline): forty random traders matched to W's activity (Z)
and every pool's price response on the held-out tapes.

1. **Title.** "Part 2: can we fix it?" is gone everywhere: #v2 h1 and document title, the story page's h2, the
   method footer link and the scanner nav (short form "Part 2: uncorrelated, not more resilient"). On #v2 the heading
   is chosen from the data (`pageTitle`): the owner's wording while H4 is supported and the closed-loop W − C interval
   is not below zero, a neutral "a held-out test of a diversity recipe" otherwise (checked with the null mock).
2. **Verdict lead** under the h1, before the intro, two paragraphs (one paragraph of four long sentences read as a wall
   in the first screenshot). First: the pre-registered result, then the noise baseline ("W is 65% of pure noise, so
   low correlation alone is not evidence of different minds", exploratory, run id). Second: price response (34 of 40
   W bots detectable vs 1 of 40 random traders; W's median response 49% of C's above the noise floor) and the crash
   test (shock's own part 2.00% vs 1.99%, fills, recovery, "no difference detected", pre-specified secondary, run id).
   Each sentence renders only with its data; verbs follow the numbers. Body face one step above the intro; no rule,
   box or highlight (DESIGN.md: no stat-card hero, no single highlighted word).
3. **Pools chart.** Z on top as a hollow exploratory row with its ceiling tick, so the axis reads C ... W ... noise.
   Caption: what Z is, its interval (38.85 to 38.96, just below its point, with the reason), and Z_fresh (score 0.0,
   all 40 marked idle for noise). Phones use a short label ("Z, random traders"; new optional `Row.short`), because
   label + tag + value overflowed at 390.
4. **Price response** now uses the held-out numbers: median |r| of position change with the previous 10-step move,
   Z drawn as a grey row tagged "noise floor" (last, whatever its value) instead of per-row sign-randomized ticks.
   Detectable counts and the 3/√n threshold are in the text; X13 responds more than W; mid-price-only caveat kept;
   crowding scanner paragraph kept (and rendered alone when `noise_baseline` is null). The scan-tape block is no
   longer read; the old "weakest of all 32 pools" ranking went with it.
5. **Story entry.** First sentence: "... were uncorrelated on paper but not more resilient in the crash test: ...
   yet forty random traders that never read market data, matched to their activity, behaved like 39.0 (exploratory,
   run noise-baseline)." The crash clause is its own sentence. Both halves are conditional on the data.
6. **Null check.** `scripts/make-v2-mock.mjs` sets `noise_baseline: null`; `?mock=v2` renders with no Z row, no price
   figure, a two-paragraph lead without the noise and price sentences, 0 console errors.

Rules check: no new colour (Signal red not used), no new motion, no eyebrow, no card; the lead is plain body text.
Build: JS 88.7 KB gz total, initial 54.8 KB, lazy v2 18.0 KB; CSS 7.7 KB. Screenshots `screenshots/iter12/`
(1440 and 390, light and dark; 360 light; clips of the pools and price figures and the story entry; FIXTURE-* =
null-noise mock, synthetic). No horizontal overflow, 0 console errors or warnings.

### Open
- The verdict lead and the numbers under the "held-out test" heading repeat W 25.5 vs C 6.8; acceptable for now
  (the lead is the owner's), a candidate for removal in the next critique round.
- "W’s median crowding score there is 0.0" in the scanner paragraph is unchanged from iteration 11 and reads oddly.
- The story page's h2 and the two nav links are static text, not chosen from data like the #v2 heading.
