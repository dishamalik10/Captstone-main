// Run after `expo export -p web`, before uploading dist/ to Cloudflare Pages.
//
// Wrangler's Pages upload skips every folder named `node_modules`. Expo puts the
// app's fonts in dist/assets/node_modules/..., so without this step the fonts
// are missing on the live site, each font request gets index.html instead,
// and the app never gets past its loading spinner.
//
// This moves dist/assets/node_modules to dist/assets/vendor and rewrites the
// paths in the built JS, CSS and HTML to match.
const fs = require('fs');
const path = require('path');

const dist = path.join(__dirname, '..', 'dist');
const from = path.join(dist, 'assets', 'node_modules');
const to = path.join(dist, 'assets', 'vendor');

if (!fs.existsSync(dist)) {
  console.error('dist/ not found: run `npx expo export -p web` first.');
  process.exit(1);
}
if (fs.existsSync(from)) {
  fs.rmSync(to, { recursive: true, force: true });
  fs.renameSync(from, to);
}

let rewritten = 0;
let left = 0;
function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      walk(file);
    } else if (/\.(js|css|html|json)$/.test(entry.name)) {
      const text = fs.readFileSync(file, 'utf8');
      if (text.includes('assets/node_modules/')) {
        fs.writeFileSync(file, text.split('assets/node_modules/').join('assets/vendor/'));
        rewritten += 1;
      }
      if (fs.readFileSync(file, 'utf8').includes('assets/node_modules')) left += 1;
    }
  }
}
walk(dist);

if (left > 0) {
  console.error(`${left} file(s) still point at assets/node_modules.`);
  process.exit(1);
}
console.log(`prepare-web-dist: fonts moved to assets/vendor, ${rewritten} file(s) rewritten.`);
