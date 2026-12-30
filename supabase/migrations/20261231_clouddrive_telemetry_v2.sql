-- NS Cloud Drive Telemetry v2 Migration
-- Isolated schema: clouddrive (RLS enabled, service_role only, zero PII)
-- Date: 2026-12-31
-- Purpose:
--   1. Support android/ios platforms natively alongside windows/linux/unknown
--   2. Track distinct UTC active_days (fixes same-day restart double-counting)
--   3. Quarantine burst/test rows with is_excluded + exclude_reason (never delete history)
--   4. Add install_daily_seen for accurate DAU/WAU/MAU & retention
--   5. Add release_download_snapshots + release_downloads_latest (binary-only downloads excl. .sha256)
--   6. Add daily_rollups + prune_telemetry_tables() + get_detailed_report()

BEGIN;

-- 1. Upgrade clouddrive.installs
ALTER TABLE clouddrive.installs
  DROP CONSTRAINT IF EXISTS installs_platform_check;

ALTER TABLE clouddrive.installs
  ADD CONSTRAINT installs_platform_check
  CHECK (platform = ANY (ARRAY['windows'::text, 'linux'::text, 'android'::text, 'ios'::text, 'unknown'::text]));

ALTER TABLE clouddrive.installs
  ADD COLUMN IF NOT EXISTS active_days INTEGER NOT NULL DEFAULT 1,
  ADD COLUMN IF NOT EXISTS last_active_day DATE NOT NULL DEFAULT ((now() AT TIME ZONE 'UTC')::date),
  ADD COLUMN IF NOT EXISTS is_excluded BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS exclude_reason TEXT,
  ADD COLUMN IF NOT EXISTS channel TEXT NOT NULL DEFAULT 'stable';

ALTER TABLE clouddrive.installs
  DROP CONSTRAINT IF EXISTS installs_active_days_check;
ALTER TABLE clouddrive.installs
  ADD CONSTRAINT installs_active_days_check CHECK (active_days >= 1);

ALTER TABLE clouddrive.installs
  DROP CONSTRAINT IF EXISTS installs_channel_check;
ALTER TABLE clouddrive.installs
  ADD CONSTRAINT installs_channel_check CHECK (channel = ANY (ARRAY['stable'::text, 'beta'::text, 'dev'::text]));

CREATE INDEX IF NOT EXISTS idx_installs_clean_last_seen
  ON clouddrive.installs (last_seen_at DESC)
  WHERE is_excluded = false;

CREATE INDEX IF NOT EXISTS idx_installs_platform_clean
  ON clouddrive.installs (platform)
  WHERE is_excluded = false;

-- Conservative backfill of last_active_day & distinct-day active_days
UPDATE clouddrive.installs
SET
  last_active_day = (last_seen_at AT TIME ZONE 'UTC')::date,
  active_days = GREATEST(
    1,
    LEAST(
      ping_count::integer,
      ((last_seen_at AT TIME ZONE 'UTC')::date - (first_seen_at AT TIME ZONE 'UTC')::date) + 1
    )
  );

-- Quarantine the 8 verified burst/test rows (preserving raw audit trail)
-- Group A: 3 dead mobile dev/test reinstalls on 2026-12-24 (same IP hash, single ping, v2.2.0/2.2.1)
UPDATE clouddrive.installs
SET is_excluded = true,
    exclude_reason = 'dev_test_reinstall_20261224'
WHERE left(install_hash, 12) IN ('101c84ed3068', '99d55ead692d', '8c311d1d7d3b')
  AND platform = 'unknown'
  AND ping_count = 1
  AND first_seen_at >= '2026-12-24 14:50:00+00'
  AND first_seen_at <= '2026-12-24 15:25:00+00';

-- Group B: 5 windows 2.2.12 rows in 2m37s on 2026-12-29 13:47-13:50 UTC (4 same IP hash + 1 adjacent)
UPDATE clouddrive.installs
SET is_excluded = true,
    exclude_reason = 'burst_same_session_20261229'
