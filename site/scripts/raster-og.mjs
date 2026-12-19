// Rasterizes site/public/og.svg to site/public/og.png at 1200x630 in a headless browser (the SVG loads Schibsted
// Grotesk from Google Fonts, so this needs network), and writes a 550 px wide preview of the LinkedIn thumbnail
// to the path given as the first argument (optional).
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright node scripts/raster-og.mjs [preview.png]
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '..');
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? 'playwright');
const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
const page = await browser.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1 });
await page.goto(pathToFileURL(resolve(root, 'public/og.svg')).href, { waitUntil: 'networkidle' });
await page.waitForTimeout(800);
await page.screenshot({ path: resolve(root, 'public/og.png') });
const preview = process.argv[2];
if (preview) {
  const p2 = await browser.newPage({ viewport: { width: 550, height: 289 }, deviceScaleFactor: 1 });
  await p2.goto(pathToFileURL(resolve(root, 'public/og.png')).href);
  await p2.evaluate(() => {
    const src = location.href;
    document.body.style.margin = '0';
    document.body.innerHTML = `<img src="${src}" width="550" height="289">`;
  });
  await p2.waitForTimeout(300);
  await p2.screenshot({ path: resolve(preview) });
}
await browser.close();
console.log('wrote public/og.png' + (preview ? ` and ${preview}` : ''));
