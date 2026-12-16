import { defineConfig, type Plugin } from 'vite';
import { cpSync, existsSync, mkdirSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { SITE_ORIGIN } from './src/config';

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
      return html
        .replace('<meta property="og:image" content="og.png" />', `<meta property="og:image" content="${origin}/og.png" />\n    <meta property="og:url" content="${origin}/" />`);
    },
  };
}

export default defineConfig({
  base: './',
  publicDir: 'public',
  build: { outDir: 'dist', emptyOutDir: true, target: 'es2020' },
  plugins: [copyData(), absoluteOg()],
});