WHERE left(install_hash, 12) IN ('00de254cea40', 'e80b702aa2d6', '79d09fdf277e', '8ae63c00b228', 'b0a93b9ff591')
  AND platform = 'windows'
  AND app_version = '2.2.12'
  AND ping_count = 1
  AND first_seen_at >= '2026-12-29 13:45:00+00'
  AND first_seen_at <= '2026-12-29 13:55:00+00';

-- 2. Distinct daily seen log (true DAU/WAU/MAU & retention; zero PII)
CREATE TABLE IF NOT EXISTS clouddrive.install_daily_seen (
  day_utc DATE NOT NULL,
  install_hash TEXT NOT NULL REFERENCES clouddrive.installs(install_hash) ON DELETE CASCADE,
  platform TEXT NOT NULL CHECK (platform = ANY (ARRAY['windows'::text, 'linux'::text, 'android'::text, 'ios'::text, 'unknown'::text])),
  app_version TEXT NOT NULL,
  PRIMARY KEY (day_utc, install_hash)
);

CREATE INDEX IF NOT EXISTS idx_install_daily_seen_hash_day
  ON clouddrive.install_daily_seen (install_hash, day_utc DESC);

ALTER TABLE clouddrive.install_daily_seen ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE clouddrive.install_daily_seen FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE clouddrive.install_daily_seen TO service_role;

-- Backfill first and last UTC days for existing installs
INSERT INTO clouddrive.install_daily_seen (day_utc, install_hash, platform, app_version)
SELECT (first_seen_at AT TIME ZONE 'UTC')::date, install_hash, platform, app_version
FROM clouddrive.installs
ON CONFLICT (day_utc, install_hash) DO NOTHING;

INSERT INTO clouddrive.install_daily_seen (day_utc, install_hash, platform, app_version)
SELECT (last_seen_at AT TIME ZONE 'UTC')::date, install_hash, platform, app_version
FROM clouddrive.installs
ON CONFLICT (day_utc, install_hash) DO NOTHING;

-- 3. GitHub Releases download snapshot history
CREATE TABLE IF NOT EXISTS clouddrive.release_download_snapshots (
  captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  tag_name TEXT NOT NULL,
  asset_name TEXT NOT NULL,
  asset_kind TEXT NOT NULL CHECK (asset_kind = ANY (ARRAY['win_zip'::text, 'win_exe'::text, 'linux_tar'::text, 'android_apk'::text, 'checksum'::text, 'other'::text])),
  download_count BIGINT NOT NULL CHECK (download_count >= 0),
  PRIMARY KEY (captured_at, tag_name, asset_name)
);

CREATE INDEX IF NOT EXISTS idx_rel_dl_snap_kind_time
  ON clouddrive.release_download_snapshots (asset_kind, captured_at DESC);

ALTER TABLE clouddrive.release_download_snapshots ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE clouddrive.release_download_snapshots FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE clouddrive.release_download_snapshots TO service_role;

-- 4. Single-row fast cache of latest release download counts
CREATE TABLE IF NOT EXISTS clouddrive.release_downloads_latest (
  id SMALLINT PRIMARY KEY CHECK (id = 1),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  releases_count INTEGER NOT NULL DEFAULT 0,
  raw_downloads_total BIGINT NOT NULL DEFAULT 0,
  binary_downloads_total BIGINT NOT NULL DEFAULT 0,
  checksum_downloads_total BIGINT NOT NULL DEFAULT 0,
  win_zip_downloads BIGINT NOT NULL DEFAULT 0,
  win_exe_downloads BIGINT NOT NULL DEFAULT 0,
  linux_downloads BIGINT NOT NULL DEFAULT 0,
  android_downloads BIGINT NOT NULL DEFAULT 0,
  other_downloads BIGINT NOT NULL DEFAULT 0
);

ALTER TABLE clouddrive.release_downloads_latest ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE clouddrive.release_downloads_latest FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE clouddrive.release_downloads_latest TO service_role;

