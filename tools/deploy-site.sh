#!/usr/bin/env bash
# Publish site/ to the dvs-sites droplet for georges-camera.nodejavascript.com,
# purge the CDN cache and smoke-check every asset.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== static tests =="
node --test test/site.test.js

echo "== publish =="
rsync -az --delete site/ dvs-sites:/srv/georges-camera/
ssh dvs-sites 'chmod -R a+rX /srv/georges-camera'

echo "== reload Caddy (the georges-camera block must already be in the Caddyfile) =="
ssh dvs-sites 'caddy validate --config /etc/caddy/Caddyfile >/dev/null && systemctl reload caddy'

echo "== purge the CDN =="
( cd ~/Documents/git/gitlab.com/datavisionstudios/docker-compose-master && .venv/bin/python3 ~/.cloudflare_purge.py --all )

echo "== smoke check =="
for path in / /styles.css /favicon.svg /favicon.ico /og.png /robots.txt /sitemap.xml /manifest.webmanifest /screenshot-library-thumbnails.png /screenshot-library-list.png; do
  code=$(curl -s -o /dev/null -w '%{http_code}' "https://georges-camera.nodejavascript.com$path")
  printf '  %-40s %s\n' "$path" "$code"
  [ "$code" = "200" ] || { echo "FAILED: $path returned $code"; exit 1; }
done

cache=$(curl -sI https://georges-camera.nodejavascript.com/ | grep -i '^cache-control' | tr -d '\r')
case "$cache" in
  *no-store*) echo "  cache-control: $cache" ;;
  *) echo "FAILED: / is not no-store ($cache) — a deploy would be invisible to a returning visitor"; exit 1 ;;
esac

echo "deployed https://georges-camera.nodejavascript.com/"
