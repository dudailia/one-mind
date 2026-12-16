import { defineConfig, type Plugin } from 'vite';
import { cpSync, existsSync, mkdirSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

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

export default defineConfig({
  base: './',
  publicDir: 'public',
  build: { outDir: 'dist', emptyOutDir: true, target: 'es2020' },
  plugins: [copyData()],
});