-- 5. Daily rollups for historical charts & trend deltas
CREATE TABLE IF NOT EXISTS clouddrive.daily_rollups (
  day_utc DATE PRIMARY KEY,
  dau_clean INTEGER NOT NULL DEFAULT 0,
  dau_returning INTEGER NOT NULL DEFAULT 0,
  new_installs_clean INTEGER NOT NULL DEFAULT 0,
  excluded_burst_rows INTEGER NOT NULL DEFAULT 0,
  win_active INTEGER NOT NULL DEFAULT 0,
  linux_active INTEGER NOT NULL DEFAULT 0,
  android_active INTEGER NOT NULL DEFAULT 0,
  ios_active INTEGER NOT NULL DEFAULT 0,
  binary_downloads_total BIGINT,
  binary_downloads_delta BIGINT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE clouddrive.daily_rollups ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE clouddrive.daily_rollups FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE clouddrive.daily_rollups TO service_role;

-- 6. Upgrade record_ping (drop old 4-arg signature to prevent PostgREST overload ambiguity)
DROP FUNCTION IF EXISTS clouddrive.record_ping(text, text, text, text);

CREATE OR REPLACE FUNCTION clouddrive.record_ping(
  p_install_hash text,
  p_version text,
  p_platform text,
  p_ip_hash text,
  p_channel text DEFAULT 'stable'
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'clouddrive', 'pg_temp'
AS $function$
DECLARE
  v_now TIMESTAMPTZ := now();
  v_today_utc DATE := (v_now AT TIME ZONE 'UTC')::date;
  v_exists BOOLEAN;
  v_safe_version TEXT;
  v_safe_platform TEXT;
  v_safe_channel TEXT;
  v_new_last_hour BIGINT;
  v_burst_ok BOOLEAN;
  v_is_excluded BOOLEAN := false;
  v_exclude_reason TEXT := NULL;
BEGIN
  IF p_install_hash IS NULL OR p_install_hash !~ '^[a-f0-9]{64}$' THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'invalid_hash');
  END IF;

  IF p_ip_hash IS NULL OR p_ip_hash !~ '^[a-f0-9]{64}$' THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'invalid_client');
  END IF;

  v_safe_version := CASE
    WHEN p_version IS NOT NULL AND p_version ~ '^[0-9A-Za-z._-]{1,24}$' THEN p_version
    ELSE 'unknown'
  END;

  v_safe_platform := CASE
    WHEN p_platform IN ('windows', 'linux', 'android', 'ios', 'unknown') THEN p_platform
    ELSE 'unknown'
  END;

  v_safe_channel := CASE
    WHEN p_channel IN ('stable', 'beta', 'dev') THEN p_channel
    ELSE 'stable'
  END;

  -- Layer 1: Per-IP-hash sliding limits (raw IP is never stored).
  IF NOT clouddrive._bump_limit('ipm:' || p_ip_hash, 60, 10) THEN
    RETURN jsonb_build_object('ok', false, 'limited', true, 'reason', 'ip_minute');
  END IF;

  IF NOT clouddrive._bump_limit('iph:' || p_ip_hash, 3600, 60) THEN
    RETURN jsonb_build_object('ok', false, 'limited', true, 'reason', 'ip_hour');
  END IF;

  SELECT EXISTS (
    SELECT 1 FROM clouddrive.installs WHERE install_hash = p_install_hash
  ) INTO v_exists;

  IF NOT v_exists THEN
    -- Layer 2: Anti row-explosion caps (10 new installs/day per IP hash, 500/hour globally).
    IF NOT clouddrive._bump_limit('newi:' || p_ip_hash, 86400, 10) THEN
      RETURN jsonb_build_object('ok', false, 'limited', true, 'reason', 'new_install_ip_day');
    END IF;

    -- Auto-quarantine burst installs (>= 3 brand-new installs from same IP hash in 10 min).
    -- Real multi-PC users on shared NAT are automatically un-excluded on their 2nd distinct UTC day.
    v_burst_ok := clouddrive._bump_limit('newi10m:' || p_ip_hash, 600, 2);
    IF NOT v_burst_ok THEN
      v_is_excluded := true;
      v_exclude_reason := 'auto_burst_ip_10m';
    END IF;

    SELECT COUNT(*) INTO v_new_last_hour
    FROM clouddrive.installs
    WHERE first_seen_at >= v_now - interval '1 hour';

    IF v_new_last_hour >= 500 THEN
      RETURN jsonb_build_object('ok', false, 'limited', true, 'reason', 'global_new_hour');
    END IF;

    INSERT INTO clouddrive.installs (
      install_hash, platform, app_version, channel,
      first_seen_at, last_seen_at, ping_count,
      active_days, last_active_day, is_excluded, exclude_reason
    )
    VALUES (
      p_install_hash, v_safe_platform, v_safe_version, v_safe_channel,
      v_now, v_now, 1,
      1, v_today_utc, v_is_excluded, v_exclude_reason
    )
    ON CONFLICT (install_hash) DO UPDATE
      SET platform = CASE
            WHEN EXCLUDED.platform = 'unknown' AND clouddrive.installs.platform IN ('android', 'ios', 'windows', 'linux')
              THEN clouddrive.installs.platform
            ELSE EXCLUDED.platform
          END,
          app_version = EXCLUDED.app_version,
          channel = EXCLUDED.channel,
          last_seen_at = v_now;
  ELSE
    UPDATE clouddrive.installs
    SET platform = CASE
          WHEN v_safe_platform = 'unknown' AND platform IN ('android', 'ios', 'windows', 'linux')
            THEN platform
          ELSE v_safe_platform
        END,
        app_version = v_safe_version,
        channel = v_safe_channel,
        ping_count = CASE
          WHEN last_seen_at <= v_now - interval '1 hour' THEN ping_count + 1
          ELSE ping_count
        END,
        active_days = CASE
          WHEN last_active_day < v_today_utc THEN active_days + 1
          ELSE active_days
        END,
        is_excluded = CASE
          WHEN last_active_day < v_today_utc AND exclude_reason = 'auto_burst_ip_10m' THEN false
          ELSE is_excluded
        END,
        exclude_reason = CASE
          WHEN last_active_day < v_today_utc AND exclude_reason = 'auto_burst_ip_10m' THEN NULL
          ELSE exclude_reason
        END,
        last_active_day = GREATEST(last_active_day, v_today_utc),
        last_seen_at = v_now
    WHERE install_hash = p_install_hash;
  END IF;

  INSERT INTO clouddrive.install_daily_seen (day_utc, install_hash, platform, app_version)
  VALUES (v_today_utc, p_install_hash, v_safe_platform, v_safe_version)
  ON CONFLICT (day_utc, install_hash) DO UPDATE
    SET platform = CASE
          WHEN EXCLUDED.platform = 'unknown' AND clouddrive.install_daily_seen.platform IN ('android', 'ios', 'windows', 'linux')
            THEN clouddrive.install_daily_seen.platform
          ELSE EXCLUDED.platform
        END,
        app_version = EXCLUDED.app_version;

  RETURN jsonb_build_object('ok', true, 'quarantined', v_is_excluded);
