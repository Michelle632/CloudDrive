// Supabase Edge Function: clouddrive-ping
// Privacy-first anonymous aggregate heartbeat for NS Cloud Drive.
// Accepts ONLY:
//   - hash:     64-char lowercase SHA-256 hash of a random local install UUID
//   - version:  app semantic version string
//   - platform: "windows" | "linux" | "android" | "ios" | "unknown"
//   - channel:  optional "stable" | "beta" | "dev" (defaults to "stable")
// Never stores raw IPs, usernames, emails, hostnames, filenames, or cloud tokens.

import { serve } from "https://deno.land/std@0.177.0/http/server.ts";
import { createClient } from "https://esm.sh/@supabase/supabase-js@2.49.1";

const MAX_BODY_BYTES = 1024;
const HASH_RE = /^[a-f0-9]{64}$/;
const VERSION_RE = /^[0-9A-Za-z._-]{1,24}$/;
const ALLOWED_PLATFORMS = new Set(["windows", "linux", "android", "ios", "unknown"]);
const ALLOWED_CHANNELS = new Set(["stable", "beta", "dev"]);
const CI_UA_RE = /(github-actions|gitlab-ci|circleci|azure-pipelines|travis-ci)/i;

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Access-Control-Allow-Headers": "content-type, apikey, authorization, x-client-info",
  "Access-Control-Max-Age": "86400",
};

function jsonResponse(body: Record<string, unknown>, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      ...corsHeaders,
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

async function sha256Hex(input: string): Promise<string> {
  const data = new TextEncoder().encode(input);
  const digest = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function getClientIp(req: Request): string {
  const cfIp = req.headers.get("cf-connecting-ip");
  if (cfIp) return cfIp.trim();
  const realIp = req.headers.get("x-real-ip");
  if (realIp) return realIp.trim();
  const xff = req.headers.get("x-forwarded-for");
  if (xff) return xff.split(",")[0].trim();
  return "unknown";
}

serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: corsHeaders });
  }

  if (req.method !== "POST") {
    return jsonResponse({ ok: false, error: "method_not_allowed" }, 405);
  }

  const ua = req.headers.get("user-agent") || "";
  if (CI_UA_RE.test(ua)) {
    return jsonResponse({ ok: true, skipped: "ci" }, 200);
  }

  const contentType = (req.headers.get("content-type") || "").toLowerCase();
  if (!contentType.includes("application/json")) {
    return jsonResponse({ ok: false, error: "unsupported_media_type" }, 415);
  }

  const contentLength = Number(req.headers.get("content-length") || "0");
  if (contentLength > MAX_BODY_BYTES) {
    return jsonResponse({ ok: false, error: "payload_too_large" }, 413);
  }

  let rawText = "";
  try {
    rawText = await req.text();
  } catch {
    return jsonResponse({ ok: false, error: "invalid_body" }, 400);
  }

  if (new TextEncoder().encode(rawText).byteLength > MAX_BODY_BYTES) {
    return jsonResponse({ ok: false, error: "payload_too_large" }, 413);
  }

  let payload: Record<string, unknown>;
  try {
    const parsed = JSON.parse(rawText);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return jsonResponse({ ok: false, error: "invalid_json" }, 400);
    }
    payload = parsed as Record<string, unknown>;
  } catch {
    return jsonResponse({ ok: false, error: "invalid_json" }, 400);
  }

  const installHash = typeof payload.hash === "string" ? payload.hash.trim().toLowerCase() : "";
  if (!HASH_RE.test(installHash)) {
    return jsonResponse({ ok: false, error: "invalid_hash" }, 400);
  }

  const rawVersion = typeof payload.version === "string" ? payload.version.trim() : "unknown";
  const version = VERSION_RE.test(rawVersion) ? rawVersion : "unknown";

  const rawPlatform = typeof payload.platform === "string" ? payload.platform.trim().toLowerCase() : "unknown";
  const platform = ALLOWED_PLATFORMS.has(rawPlatform) ? rawPlatform : "unknown";

  const rawChannel = typeof payload.channel === "string" ? payload.channel.trim().toLowerCase() : "stable";
  const channel = ALLOWED_CHANNELS.has(rawChannel) ? rawChannel : "stable";

  const supabaseUrl = Deno.env.get("SUPABASE_URL");
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!supabaseUrl || !serviceKey) {
    return jsonResponse({ ok: false, error: "service_unavailable" }, 503);
  }

  // Day-rotated one-way IP bucket hash strictly for abuse rate limiting & burst detection (raw IP never stored).
  const dayBucket = new Date().toISOString().slice(0, 10);
  const ipHash = await sha256Hex(`nscd-rl:${dayBucket}:${getClientIp(req)}`);

  const supabase = createClient(supabaseUrl, serviceKey, {
    db: { schema: "clouddrive" },
    auth: { persistSession: false, autoRefreshToken: false },
  });

  const { data, error } = await supabase.rpc("record_ping", {
    p_install_hash: installHash,
    p_version: version,
    p_platform: platform,
    p_ip_hash: ipHash,
    p_channel: channel,
  });

  if (error) {
    console.error("clouddrive-ping rpc error:", error.message);
    return jsonResponse({ ok: false, error: "server_error" }, 500);
  }

  const result = (data && typeof data === "object" ? data : {}) as Record<string, unknown>;
  if (result.limited === true) {
    return jsonResponse({ ok: false, error: "rate_limited" }, 429);
  }

  if (result.ok !== true) {
    return jsonResponse({ ok: false, error: "rejected" }, 400);
  }

  return jsonResponse({ ok: true }, 200);
});
