# Open Worlddive landing site

Bilingual static landing page (English at `/`, Chinese at `/zh/`) for the open-source project.

## Build

```bash
python3 site/build.py
```

Outputs `index.html`, `zh/index.html`, `llms.txt`, `sitemap.xml`, `robots.txt`. Edit copy in `build.py` (`CONTENT`) and re-run.

## Preview locally

```bash
python3 -m http.server 8899 --directory site
# open http://127.0.0.1:8899/  (中文: /zh/)
```

Or through the Niji update server preview route: `http://<host>:8795/site/` (en) and `/site/zh/`.

## Deploy plan

- Static hosting: Cloudflare Pages (recommended) or GitHub Pages; publish directory = `site/`.
- Custom domain: set `SITE_URL` in `build.py`, add CNAME/records at the DNS provider, rebuild.
- Assets: real Niji Phone screenshots, our own presenter-niji Live2D frame (`niji-hero.png`), the live pixel-world recording (`demo-pixel-world.mp4`), current Niji Phone app recording (`demo-niji-app.mp4`) and phone browser walkthrough (`demo-open-site.mp4`).

## Deploy (Cloudflare Pages)

The site is published as a direct-upload Pages project named `open-worlddive`
(config in repo-root `wrangler.toml`, output dir `site/`):

```bash
wrangler pages deploy site --project-name=open-worlddive --branch=main
```

Current URL: `https://open-worlddive.pages.dev` (custom domain not bound yet).

## Visit counter

`site/_worker.js` (Pages advanced-mode worker) serves the static assets plus:

- `POST /api/visits/hit` → increments the counter and returns `{ "visits": N }`
- `GET /api/visits` → read-only public JSON `{ "visits": N }`

The counter lives in the `VISITS` KV namespace (binding in `wrangler.toml`),
stores only a total and per-day counts — no IPs, cookies, or visitor IDs.
The footer fetch shows "Page views: N / 累计访问：N 次" once per browser session;
local static previews without the worker simply hide it. To reset: `wrangler kv key put --namespace-id <id> total 0 --remote`.