END;
$function$;

-- 7. Upgrade get_public_stats (drop old signature because return columns expanded)
DROP FUNCTION IF EXISTS clouddrive.get_public_stats();

CREATE OR REPLACE FUNCTION clouddrive.get_public_stats()
RETURNS TABLE (
  total_installs bigint,
  raw_installs bigint,
  excluded_installs bigint,
  returning_installs bigint,
  loyal_installs bigint,
  dau_clean bigint,
  active_7d bigint,
  active_30d bigint,
  returning_7d bigint,
  windows_installs bigint,
  linux_installs bigint,
  android_installs bigint,
  ios_installs bigint,
  unknown_installs bigint,
  binary_downloads_total bigint,
  raw_downloads_total bigint,
  checksum_downloads_total bigint,
  win_zip_downloads bigint,
  win_exe_downloads bigint,
  linux_downloads bigint,
  android_downloads bigint,
  downloads_updated_at timestamptz
)
LANGUAGE sql
STABLE SECURITY DEFINER
SET search_path TO 'clouddrive', 'pg_temp'
AS $function$
  SELECT
    COUNT(*) FILTER (WHERE NOT i.is_excluded)::BIGINT AS total_installs,
    COUNT(*)::BIGINT AS raw_installs,
    COUNT(*) FILTER (WHERE i.is_excluded)::BIGINT AS excluded_installs,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.active_days >= 2)::BIGINT AS returning_installs,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.active_days >= 3)::BIGINT AS loyal_installs,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.last_seen_at >= now() - interval '24 hours')::BIGINT AS dau_clean,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.last_seen_at >= now() - interval '7 days')::BIGINT AS active_7d,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.last_seen_at >= now() - interval '30 days')::BIGINT AS active_30d,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.last_seen_at >= now() - interval '7 days' AND i.active_days >= 2)::BIGINT AS returning_7d,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.platform = 'windows')::BIGINT AS windows_installs,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.platform = 'linux')::BIGINT AS linux_installs,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.platform = 'android')::BIGINT AS android_installs,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.platform = 'ios')::BIGINT AS ios_installs,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.platform = 'unknown')::BIGINT AS unknown_installs,
    COALESCE(d.binary_downloads_total, 0)::BIGINT AS binary_downloads_total,
    COALESCE(d.raw_downloads_total, 0)::BIGINT AS raw_downloads_total,
    COALESCE(d.checksum_downloads_total, 0)::BIGINT AS checksum_downloads_total,
    COALESCE(d.win_zip_downloads, 0)::BIGINT AS win_zip_downloads,
    COALESCE(d.win_exe_downloads, 0)::BIGINT AS win_exe_downloads,
    COALESCE(d.linux_downloads, 0)::BIGINT AS linux_downloads,
    COALESCE(d.android_downloads, 0)::BIGINT AS android_downloads,
    d.updated_at AS downloads_updated_at
  FROM clouddrive.installs i
  LEFT JOIN clouddrive.release_downloads_latest d ON d.id = 1
  GROUP BY
    d.binary_downloads_total,
    d.raw_downloads_total,
    d.checksum_downloads_total,
    d.win_zip_downloads,
    d.win_exe_downloads,
    d.linux_downloads,
    d.android_downloads,
    d.updated_at;
