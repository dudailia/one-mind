import { defineConfig, type Plugin } from 'vite';
import { cpSync, existsSync, mkdirSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { SITE_ORIGIN } from './src/config';
import { readData, shareCopy } from './scripts/share-copy.mjs';

const root = fileURLToPath(new URL('.', import.meta.url));

// Copies site/data/*.json (written by scripts/aggregate.py) into dist/data at build time.
// site/fixtures/ is never copied: fixtures exist only for the dev server.
function copyData(): Plugin {
  return {
    name: 'one-mind-copy-data',
    apply: 'build',
    closeBundle() {
      const src = resolve(root, 'data');
      const out = resolve(root, 'dist/data');
      mkdirSync(out, { recursive: true });
      if (!existsSync(src)) return;
      for (const f of readdirSync(src)) {
        if (f.endsWith('.json')) cpSync(resolve(src, f), resolve(out, f));
      }
    },
  };
}

// og:image and og:url must be absolute for link previews. They come from the single SITE_ORIGIN constant
// in src/config.ts; while it is empty the relative og.png stays and the build says so.
function absoluteOg(): Plugin {
  return {
    name: 'one-mind-absolute-og',
    transformIndexHtml(html) {
      const origin = SITE_ORIGIN.replace(/\/$/, '');
      if (!origin) {
        console.warn('[one-mind] SITE_ORIGIN is empty: og:image stays relative (set it in src/config.ts once the site is deployed).');
        return html;
      }
      // og:title and og:description from the data (scripts/share-copy.mjs, the same rule as the hero headline).
      const copy = shareCopy(readData(resolve(root, 'data')));
      const attr = (t: string): string => t.replace(/&/g, '&amp;').replace(/"/g, '&quot;');
      if (copy) {
        html = html
          .replace(/<meta property="og:title" content="[^"]*" \/>/, `<meta property="og:title" content="${attr(copy.headline)}" />`)
          .replace(/<meta\s+property="og:description"\s+content="[^"]*"\s*\/>/, `<meta property="og:description" content="${attr(copy.description)}" />`)
          .replace(/<meta\s+property="og:image:alt"\s+content="[^"]*"\s*\/>/, `<meta property="og:image:alt" content="${attr(copy.alt)}" />`);
      }
      return html
        .replace('<meta property="og:image" content="og.png" />', `<meta property="og:image" content="${origin}/og.png" />\n    <meta property="og:url" content="${origin}/" />`);
    },
  };
}

// Starts the data downloads a route needs from an inline script in <head>, before the module script has loaded
// (sprint r2 used <link rel="preload" as="fetch">; sprint r3: WebKit never matched those preloads to the later fetch()
// and warned "preloaded ... but not used within a few seconds", so Safari downloaded each file twice). src/data.ts
// load() takes the started request from window.__omData and falls back to its own fetch. Every route reads the four
// hero files; #v2, #scanner and the bot pages also start their own files. The URLs are data/<file>.json, exactly the
// ones load() fetches. Nothing from the data is put into the HTML here.
const startData = `(function () {
  if (!window.fetch) return;
  var h = decodeURIComponent(location.hash), f = ['e1', 'personas', 'meta', 'e2'];
  if (h === '#v2') f.push('v2');
  else if (h === '#v3') f.push('v3');
  else if (/^#scanner(\\/|$)/.test(h)) f.push('scanner', 'v2');
  else if (/^#(bots$|bot\\/|compare(\\/|$))/.test(h)) f.push('explorer', 'bots');
  var p = (window.__omData = {});
  f.forEach(function (n) {
    p[n] = fetch('./data/' + n + '.json').catch(function () { return null; });
  });
})();`;
function startHeroData(): Plugin {
  return {
    name: 'one-mind-start-data',
    apply: 'build',
    transformIndexHtml: {
      order: 'post',
      handler: () => [{ tag: 'script', children: startData, injectTo: 'head' as const }],
    },
  };
}

export default defineConfig({
  base: './',
  publicDir: 'public',
  build: { outDir: 'dist', emptyOutDir: true, target: 'es2020' },
  plugins: [copyData(), absoluteOg(), startHeroData()],
});
