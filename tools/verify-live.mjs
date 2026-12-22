#!/usr/bin/env node
// Live check for the deployed site: https://georges-camera.nodejavascript.com
// Exit 0 = the deployed site is good; 1 = a check failed.

const HOST = 'georges-camera.nodejavascript.com';
const BASE = `https://${HOST}`;
const fails = [];

async function get(path, opts = {}) {
  const r = await fetch(BASE + path, { redirect: 'manual', ...opts });
  return { status: r.status, headers: r.headers, body: await r.text() };
}

const home = await get('/');
if (home.status !== 200) fails.push(`/ returned ${home.status}`);
if (!home.body.includes(`<title>${HOST}</title>`)) fails.push('title is not the host');
if (!/<h1[^>]*>[^<]+<\/h1>/.test(home.body)) fails.push('no <h1>');
for (const m of home.body.matchAll(/<script\b([^>]*)>/gi)) {
  if (!/type="application\/ld\+json"/.test(m[1])) fails.push(`executable script: <script${m[1]}>`);
}
const cc = home.headers.get('cache-control') || '';
if (!cc.includes('no-store')) fails.push(`/ cache-control is "${cc}" — a deploy would be invisible`);

const idx = await get('/index.html');
if (idx.status !== 301) fails.push(`/index.html returned ${idx.status}, expected 301`);
const priv = await get('/privacy');
if (priv.status !== 301 || !String(priv.headers.get('location') || '').endsWith('/#privacy'))
  fails.push(`/privacy returned ${priv.status} -> ${priv.headers.get('location')}`);

for (const p of ['/styles.css', '/favicon.svg', '/favicon.ico', '/favicon-180.png', '/og.png',
                 '/robots.txt', '/sitemap.xml', '/manifest.webmanifest',
                 '/screenshot-library-thumbnails.png', '/screenshot-library-list.png']) {
  const r = await get(p);
  if (r.status !== 200) fails.push(`${p} returned ${r.status}`);
}

if (fails.length) {
  console.error(`LIVE CHECK FAILED — ${fails.length} problem(s):`);
  for (const f of fails) console.error('  - ' + f);
  process.exit(1);
}
console.log(`live check ok — ${BASE} answers, no-store, no JavaScript, ${10} assets 200`);