$function$;

-- 8. Daily rollup & retention maintenance RPCs
CREATE OR REPLACE FUNCTION clouddrive.refresh_daily_rollup(
  p_day DATE DEFAULT ((now() AT TIME ZONE 'UTC')::date)
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'clouddrive', 'pg_temp'
AS $function$
DECLARE
  v_dau_clean INTEGER;
  v_dau_returning INTEGER;
  v_new_clean INTEGER;
  v_excl INTEGER;
  v_win INTEGER;
  v_lin INTEGER;
  v_and INTEGER;
  v_ios INTEGER;
  v_dl_tot BIGINT;
  v_prev_dl BIGINT;
BEGIN
  SELECT
    COUNT(*) FILTER (WHERE NOT i.is_excluded)::INTEGER,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND i.active_days >= 2)::INTEGER,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND s.platform = 'windows')::INTEGER,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND s.platform = 'linux')::INTEGER,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND s.platform = 'android')::INTEGER,
    COUNT(*) FILTER (WHERE NOT i.is_excluded AND s.platform = 'ios')::INTEGER
  INTO v_dau_clean, v_dau_returning, v_win, v_lin, v_and, v_ios
  FROM clouddrive.install_daily_seen s
  JOIN clouddrive.installs i ON i.install_hash = s.install_hash
  WHERE s.day_utc = p_day;

  SELECT
    COUNT(*) FILTER (WHERE NOT is_excluded)::INTEGER,
    COUNT(*) FILTER (WHERE is_excluded)::INTEGER
  INTO v_new_clean, v_excl
  FROM clouddrive.installs
  WHERE (first_seen_at AT TIME ZONE 'UTC')::date = p_day;

  SELECT binary_downloads_total INTO v_dl_tot
  FROM clouddrive.release_downloads_latest
  WHERE id = 1;

  SELECT binary_downloads_total INTO v_prev_dl
  FROM clouddrive.daily_rollups
  WHERE day_utc < p_day AND binary_downloads_total IS NOT NULL
  ORDER BY day_utc DESC
  LIMIT 1;

  INSERT INTO clouddrive.daily_rollups (
    day_utc, dau_clean, dau_returning, new_installs_clean, excluded_burst_rows,
    win_active, linux_active, android_active, ios_active,
    binary_downloads_total, binary_downloads_delta, updated_at
  )
  VALUES (
    p_day, v_dau_clean, v_dau_returning, v_new_clean, v_excl,
    v_win, v_lin, v_and, v_ios,
    v_dl_tot,
    CASE WHEN v_dl_tot IS NOT NULL AND v_prev_dl IS NOT NULL THEN GREATEST(0, v_dl_tot - v_prev_dl) ELSE NULL END,
    now()
  )
  ON CONFLICT (day_utc) DO UPDATE SET
    dau_clean = EXCLUDED.dau_clean,
    dau_returning = EXCLUDED.dau_returning,
    new_installs_clean = EXCLUDED.new_installs_clean,
    excluded_burst_rows = EXCLUDED.excluded_burst_rows,
    win_active = EXCLUDED.win_active,
    linux_active = EXCLUDED.linux_active,
    android_active = EXCLUDED.android_active,
    ios_active = EXCLUDED.ios_active,
    binary_downloads_total = COALESCE(EXCLUDED.binary_downloads_total, clouddrive.daily_rollups.binary_downloads_total),
    binary_downloads_delta = COALESCE(EXCLUDED.binary_downloads_delta, clouddrive.daily_rollups.binary_downloads_delta),
    updated_at = now();
