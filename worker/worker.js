/**
 * Cloudflare Worker: безопасный прокси векторизации поисковых запросов
 * через NVIDIA NIM (nvidia/nemotron-3.5-embed-1b, 256d Matryoshka).
 *
 * Секрет NVIDIA_API_KEY хранится только в зашифрованном окружении Cloudflare Workers
 * и никогда не передаётся в браузер. Повторные запросы кэшируются на узлах Cloudflare Edge.
 */

const ALLOWED_ORIGINS = new Set([
  "https://givi5me.github.io",
  "http://localhost:8000",
  "http://localhost:8080",
  "http://127.0.0.1:8000",
  "http://127.0.0.1:8080",
]);

const MODEL = "nvidia/nemotron-3.5-embed-1b";
const DIM = 256;
const NVIDIA_URL = "https://integrate.api.nvidia.com/v1/embeddings";

// Ограничение частоты с одного IP в рамках изолята (до 30 запросов в минуту)
const ipBuckets = new Map();
const RATE_WINDOW_MS = 60_000;
const RATE_MAX_REQ = 30;

function corsHeaders(origin) {
  const allow = ALLOWED_ORIGINS.has(origin) ? origin : "https://givi5me.github.io";
  return {
    "Access-Control-Allow-Origin": allow,
    "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400",
    "Vary": "Origin",
  };
}

function checkRateLimit(ip) {
  const now = Date.now();
  if (ipBuckets.size > 2000) {
    for (const [k, v] of ipBuckets.entries()) {
      if (now - v.start > RATE_WINDOW_MS) ipBuckets.delete(k);
    }
  }
  const rec = ipBuckets.get(ip);
  if (!rec || now - rec.start > RATE_WINDOW_MS) {
    ipBuckets.set(ip, { start: now, count: 1 });
    return true;
  }
  if (rec.count >= RATE_MAX_REQ) return false;
  rec.count += 1;
  return true;
}

export default {
  async fetch(request, env, ctx) {
    const origin = request.headers.get("Origin") || "";
    const headers = corsHeaders(origin);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers });
    }

    const url = new URL(request.url);
    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/health")) {
      return new Response(
        JSON.stringify({ ok: true, model: MODEL, dim: DIM }),
        { status: 200, headers: { ...headers, "Content-Type": "application/json; charset=utf-8" } }
      );
    }

    if (request.method !== "POST" || (url.pathname !== "/embed" && url.pathname !== "/")) {
      return new Response(
        JSON.stringify({ error: "Not found" }),
        { status: 404, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    if (origin && !ALLOWED_ORIGINS.has(origin)) {
      return new Response(
        JSON.stringify({ error: "Forbidden origin" }),
        { status: 403, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    const clientIp = request.headers.get("CF-Connecting-IP") || "unknown";
    if (!checkRateLimit(clientIp)) {
      return new Response(
        JSON.stringify({ error: "Rate limit exceeded, try again in a minute" }),
        { status: 429, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    let payload;
    try {
      payload = await request.json();
    } catch {
      return new Response(
        JSON.stringify({ error: "Invalid JSON" }),
        { status: 400, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    const rawQ = typeof payload?.q === "string" ? payload.q.trim() : "";
    if (!rawQ || rawQ.length > 600) {
      return new Response(
        JSON.stringify({ error: "Query must be 1..600 chars" }),
        { status: 400, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    // Проверяем кэш Cloudflare Edge по нормализованному запросу
    const normKey = rawQ.toLowerCase().replace(/\s+/g, " ");
    const cacheUrl = new URL("https://lenin-embed-cache.internal/v1");
    cacheUrl.searchParams.set("m", MODEL);
    cacheUrl.searchParams.set("d", String(DIM));
    cacheUrl.searchParams.set("q", normKey);
    const cacheReq = new Request(cacheUrl.toString(), { method: "GET" });
    const cache = caches.default;

    const cachedResp = await cache.match(cacheReq);
    if (cachedResp) {
      const data = await cachedResp.json();
      return new Response(
        JSON.stringify({ v: data.v, cached: true }),
        { status: 200, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    if (!env.NVIDIA_API_KEY) {
      return new Response(
        JSON.stringify({ error: "Worker secret NVIDIA_API_KEY is not configured" }),
        { status: 500, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    const nvResp = await fetch(NVIDIA_URL, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${env.NVIDIA_API_KEY}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        input: [rawQ],
        model: MODEL,
        input_type: "query",
        dimensions: DIM,
        encoding_format: "float",
      }),
    });

    if (!nvResp.ok) {
      const errText = await nvResp.text();
      return new Response(
        JSON.stringify({ error: `Upstream HTTP ${nvResp.status}`, detail: errText.slice(0, 200) }),
        { status: 502, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    const nvJson = await nvResp.json();
    const rawVec = nvJson?.data?.[0]?.embedding;
    if (!Array.isArray(rawVec) || rawVec.length !== DIM) {
      return new Response(
        JSON.stringify({ error: "Invalid upstream embedding" }),
        { status: 502, headers: { ...headers, "Content-Type": "application/json" } }
      );
    }

    let normSq = 0;
    for (let i = 0; i < DIM; i++) normSq += rawVec[i] * rawVec[i];
    const inv = normSq > 0 ? 1 / Math.sqrt(normSq) : 1;
    const vec = new Array(DIM);
    for (let i = 0; i < DIM; i++) {
      vec[i] = Math.round(rawVec[i] * inv * 100000) / 100000;
    }

    const bodyStr = JSON.stringify({ v: vec });
    ctx.waitUntil(
      cache.put(
        cacheReq,
        new Response(bodyStr, {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "Cache-Control": "public, max-age=604800",
          },
        })
      )
    );

    return new Response(
      JSON.stringify({ v: vec, cached: false }),
      { status: 200, headers: { ...headers, "Content-Type": "application/json" } }
    );
  },
};
