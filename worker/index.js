const OWNER_ID = "1449235608022286347";
const OWNER_NAME = "ylemn";
const BOT_NAME = "lit";
const FINGERPRINT = "1581918d6d796eb8";

const SEED_RELEASES = [
  {
    version: "1.3.0",
    date: "2026-12-20",
    title: "Fast music & interactive cards",
    changes: [
      "Rebuilt /music around fast 320kbps streams with cover art and yt-dlp fallback",
      "Added Lyrics, More Info, and Open buttons right on the player card",
      "Turned /util weather into tabs (Current, 3-Day, Details)",
      "Turned /util define into tabs (Definitions, Examples & Synonyms, Audio)",
      "Added Refresh and More Stats (rank, 7d, 24h range, ATH) to /crypto price",
    ],
  },
  {
    version: "1.2.0",
    date: "2026-12-20",
    title: "Borderless UI, music, polls & optional token",
    changes: [
      "Switched CV2 cards to a clean borderless dark style",
      "Added /account token manager (encrypted, ephemeral, modal-based)",
      "Added /ai summary to recap recent messages in DMs or servers",
      "Added /music search, play, lyrics, and Spotify now playing",
      "Added /util poll with single/multi choice modal, plus encode and json",
    ],
  },
  {
    version: "1.1.0",
    date: "2026-12-19",
    title: "Crypto, media, games & updates",
    changes: [
      "Added /crypto for prices, conversions, balances, tx lookup, fees & QR paylinks",
      "Added /media image search, reverse lookup & live progress downloader",
      "Added /game (Mines, Tic-Tac-Toe, RPS) and /troll (spam & fake Nitro)",
      "Upgraded /osint crawl and Minecraft profile lookup",
      "Added /credit, dynamic /invite, /changelog & update API",
    ],
  },
  {
    version: "1.0.0",
    date: "2026-12-17",
    title: "First release",
    changes: [
      "Works anywhere via user install (DMs, group chats, any server)",
      "Added /util, /fun, /act (anime GIFs), /ai, /osint, /vault & context menus",
      "Local SQLite storage with pooled HTTP client",
      "Colored startup banner and live command log",
    ],
  },
];

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization",
};

function json(data, status = 200) {
  return new Response(JSON.stringify(data, null, 2), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...CORS },
  });
}

function parseSemver(ver) {
  const cleaned = String(ver || "").trim().replace(/^[vV]/, "");
  const parts = cleaned.split(".");
  if (parts.length !== 3 || parts.some((p) => !/^\d+$/.test(p))) {
    throw new Error(`Invalid semver: ${ver}`);
  }
  return parts.map(Number);
}

function bumpSemver(ver, bump = "patch") {
  const [maj, min, pat] = parseSemver(ver);
  const k = String(bump || "patch").trim().toLowerCase();
  if (k === "major") return `${maj + 1}.0.0`;
  if (k === "minor") return `${maj}.${min + 1}.0`;
  if (k === "patch") return `${maj}.${min}.${pat + 1}`;
  throw new Error("bump must be 'patch', 'minor', or 'major'");
}

function compareSemverDesc(a, b) {
  const pa = parseSemver(a.version);
  const pb = parseSemver(b.version);
  for (let i = 0; i < 3; i++) {
    if (pa[i] !== pb[i]) return pb[i] - pa[i];
  }
  return 0;
}

async function loadReleases(env) {
  if (env.RELEASES_KV) {
    const raw = await env.RELEASES_KV.get("releases");
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length > 0) {
        return parsed.sort(compareSemverDesc);
      }
    }
  }
  return [...SEED_RELEASES].sort(compareSemverDesc);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS });
    }

    if ((path === "/" || path === "/api/health") && request.method === "GET") {
      const releases = await loadReleases(env);
      return json({
        ok: true,
        bot: BOT_NAME,
        owner: OWNER_NAME,
        owner_id: OWNER_ID,
        integrity: true,
        fingerprint: FINGERPRINT,
        latest_version: releases[0]?.version || "0.0.0",
        release_count: releases.length,
        storage: env.RELEASES_KV ? "kv" : "static",
      });
    }

    if (path === "/api/version" && request.method === "GET") {
      const releases = await loadReleases(env);
      return releases[0] ? json(releases[0]) : json({ error: "No releases found" }, 404);
    }

    if (path === "/api/changelog" && request.method === "GET") {
      const releases = await loadReleases(env);
      return json({ releases });
    }

    if (path === "/api/releases" && request.method === "POST") {
      if (!env.UPDATE_API_KEY) {
        return json({ error: "UPDATE_API_KEY secret is not configured" }, 403);
      }
      const auth = request.headers.get("Authorization") || "";
      if (auth !== `Bearer ${env.UPDATE_API_KEY}`) {
        return json({ error: "Unauthorized" }, 401);
      }
      if (!env.RELEASES_KV) {
        return json({ error: "RELEASES_KV binding is required for publishing" }, 500);
      }

      let body;
      try {
        body = await request.json();
      } catch {
        return json({ error: "Invalid JSON body" }, 400);
      }

      const rawCl = body.changelog;
      const changes = Array.isArray(rawCl)
        ? rawCl.map((x) => String(x).trim()).filter(Boolean)
        : typeof rawCl === "string"
          ? rawCl
              .split("\n")
              .map((l) => l.trim().replace(/^[-•*]\s*/, ""))
              .filter(Boolean)
          : [];
      if (changes.length === 0) {
        return json({ error: "changelog is required and cannot be empty" }, 400);
      }

      const releases = await loadReleases(env);
      const latest = releases[0]?.version || "1.0.0";
      let nextVersion;
      try {
        nextVersion = bumpSemver(latest, body.bump || "patch");
      } catch (err) {
        return json({ error: err.message }, 400);
      }

      const entry = {
        version: nextVersion,
        date: new Date().toISOString().slice(0, 10),
        title: String(body.title || `Release ${nextVersion}`).trim(),
        changes,
      };
      if (body.files && typeof body.files === "object" && !Array.isArray(body.files)) {
        entry.files = body.files;
      }

      releases.unshift(entry);
      await env.RELEASES_KV.put("releases", JSON.stringify(releases));
      return json(entry, 201);
    }

    return json({ error: "Not found" }, 404);
  },
};
