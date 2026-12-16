// Post-build guard: no fixture data or fixture code paths may reach site/dist,
// and the initial JS must stay under 200 KB gzipped.
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { fileURLToPath } from 'node:url';
import { join, resolve } from 'node:path';

const dist = resolve(fileURLToPath(new URL('.', import.meta.url)), '../dist');
const files = [];
const walk = (d) => readdirSync(d).forEach((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : files.push(join(d, f))));
walk(dist);
let bad = 0;
for (const f of files) {
  const txt = readFileSync(f, 'utf8');
  if (/FIXTURE|\/fixtures\//.test(txt)) {
    console.error(`fixture text found in ${f}`);
    bad++;
  }
}
const js = files.filter((f) => f.endsWith('.js'));
const gz = js.reduce((s, f) => s + gzipSync(readFileSync(f)).length, 0);
const css = files.filter((f) => f.endsWith('.css')).reduce((s, f) => s + gzipSync(readFileSync(f)).length, 0);
console.log(`dist: ${files.length} files; JS ${(gz / 1024).toFixed(1)} KB gzipped; CSS ${(css / 1024).toFixed(1)} KB gzipped`);
if (gz > 200 * 1024) {
  console.error('initial JS exceeds 200 KB gzipped');
  bad++;
}
process.exit(bad ? 1 : 0);
