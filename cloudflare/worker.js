// BortVPN — Bort ID server (Cloudflare Worker + D1)
//
// Routes:
//   POST /register   {username, password}            -> {uuid, server}
//   POST /login      {username, password}            -> {uuid, server}
//   GET  /admin/users  Authorization: Bearer <ADMIN_TOKEN> -> [{username, uuid}]
//
// The "server" block tells the client how to reach the German exit node.
// SS_PASSWORD comes from `wrangler secret put` (printed by
// server/install-de.sh — Shadowsocks 2022 shared server password).
// Passwords: PBKDF2-SHA256, 100k rounds, per-user salt. Treat login
// responses like passwords: they contain the tunnel credential.
//
// Deploy: see ../README.md ("Cloudflare setup"). Put this Worker behind
// auth.bortmc.de. Add a rate-limiting rule on /login in the WAF.

const USERNAME_RE = /^[a-zA-Z0-9_.-]{3,32}$/;

function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function toHex(bytes) {
  return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function hashPassword(password, saltHex) {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw", enc.encode(password), "PBKDF2", false, ["deriveBits"],
  );
  const salt = Uint8Array.from(saltHex.match(/../g).map((h) => parseInt(h, 16)));
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt, iterations: 100000, hash: "SHA-256" },
    key, 256,
  );
  return toHex(new Uint8Array(bits));
}

function serverBlock(env) {
  if (!env.SS_PASSWORD) {
    throw new Error("Server not configured: set SS_PASSWORD secret");
  }
  return {
    host: env.VPN_HOST || "de.bortmc.de",
    port: 443,
    password: env.SS_PASSWORD,
  };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    try {
      if (request.method === "GET" && url.pathname === "/health") {
        return json({ ok: true, app: "BortVPN ID" });
      }

      if (request.method === "GET" && url.pathname === "/admin/users") {
        const token = (request.headers.get("authorization") || "").replace("Bearer ", "");
        if (!env.ADMIN_TOKEN || token !== env.ADMIN_TOKEN) {
          return json({ error: "unauthorized" }, 401);
        }
        const { results } = await env.DB
          .prepare("SELECT username, uuid FROM users ORDER BY created_at")
          .all();
        return json(results);
      }

      if (request.method !== "POST" ||
          !["/register", "/login"].includes(url.pathname)) {
        return json({ error: "not found" }, 404);
      }

      const { username, password } = await request.json().catch(() => ({}));
      if (!USERNAME_RE.test(username || "") || typeof password !== "string" || password.length < 8) {
        return json({ error: "Username: 3-32 chars [a-zA-Z0-9_.-]. Password: 8+ chars." }, 400);
      }

      if (url.pathname === "/register") {
        const salt = toHex(crypto.getRandomValues(new Uint8Array(16)));
        const hash = await hashPassword(password, salt);
        try {
          await env.DB.prepare(
            "INSERT INTO users (username, password_hash, salt, uuid, created_at) VALUES (?, ?, ?, ?, ?)",
          ).bind(username, hash, salt, crypto.randomUUID(), Date.now()).run();
        } catch (e) {
          if (String(e).includes("UNIQUE")) return json({ error: "Username already taken" }, 409);
          throw e;
        }
      } else {
        const row = await env.DB.prepare(
          "SELECT password_hash, salt, uuid FROM users WHERE username = ?",
        ).bind(username).first();
        if (!row) return json({ error: "Wrong username or password" }, 401);
        const hash = await hashPassword(password, row.salt);
        if (hash !== row.password_hash) {
          return json({ error: "Wrong username or password" }, 401);
        }
        var uuid = row.uuid;
      }

      if (url.pathname === "/register") {
        const row = await env.DB.prepare(
          "SELECT uuid FROM users WHERE username = ?",
        ).bind(username).first();
        var uuid = row.uuid;
      }

      return json({ uuid, server: serverBlock(env) });
    } catch (e) {
      return json({ error: String(e.message || e) }, 500);
    }
  },
};
