// Cloudflare Pages advanced-mode worker for the standalone landing site.
// Serves the static assets and a tiny privacy-friendly visit counter backed by
// the VISITS KV namespace. No IPs, cookies, or per-visitor identifiers stored.
// Public API: GET /api/visits -> { visits }, POST /api/visits/hit -> { visits }.

const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
};

async function readTotal(kv) {
  const n = Number(await kv.get("total"));
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

async function recordHit(kv) {
  const total = (await readTotal(kv)) + 1;
  const dayKey = "day:" + new Date().toISOString().slice(0, 10);
  const dayCount = Number(await kv.get(dayKey)) || 0;
  await Promise.all([
    kv.put("total", String(total)),
    kv.put(dayKey, String(dayCount + 1)),
  ]);
  return total;
}

function json(body, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: JSON_HEADERS });
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    if (pathname === "/api/visits" || pathname === "/api/visits/hit") {
      if (!env.VISITS) return json({ error: "counter not configured" }, 503);
      try {
        if (pathname === "/api/visits/hit" && request.method === "POST") {
          return json({ visits: await recordHit(env.VISITS) });
        }
        if (request.method === "GET" || request.method === "HEAD") {
          return json({ visits: await readTotal(env.VISITS) });
        }
        return json({ error: "method not allowed" }, 405);
      } catch (err) {
        return json({ error: "counter unavailable" }, 500);
      }
    }
    return env.ASSETS.fetch(request);
  },
};