END;
$function$;

CREATE OR REPLACE FUNCTION clouddrive.prune_telemetry_tables()
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'clouddrive', 'pg_temp'
AS $function$
DECLARE
  v_rl BIGINT;
  v_seen BIGINT;
  v_snaps BIGINT;
BEGIN
  PERFORM clouddrive.refresh_daily_rollup(((now() AT TIME ZONE 'UTC')::date) - 1);
  PERFORM clouddrive.refresh_daily_rollup((now() AT TIME ZONE 'UTC')::date);

  SELECT clouddrive.prune_rate_limits() INTO v_rl;

  DELETE FROM clouddrive.install_daily_seen
  WHERE day_utc < ((now() AT TIME ZONE 'UTC')::date) - 90;
  GET DIAGNOSTICS v_seen = ROW_COUNT;

  -- Keep full hourly snapshots for 14 days; keep 1 latest snapshot/day beyond 14 days.
  WITH ranked AS (
    SELECT DISTINCT ON ((captured_at AT TIME ZONE 'UTC')::date) captured_at
    FROM clouddrive.release_download_snapshots
    WHERE captured_at < now() - interval '14 days'
    ORDER BY (captured_at AT TIME ZONE 'UTC')::date, captured_at DESC
  )
  DELETE FROM clouddrive.release_download_snapshots s
  WHERE s.captured_at < now() - interval '14 days'
    AND s.captured_at NOT IN (SELECT captured_at FROM ranked);
  GET DIAGNOSTICS v_snaps = ROW_COUNT;

  RETURN jsonb_build_object(
    'rate_limits_deleted', v_rl,
    'daily_seen_deleted', v_seen,
    'snapshots_deleted', v_snaps
  );
