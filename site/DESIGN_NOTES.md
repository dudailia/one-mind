# ONE MIND site: design notes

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
