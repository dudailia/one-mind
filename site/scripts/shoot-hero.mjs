// Visual QA of the story page's first screen (sprint r2): viewport screenshots of the hero after the collapse has
// settled, the readout with a badge hovered or tapped, reduced motion, Firefox, plus overflow, console errors and the
// cumulative layout shift of the load (Chromium, with and without throttling).
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright node scripts/shoot-hero.mjs <base-url> <out-dir>
import { createRequire } from 'node:module';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const [base, outDir] = process.argv.slice(2);
if (!base || !outDir) {
  console.error('usage: node scripts/shoot-hero.mjs <base-url> <out-dir>');
  process.exit(2);
}
const require = createRequire(import.meta.url);
const pw = require(process.env.PLAYWRIGHT_MODULE ?? 'playwright');
mkdirSync(outDir, { recursive: true });
const out = (f) => resolve(outDir, f);
const report = [];
const SIZES = [
  [1440, 900],
  [1024, 768],
  [768, 1024],
  [390, 844],
  [360, 780],
];
const SETTLE = 3200;

async function open(browser, w, h, scheme, extra = {}) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, colorScheme: scheme, deviceScaleFactor: 1, ...extra });
  const page = await ctx.newPage();
  const errors = [];
  page.on('console', (m) => (m.type() === 'error' || m.type() === 'warning') && errors.push(`${m.type()}: ${m.text()}`));
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => {
    window.__cls = 0;
    new PerformanceObserver((l) => {
      for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value;
    }).observe({ type: 'layout-shift', buffered: true });
  });
  return { ctx, page, errors };
}

async function facts(page) {
  return page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    cls: typeof window.__cls === 'number' ? Number(window.__cls.toFixed(4)) : null,
    mode: document.getElementById('stacks')?.className,
    readoutTop: Math.round(document.getElementById('readout')?.getBoundingClientRect().top ?? -1),
  }));
}

// ---- Chromium: hero at five widths, light and dark
const chromium = await pw.chromium.launch();
for (const [w, h] of SIZES) {
  for (const scheme of ['light', 'dark']) {
    const { ctx, page, errors } = await open(chromium, w, h, scheme);
    await page.goto(base + '/', { waitUntil: 'networkidle' });
    await page.waitForTimeout(SETTLE);
    const f = `hero-${w}-${scheme}-fold.png`;
    await page.screenshot({ path: out(f) });
    report.push({ engine: 'chromium', shot: f, ...(await facts(page)), errors });
    await ctx.close();
  }
}

// ---- readout: a persona badge hovered at 1440 x 820; a plain badge tapped at 390 x 664
for (const scheme of ['light', 'dark']) {
  const { ctx, page, errors } = await open(chromium, 1440, 820, scheme);
  await page.goto(base + '/', { waitUntil: 'networkidle' });
  await page.waitForTimeout(SETTLE);
  await page.locator('#fig-P g.badge[aria-label^="LTZ"]').hover();
  await page.waitForTimeout(200);
  const f = `readout-hover-1440x820-${scheme}.png`;
  await page.screenshot({ path: out(f) });
  report.push({ engine: 'chromium', shot: f, ...(await facts(page)), errors });
  await ctx.close();
}
for (const scheme of ['light', 'dark']) {
  const { ctx, page, errors } = await open(chromium, 390, 664, scheme, { hasTouch: true, isMobile: true });
  await page.goto(base + '/', { waitUntil: 'networkidle' });
  await page.waitForTimeout(SETTLE);
  await page.locator('#fig-N').evaluate((el) => el.scrollIntoView({ block: 'start' }));
  await page.waitForTimeout(300);
  await page.locator('#fig-N g.badge[aria-label^="N02"]').tap();
  await page.waitForTimeout(900);
  const f = `readout-tap-plain-390x664-${scheme}.png`;
  await page.screenshot({ path: out(f) });
  report.push({ engine: 'chromium', shot: f, ...(await facts(page)), errors });
  // and a persona badge: its readout sits under the persona floor
  await page.locator('#fig-P').evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(300);
  await page.locator('#fig-P g.badge[aria-label^="VGQ"]').tap();
  await page.waitForTimeout(900);
  const f2 = `readout-tap-persona-390x664-${scheme}.png`;
  await page.screenshot({ path: out(f2) });
  report.push({ engine: 'chromium', shot: f2, ...(await facts(page)), errors });
  await ctx.close();
}

// ---- reduced motion: mid-crossfade and settled
{
  const { ctx, page, errors } = await open(chromium, 1440, 900, 'light', { reducedMotion: 'reduce' });
  await page.goto(base + '/', { waitUntil: 'networkidle' });
  await page.waitForTimeout(SETTLE);
  const anims = await page.evaluate(() => document.getAnimations().length);
  const f = 'reduced-1440-light-fold.png';
  await page.screenshot({ path: out(f) });
  report.push({ engine: 'chromium', shot: f, anims, ...(await facts(page)), errors });
  await ctx.close();
}

// ---- layout shift of the load under a slow network and a slow CPU (Lighthouse-like mobile and desktop)
for (const [w, h, label] of [
  [1350, 940, 'desktop'],
  [412, 823, 'mobile'],
]) {
  const { ctx, page, errors } = await open(chromium, w, h, 'light');
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 150, downloadThroughput: (1.6 * 1024 * 1024) / 8, uploadThroughput: (750 * 1024) / 8 });
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: label === 'mobile' ? 4 : 1 });
  const t0 = Date.now();
  await page.goto(base + '/', { waitUntil: 'load' });
  await page.waitForFunction(() => document.getElementById('hero')?.classList.contains('ready'), null, { timeout: 20000 });
  const readyMs = Date.now() - t0;
  await page.waitForTimeout(4000);
  const lcp = await page.evaluate(
    () =>
      new Promise((r) => {
        new PerformanceObserver((l) => {
          const e = l.getEntries().at(-1);
          r({ lcpMs: Math.round(e.startTime), lcpEl: e.element ? `${e.element.tagName.toLowerCase()}#${e.element.id || ''}.${e.element.className || ''}` : null });
        }).observe({ type: 'largest-contentful-paint', buffered: true });
      }),
  );
  report.push({ engine: 'chromium', throttled: label, readyMs, ...lcp, ...(await facts(page)), errors });
  await ctx.close();
}
await chromium.close();

// ---- Firefox at 1440 and 390, light and dark
const firefox = await pw.firefox.launch();
for (const [w, h] of [
  [1440, 900],
  [390, 844],
]) {
  for (const scheme of ['light', 'dark']) {
    const ctx = await firefox.newContext({ viewport: { width: w, height: h }, colorScheme: scheme });
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
    await page.goto(base + '/', { waitUntil: 'networkidle' });
    await page.waitForTimeout(SETTLE);
    const f = `hero-firefox-${w}-${scheme}-fold.png`;
    await page.screenshot({ path: out(f) });
    const sw = await page.evaluate(() => document.documentElement.scrollWidth);
    report.push({ engine: 'firefox', shot: f, scrollWidth: sw, errors });
    await ctx.close();
  }
}
await firefox.close();
console.log(JSON.stringify(report, null, 1));