END;
$function$;

-- 9. Detailed aggregate report for CLI/admin script (service_role only; zero raw hashes/IPs)
CREATE OR REPLACE FUNCTION clouddrive.get_detailed_report()
RETURNS jsonb
LANGUAGE sql
STABLE SECURITY DEFINER
SET search_path TO 'clouddrive', 'pg_temp'
AS $function$
  SELECT jsonb_build_object(
    'generated_at', now(),
    'summary', (SELECT to_jsonb(s) FROM clouddrive.get_public_stats() s),
    'versions', COALESCE((
      SELECT jsonb_agg(v ORDER BY v.cnt DESC, v.app_version DESC)
      FROM (
        SELECT
          platform,
          app_version,
          COUNT(*)::bigint AS cnt,
          COUNT(*) FILTER (WHERE active_days >= 2)::bigint AS returning_cnt
        FROM clouddrive.installs
        WHERE NOT is_excluded
        GROUP BY platform, app_version
      ) v
    ), '[]'::jsonb),
    'excluded_reasons', COALESCE((
      SELECT jsonb_agg(e ORDER BY e.cnt DESC)
      FROM (
        SELECT COALESCE(exclude_reason, 'unspecified') AS reason, COUNT(*)::bigint AS cnt
        FROM clouddrive.installs
        WHERE is_excluded
        GROUP BY exclude_reason
      ) e
    ), '[]'::jsonb),
    'daily_series', COALESCE((
      SELECT jsonb_agg(r ORDER BY r.day_utc DESC)
      FROM (
        SELECT * FROM clouddrive.daily_rollups
        ORDER BY day_utc DESC
        LIMIT 14
      ) r
    ), '[]'::jsonb),
    'latest_releases', COALESCE((
      SELECT jsonb_agg(rel ORDER BY rel.binary_dl DESC, rel.tag_name DESC)
      FROM (
        SELECT
          tag_name,
          SUM(download_count) FILTER (WHERE asset_kind <> 'checksum')::bigint AS binary_dl,
          SUM(download_count) FILTER (WHERE asset_kind = 'win_zip')::bigint AS win_zip,
          SUM(download_count) FILTER (WHERE asset_kind = 'win_exe')::bigint AS win_exe,
          SUM(download_count) FILTER (WHERE asset_kind = 'linux_tar')::bigint AS linux_tar,
          SUM(download_count) FILTER (WHERE asset_kind = 'android_apk')::bigint AS android_apk,
          SUM(download_count) FILTER (WHERE asset_kind = 'checksum')::bigint AS checksum_dl
        FROM clouddrive.release_download_snapshots
        WHERE captured_at = (SELECT MAX(captured_at) FROM clouddrive.release_download_snapshots)
        GROUP BY tag_name
      ) rel
    ), '[]'::jsonb)
  );
$function$;

-- 10. Strict privilege lock-down (service_role only)
REVOKE ALL ON FUNCTION clouddrive.record_ping(text, text, text, text, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION clouddrive.get_public_stats() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION clouddrive.refresh_daily_rollup(date) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION clouddrive.prune_telemetry_tables() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION clouddrive.get_detailed_report() FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION clouddrive.record_ping(text, text, text, text, text) TO service_role;
GRANT EXECUTE ON FUNCTION clouddrive.get_public_stats() TO service_role;
GRANT EXECUTE ON FUNCTION clouddrive.refresh_daily_rollup(date) TO service_role;
GRANT EXECUTE ON FUNCTION clouddrive.prune_telemetry_tables() TO service_role;
GRANT EXECUTE ON FUNCTION clouddrive.get_detailed_report() TO service_role;

-- Backfill rollups for the past 14 UTC days
SELECT clouddrive.refresh_daily_rollup(d::date)
FROM generate_series(((now() AT TIME ZONE 'UTC')::date) - 13, (now() AT TIME ZONE 'UTC')::date, interval '1 day') d;

COMMIT;
