// Visual QA: full-page screenshots of site routes at given widths, light and dark, plus console errors and
// horizontal-overflow checks. Playwright is not a site dependency; point PLAYWRIGHT_MODULE at any installed
// playwright package and CHROME_PATH at a Chromium binary when the bundled one is not installed.
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright CHROME_PATH=/path/to/chrome \
//     node scripts/shoot.mjs <base-url> <out-dir> <spec.json>
// BROWSERS=chromium,webkit,firefox shoots in each engine (default chromium); file names then carry the engine.
// spec.json: [{ "name": "v2", "path": "/#v2", "widths": [1440, 390], "schemes": ["light", "dark"], "full": true,
//               "clip": "#v2-final" (optional selector: element screenshot instead of the page),
//               "reduced": true (optional: prefers-reduced-motion: reduce) }]
import { createRequire } from 'node:module';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const [base, outDir, specFile] = process.argv.slice(2);
if (!base || !outDir || !specFile) {
  console.error('usage: node scripts/shoot.mjs <base-url> <out-dir> <spec.json>');
  process.exit(2);
}
const require = createRequire(import.meta.url);
const pw = require(process.env.PLAYWRIGHT_MODULE ?? 'playwright');
const engines = (process.env.BROWSERS ?? 'chromium').split(',').map((b) => b.trim()).filter(Boolean);
const tagged = engines.length > 1 || engines[0] !== 'chromium';
const spec = JSON.parse(readFileSync(specFile, 'utf8'));
mkdirSync(outDir, { recursive: true });

const report = [];
for (const engine of engines) {
const browser = await pw[engine].launch(engine === 'chromium' && process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
for (const s of spec) {
  for (const w of s.widths ?? [1440]) {
    for (const scheme of s.schemes ?? ['light']) {
      const ctx = await browser.newContext({ viewport: { width: w, height: s.height ?? 900 }, colorScheme: scheme, deviceScaleFactor: 1, reducedMotion: s.reduced ? 'reduce' : 'no-preference' });
      const page = await ctx.newPage();
      const errors = [];
      page.on('console', (m) => {
        if (m.type() === 'error' || m.type() === 'warning') errors.push(`${m.type()}: ${m.text()}`);
      });
      page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
      await page.goto(base + s.path, { waitUntil: 'networkidle', timeout: 90000 });
      await page.waitForTimeout(s.wait ?? 600);
      if (s.scrollTo) {
        await page.locator(s.scrollTo).first().scrollIntoViewIfNeeded();
        await page.waitForTimeout(800);
      }
      const file = resolve(outDir, `${s.name}${tagged ? `-${engine}` : ''}-${w}-${scheme}${s.clip ? '' : s.full === false ? '-fold' : '-full'}.png`);
      if (s.clip) await page.locator(s.clip).first().screenshot({ path: file });
      else await page.screenshot({ path: file, fullPage: s.full !== false });
      const m = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight }));
      report.push({ engine, shot: file.split('/').pop(), width: w, scrollWidth: m.sw, overflow: m.sw > w, height: m.h, errors });
      await ctx.close();
    }
  }
}
await browser.close();
}
console.log(JSON.stringify(report, null, 1));
