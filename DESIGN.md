# ONE MIND — design brief for the site

## Subject, audience, job
- **Subject:** forty AI-written "traders" that may secretly be the same mind.
- **Audience:** quants, fintech founders, AI researchers, recruiters scrolling LinkedIn on a phone.
- **Primary job:** a stranger understands the finding in ten seconds, then can verify every number in two minutes.

## Where the visual identity comes from
Open-outcry trading pits. Pit traders wore colored jackets and a badge with a three-letter acronym, and traded by shouting and hand signals. Each persona gets a **pit badge**: a three-letter acronym and a jacket color. This is the one memorable device. Everything else stays quiet.

(Badges are uppercase because real badges were. That is subject content, not a label style; do not use all-caps anywhere else.)

## Starting tokens (review and revise before building)
Color:
- Fog `#E4E8EB` — page ground (light)
- Navy ink `#1B2733` — text (light); Night `#1A2530` — ground (dark), with Fog as text
- Slate `#8A96A1` — rules, axes, secondary text
- Jackets (persona colors, muted): mustard `#C79A2B`, oxblood `#8C3B3B`, pine `#2F6B57`, cobalt `#3555A3`, plum `#6C4A7E`
- Signal `#D2342A` — used **only** for the crash and the fabricated/clone highlights, nowhere decorative

Type (Google Fonts, with real fallback stacks; tabular numerals for all numbers):
- Schibsted Grotesk — headlines, UI, badges, figures
- Newsreader — long-form body text, line-height ~1.6, measure ≤ 70 characters

## Layout
```
[ HERO ]  40 badges in a loose 8×5 grid, each with persona line on hover/tap
          → one orchestrated motion: badges slide into the clusters their
            behavior actually forms; the headline states the measured result
          (the headline is written from results; no headline before data)

[ HOW THEY WERE MADE ]  left: one persona card   right: the raw code it got
                        a "hidden twins" pair: two different personas, near-identical behavior

[ THE CRASH ]  canvas replay: price vs fundamental, depth ladder, badges pulse
               when they sell; scrubber, play/pause, speed; P-market vs C-market toggle

[ RESULTS ]  each hypothesis as one plain sentence + CI chart; nulls stated as plainly

[ METHOD · LIMITS · REPRODUCE ]  short, linked to repo, paper, prereg commit
```
Left-aligned text column; figures may break out to full width. No card grid.

## Rules (these are the tells of generated pages — do not use them)
- No cream-and-terracotta, no black-with-acid-green, no broadsheet hairline-and-columns look, no rounded-card SaaS kit with grey shadows and gradient washes.
- No tracked-out eyebrow labels above headings, no "A · B · C" meta strings, no "→" on buttons, no monospace for small labels, no single highlighted word in a headline.
- No stat-card hero (big number, small label, gradient). The number in this story is shown by the badges merging, not by a card.
- One orchestrated motion (the hero merge). No fade-up-on-scroll for every section. Motion elsewhere only in response to the user (scrubber, toggle, hover).
- Numbered markers only for real sequences.
- Copy: plain verbs, sentence case, one job per sentence, no hype ("revolutionary", "game-changing"). Buttons say exactly what happens ("Play the crash", "Show the twins").
- All data shown is real output from `site/data/`. No placeholder numbers survive to the final build; if a result is missing, the section says so.

## Quality floor
Responsive to 360 px; visible keyboard focus; `prefers-reduced-motion` replaces the merge with a crossfade; color contrast AA; light and dark via `prefers-color-scheme`. Vite + TypeScript + D3, canvas for the replay, SVG for badges. Initial JS ≤ 200 KB gzipped. Build to `site/dist`, deployable to Vercel as static files.

## Process
1. Write a token plan (colors, type scale, layout sketch, three principles) in `site/DESIGN_NOTES.md`.
2. Check it against the rules list above; for anything that reads like a default, revise it and note why.
3. Build.
4. Screenshot at 1440 px and 390 px, light and dark. Critique in `DESIGN_NOTES.md`: what is the one memorable thing, what can be removed. Fix. Repeat at least twice.
