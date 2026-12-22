'use strict';

const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const run = promisify(execFile);

const SITE = path.join(__dirname, '..', 'site');
const CHROME = process.env.CHROME || '/usr/bin/google-chrome';
const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.xml': 'application/xml',
  '.txt': 'text/plain',
  '.webmanifest': 'application/manifest+json',
};

let server;
let base;
let dom;

before(async () => {
  server = http.createServer((req, res) => {
    const rel = (req.url || '/').split('?')[0];
    const file = path.join(SITE, rel === '/' ? 'index.html' : rel);
    if (!file.startsWith(SITE) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
      res.writeHead(404);
      res.end('not found');
      return;
    }
    res.writeHead(200, { 'content-type': TYPES[path.extname(file)] || 'application/octet-stream' });
    res.end(fs.readFileSync(file));
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${server.address().port}`;
  const { stdout } = await run(
    CHROME,
    ['--headless=new', '--no-sandbox', '--disable-gpu', '--virtual-time-budget=2000', '--dump-dom', base + '/'],
    { encoding: 'utf8', maxBuffer: 8 * 1024 * 1024, timeout: 60000 },
  );
  dom = stdout;
});

after(() => server.close());

test('rendered page: the title is the host and the h1 is the belief', () => {
  assert.match(dom, /<title>georges-camera\.nodejavascript\.com<\/title>/);
  assert.match(dom, /<h1[^>]*>Your camera should be yours to look through\.<\/h1>/);
});

test('rendered page: nothing executable runs — only the JSON-LD data block is a <script>', () => {
  const scripts = [...dom.matchAll(/<script\b([^>]*)>/gi)].map((m) => m[1]);
  for (const attrs of scripts) assert.match(attrs, /type="application\/ld\+json"/, `executable script: <script${attrs}>`);
});

test('rendered page: the header brand goes to this site, the footer links home and the pattern layer is painted', () => {
  assert.match(dom, /<a class="brand" href="\/">/);
  assert.match(dom, /href="https:\/\/nodejavascript\.com\/"/);
  assert.match(dom, /class="dvs-pattern"/);
});

test('every asset answers 200 from the local server', async () => {
  for (const p of ['/', '/styles.css', '/favicon.svg', '/favicon.ico', '/og.png', '/robots.txt', '/sitemap.xml']) {
    const r = await fetch(base + p);
    assert.equal(r.status, 200, p);
  }
});
