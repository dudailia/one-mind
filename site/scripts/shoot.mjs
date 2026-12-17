// Visual QA: full-page screenshots of site routes at given widths, light and dark, plus console errors and
// horizontal-overflow checks. Playwright is not a site dependency; point PLAYWRIGHT_MODULE at any installed
// playwright package and CHROME_PATH at a Chromium binary when the bundled one is not installed.
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright CHROME_PATH=/path/to/chrome \
//     node scripts/shoot.mjs <base-url> <out-dir> <spec.json>
// spec.json: [{ "name": "v2", "path": "/#v2", "widths": [1440, 390], "schemes": ["light", "dark"], "full": true,
//               "clip": "#v2-final" (optional selector: element screenshot instead of the page) }]
import { createRequire } from 'node:module';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const [base, outDir, specFile] = process.argv.slice(2);
if (!base || !outDir || !specFile) {
  console.error('usage: node scripts/shoot.mjs <base-url> <out-dir> <spec.json>');
  process.exit(2);
}
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? 'playwright');
const spec = JSON.parse(readFileSync(specFile, 'utf8'));
mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
const report = [];
for (const s of spec) {
  for (const w of s.widths ?? [1440]) {
    for (const scheme of s.schemes ?? ['light']) {
      const ctx = await browser.newContext({ viewport: { width: w, height: s.height ?? 900 }, colorScheme: scheme, deviceScaleFactor: 1 });
      const page = await ctx.newPage();
      const errors = [];
      page.on('console', (m) => {
        if (m.type() === 'error' || m.type() === 'warning') errors.push(`${m.type()}: ${m.text()}`);
      });
      page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
      await page.goto(base + s.path, { waitUntil: 'networkidle' });
      await page.waitForTimeout(s.wait ?? 600);
      if (s.scrollTo) {
        await page.locator(s.scrollTo).first().scrollIntoViewIfNeeded();
        await page.waitForTimeout(800);
      }
      const file = resolve(outDir, `${s.name}-${w}-${scheme}${s.clip ? '' : s.full === false ? '-fold' : '-full'}.png`);
      if (s.clip) await page.locator(s.clip).first().screenshot({ path: file });
      else await page.screenshot({ path: file, fullPage: s.full !== false });
      const m = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight }));
      report.push({ shot: file.split('/').pop(), width: w, scrollWidth: m.sw, overflow: m.sw > w, height: m.h, errors });
      await ctx.close();
    }
  }
}
await browser.close();
console.log(JSON.stringify(report, null, 1));
