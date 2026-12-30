// Supabase Edge Function: clouddrive-stats
// Read-only aggregate stats & Shields.io endpoint JSON for NS Cloud Drive.
// Exposes ONLY aggregate integer counts (zero rows, hashes, IPs, or personal data).

import { serve } from "https://deno.land/std@0.177.0/http/server.ts";
import { createClient } from "https://esm.sh/@supabase/supabase-js@2.49.1";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, OPTIONS",
  "Access-Control-Allow-Headers": "content-type, apikey, authorization",
  "Access-Control-Max-Age": "86400",
};

function formatCount(n: number): string {
  if (!Number.isFinite(n) || n < 0) return "0";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1).replace(/\.0$/, "")}k`;
  return String(Math.floor(n));
}

function jsonResponse(body: Record<string, unknown>, status = 200, maxAge = 300): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      ...corsHeaders,
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": status === 200 ? `public, max-age=${maxAge}, s-maxage=${maxAge}` : "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

type StatsRow = {
  total_installs?: number;
  raw_installs?: number;
  excluded_installs?: number;
  returning_installs?: number;
  loyal_installs?: number;
  dau_clean?: number;
  active_7d?: number;
  active_30d?: number;
  returning_7d?: number;
  windows_installs?: number;
  linux_installs?: number;
  android_installs?: number;
  ios_installs?: number;
  unknown_installs?: number;
  binary_downloads_total?: number;
  raw_downloads_total?: number;
  checksum_downloads_total?: number;
  win_zip_downloads?: number;
  win_exe_downloads?: number;
  linux_downloads?: number;
  android_downloads?: number;
  downloads_updated_at?: string | null;
};

serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: corsHeaders });
  }

  if (req.method !== "GET") {
    return jsonResponse({ error: "method_not_allowed" }, 405);
  }

  const supabaseUrl = Deno.env.get("SUPABASE_URL");
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!supabaseUrl || !serviceKey) {
    return jsonResponse({ error: "service_unavailable" }, 503);
  }

  const supabase = createClient(supabaseUrl, serviceKey, {
    db: { schema: "clouddrive" },
    auth: { persistSession: false, autoRefreshToken: false },
  });

  const { data, error } = await supabase.rpc("get_public_stats");
  if (error) {
    console.error("clouddrive-stats rpc error:", error.message);
    return jsonResponse({ error: "server_error" }, 500);
  }

  const row = (Array.isArray(data) ? data[0] : data) as StatsRow | null;

  const totalInstalls = Number(row?.total_installs ?? 0);
  const rawInstalls = Number(row?.raw_installs ?? totalInstalls);
  const excludedInstalls = Number(row?.excluded_installs ?? 0);
  const returningInstalls = Number(row?.returning_installs ?? 0);
  const loyalInstalls = Number(row?.loyal_installs ?? 0);
  const dauClean = Number(row?.dau_clean ?? 0);
  const active7d = Number(row?.active_7d ?? 0);
  const active30d = Number(row?.active_30d ?? 0);
  const returning7d = Number(row?.returning_7d ?? 0);
  const windowsInstalls = Number(row?.windows_installs ?? 0);
  const linuxInstalls = Number(row?.linux_installs ?? 0);
  const androidInstalls = Number(row?.android_installs ?? 0);
  const iosInstalls = Number(row?.ios_installs ?? 0);
  const unknownInstalls = Number(row?.unknown_installs ?? 0);
  const desktopInstalls = windowsInstalls + linuxInstalls;
  const mobileInstalls = androidInstalls + iosInstalls + unknownInstalls;
  const binaryDownloads = Number(row?.binary_downloads_total ?? 0);
  const rawDownloads = Number(row?.raw_downloads_total ?? 0);
  const checksumDownloads = Number(row?.checksum_downloads_total ?? 0);
  const winZipDownloads = Number(row?.win_zip_downloads ?? 0);
  const winExeDownloads = Number(row?.win_exe_downloads ?? 0);
  const linuxDownloads = Number(row?.linux_downloads ?? 0);
  const androidDownloads = Number(row?.android_downloads ?? 0);
  const downloadsUpdatedAt = row?.downloads_updated_at ?? null;

  const url = new URL(req.url);
  const metric = (url.searchParams.get("metric") || "").toLowerCase();

  if (metric === "downloads" || metric === "binary_downloads") {
    return jsonResponse({
      schemaVersion: 1,
      label: "binary downloads",
      message: formatCount(binaryDownloads),
      color: "16a34a",
    });
  }

  if (metric === "downloads_raw") {
    return jsonResponse({
      schemaVersion: 1,
      label: "raw release hits",
      message: formatCount(rawDownloads),
      color: "64748b",
    });
  }

  if (metric === "installs" || metric === "total") {
    return jsonResponse({
      schemaVersion: 1,
      label: "active installs",
      message: formatCount(totalInstalls),
      color: "2563eb",
    });
  }

  if (metric === "returning" || metric === "returning_users") {
    return jsonResponse({
      schemaVersion: 1,
      label: "returning users (2+d)",
      message: formatCount(returningInstalls),
      color: "16a34a",
    });
  }

  if (metric === "loyal") {
    return jsonResponse({
      schemaVersion: 1,
      label: "loyal users (3+d)",
      message: formatCount(loyalInstalls),
      color: "059669",
    });
  }

  if (metric === "dau") {
    return jsonResponse({
      schemaVersion: 1,
      label: "active (24h)",
      message: formatCount(dauClean),
      color: "0284c7",
    });
  }

  if (metric === "active30d" || metric === "active") {
    return jsonResponse({
      schemaVersion: 1,
      label: "active users (30d)",
      message: formatCount(active30d),
      color: "16a34a",
    });
  }

  if (metric === "active7d") {
    return jsonResponse({
      schemaVersion: 1,
      label: "active users (7d)",
      message: formatCount(active7d),
      color: "0ea5e9",
    });
  }

  if (metric === "windows") {
    return jsonResponse({
      schemaVersion: 1,
      label: "windows installs",
      message: formatCount(windowsInstalls),
      color: "0284c7",
    });
  }

  if (metric === "linux") {
    return jsonResponse({
      schemaVersion: 1,
      label: "linux installs",
      message: formatCount(linuxInstalls),
      color: "0d9488",
    });
  }

  if (metric === "android") {
    return jsonResponse({
      schemaVersion: 1,
      label: "android installs",
      message: formatCount(androidInstalls),
      color: "15803d",
    });
  }

  if (metric === "ios") {
    return jsonResponse({
      schemaVersion: 1,
      label: "ios installs",
      message: formatCount(iosInstalls),
      color: "475569",
    });
  }

  return jsonResponse({
    total_installs: totalInstalls,
    raw_installs: rawInstalls,
    excluded_installs: excludedInstalls,
    returning_installs: returningInstalls,
    loyal_installs: loyalInstalls,
    dau_clean: dauClean,
    active_7d: active7d,
    active_30d: active30d,
    returning_7d: returning7d,
    desktop_installs: desktopInstalls,
    mobile_installs: mobileInstalls,
    windows_installs: windowsInstalls,
    linux_installs: linuxInstalls,
    android_installs: androidInstalls,
    ios_installs: iosInstalls,
    unknown_installs: unknownInstalls,
    binary_downloads_total: binaryDownloads,
    raw_downloads_total: rawDownloads,
    checksum_downloads_total: checksumDownloads,
    downloads_breakdown: {
      win_zip: winZipDownloads,
      win_exe: winExeDownloads,
      linux_tar: linuxDownloads,
      android_apk: androidDownloads,
      checksum: checksumDownloads,
    },
    downloads_updated_at: downloadsUpdatedAt,
    formatted: {
      total_installs: formatCount(totalInstalls),
      returning_installs: formatCount(returningInstalls),
      active_7d: formatCount(active7d),
      active_30d: formatCount(active30d),
      binary_downloads_total: formatCount(binaryDownloads),
    },
  });
});
