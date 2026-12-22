'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const SITE = path.join(__dirname, '..', 'site');
const HOST = 'georges-camera.nodejavascript.com';
const html = fs.readFileSync(path.join(SITE, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(SITE, 'styles.css'), 'utf8');

test('the title is the host and nothing else', () => {
  const m = html.match(/<title>([^<]*)<\/title>/);
  assert.ok(m, 'no <title>');
  assert.equal(m[1].trim(), HOST);
});

test('og:site_name and the canonical URL name the host', () => {
  assert.match(html, new RegExp(`<meta property="og:site_name" content="${HOST.replace(/\./g, '\\.')}"`));
  assert.match(html, /<link rel="canonical" href="https:\/\/georges-camera\.nodejavascript\.com\/"/);
});

test('the only scripts are the JSON-LD block and the two first-party files', () => {
  const srcs = [...html.matchAll(/<script[^>]*\ssrc="([^"]+)"/gi)].map((m) => m[1]);
  assert.deepEqual(srcs, ['/consent.js', '/rollbar.js'], 'the only script files are the consent gate and the reporter');
  // every script WITHOUT a src must be the structured-data block, which is JSON, not code
  for (const [, attrs] of html.matchAll(/<script\b([^>]*)>/gi)) {
    if (/\ssrc=/.test(attrs)) continue;
    assert.match(attrs, /type="application\/ld\+json"/, `unexpected inline script: <script${attrs}>`);
  }
  assert.equal(/\son[a-z]+\s*=\s*"/i.test(html), false, 'an inline event handler attribute');
  assert.equal(/javascript:/i.test(html), false, 'a javascript: URL');
  // the Google tag is NOT in the page — consent.js appends it only after a yes
  assert.equal(/googletagmanager/i.test(html.replace(/<!--[\s\S]*?-->/g, '')), false, 'the Google tag is in the page');
  assert.match(html, /<script src="\/consent\.js" data-ga-id="G-[A-Z0-9]+" defer><\/script>/);
});

test('no link writes a .html URL', () => {
  for (const [, url] of html.matchAll(/(?:href|src)="([^"]+)"/g)) {
    assert.equal(/\.html?($|[?#])/i.test(url), false, `html URL: ${url}`);
  }
});

test('the footer links the privacy section, the mother site and the GitHub repo by address', () => {
  assert.match(html, /id="privacy"/);
  assert.match(html, /href="#privacy"/);
  assert.match(html, /href="https:\/\/nodejavascript\.com\/"/);
  assert.match(html, /href="https:\/\/github\.com\/nodejavascript\/georges-camera"/);
  assert.match(html, /class="gh-star"/); // the tiny yellow star beside the GitHub address
  assert.match(css, /\.gh-star\s*\{[^}]*fill:\s*var\(--yellow\)/);
});

test('the header brand goes to this site, not to nodejavascript.com', () => {
  const header = html.match(/<header class="top">[\s\S]*?<\/header>/);
  assert.ok(header, 'no header');
  assert.match(header[0], /<a class="brand" href="\/">/);
  assert.equal(/<nav/i.test(header[0]), false, 'the header carries no nav');
});

test('theme colour and background are this site\'s own values', () => {
  assert.match(html, /<meta name="theme-color" content="#2f7dd8"/);
  assert.match(css, /--bg:\s*#0b1220;/);
  assert.match(css, /--accent:\s*#2f7dd8;/);
});

test('every local asset the page references exists', () => {
  const refs = new Set();
  for (const [, url] of html.matchAll(/(?:href|src)="(\/[^"#?]*)"/g)) refs.add(url);
  assert.ok(refs.size >= 5, 'expected several local assets');
  for (const url of refs) {
    const file = path.join(SITE, url === '/' ? 'index.html' : url);
    assert.ok(fs.existsSync(file), `missing: ${url}`);
  }
});

test('description stays inside the search-result length and the page states what it does', () => {
  const m = html.match(/<meta name="description" content="([^"]*)"/);
  assert.ok(m, 'no meta description');
  assert.ok(m[1].length >= 50 && m[1].length <= 160, `description is ${m[1].length} chars`);
  assert.match(html, /<h1>[^<]+<\/h1>/);
});

test('robots.txt allows every page and names the sitemap; the sitemap is the host root', () => {
  const robots = fs.readFileSync(path.join(SITE, 'robots.txt'), 'utf8');
  assert.match(robots, /User-agent: \*/);
  assert.match(robots, /Allow: \//);
  assert.match(robots, new RegExp(`Sitemap: https://${HOST.replace(/\./g, '\\.')}/sitemap\\.xml`));
  const sitemap = fs.readFileSync(path.join(SITE, 'sitemap.xml'), 'utf8');
  assert.match(sitemap, new RegExp(`<loc>https://${HOST.replace(/\./g, '\\.')}/</loc>`));
});
