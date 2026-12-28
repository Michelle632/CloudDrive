import { redactSensitiveText } from './securityHardening';

export const GITHUB_ISSUES_NEW_URL = 'https://github.com/naborajs/CloudDrive/issues/new';
export const BUG_REPORT_TEMPLATE = 'bug_report.yml';
export const MAX_ISSUE_URL_LENGTH = 6000;

export const BUG_REPORT_CATEGORIES = [
  'Connection / Pairing',
  'Upload / Download / Transfers',
  'Drive Mount / Explorer / Files',
  'Cloud Provider (GDrive / TeraBox / VPS / Proton / MEGA / S3)',
  'UI / Theme / Animation',
  'Updater / Installer',
  'Cache / Performance / RAM',
  'Other',
] as const;

export type BugReportCategory = (typeof BUG_REPORT_CATEGORIES)[number];

export interface MobileDiagnosticSnapshot {
  appVersion: string;
  osName: string;
  osVersion: string;
  themeFamily: string;
  themeMode: string;
  pairedPcCount: number;
  onlinePcCount: number;
  remoteDriveCount: number;
  syncedCloudCount: number;
  telemetryEnabled: boolean;
  notificationsEnabled: boolean;
  batteryExempt: boolean;
  securityChecksOk: boolean | null;
  pcCanaryActive: boolean;
}

export interface BugReportInput {
  platform: 'Android Mobile' | 'Mobile Web / PWA' | 'Windows Desktop' | 'Linux Desktop';
  appVersion: string;
  category: BugReportCategory;
  title?: string;
  summary: string;
  steps?: string;
  includeDiagnostics?: boolean;
  diagnostics?: MobileDiagnosticSnapshot;
}

function scrubLine(line: string): string {
  const preScrubbed = String(line)
    .replace(/-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/gi, '[REDACTED_PRIVATE_KEY]')
    .replace(/-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----/gi, '[REDACTED_PRIVATE_KEY]')
    .replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, 'Bearer [REDACTED]')
    .replace(/nscd_(?:dev|canary)_[A-Za-z0-9_-]+/gi, '[REDACTED_TOKEN]')
    .replace(/NSCD_HONEY_API_[A-Za-z0-9_-]+/gi, '[REDACTED_KEY]')
    .replace(/("?(?:token|password|cookie|ndus|bduss|secret|client_secret|access_token|refresh_token|authorization|jsToken|js_token)"?\s*[:=]\s*)"?[^",\s}]+"?/gi, '$1"[REDACTED]"')
    .replace(/\bya29\.[A-Za-z0-9_.-]+/g, 'ya29.[REDACTED]')
    .replace(/\b1\/\/[A-Za-z0-9_.-]+/g, '1//[REDACTED]')
    .replace(/\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}/g, '[REDACTED_JWT]')
    .replace(/\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{16,}/g, '[REDACTED_GH_TOKEN]')
    .replace(/\bgithub_pat_[A-Za-z0-9_]{16,}/g, '[REDACTED_GH_TOKEN]')
    .replace(/\bAIza[0-9A-Za-z_-]{25,}/g, '[REDACTED_API_KEY]')
    .replace(/\bsk-[A-Za-z0-9_-]{16,}/g, '[REDACTED_KEY]')
    .replace(/\b(?:ndus|BDUSS)=[^\s;&"']+/gi, '[REDACTED_COOKIE]')
    .replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, '[REDACTED_EMAIL]')
    .replace(/\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b/g, '[REDACTED_IP]')
    .replace(/[A-Za-z]:[\\/]Users[\\/][^\\/\s]+/gi, '[USER_PATH]')
    .replace(/\/(?:home|Users)\/[^/\s]+/g, '[USER_PATH]');
  return redactSensitiveText(preScrubbed);
}

export function sanitizeIssueText(raw: string | undefined, maxLen = 1200): string {
  if (!raw) return '';
  const withoutPemBlocks = String(raw).replace(
    /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/gi,
    '[REDACTED_PRIVATE_KEY]'
  );
  const cleaned = withoutPemBlocks
    .split(/\r?\n/)
    .map((line) => scrubLine(line))
    .join('\n')
    .trim();
  if (cleaned.length <= maxLen) return cleaned;
  return `${cleaned.slice(0, Math.max(0, maxLen - 3)).trimEnd()}...`;
}

export function formatMobileDiagnostics(snapshot: MobileDiagnosticSnapshot): string {
  const lines = [
    `App Version: ${sanitizeIssueText(snapshot.appVersion, 40)}`,
    `OS: ${sanitizeIssueText(snapshot.osName, 40)} ${sanitizeIssueText(snapshot.osVersion, 40)}`.trim(),
    `Theme: ${sanitizeIssueText(snapshot.themeFamily, 40)} (${sanitizeIssueText(snapshot.themeMode, 20)})`,
    `Paired PCs: ${Math.max(0, Math.trunc(snapshot.pairedPcCount))} (${Math.max(0, Math.trunc(snapshot.onlinePcCount))} online)`,
    `Mounted/Remote Drives: ${Math.max(0, Math.trunc(snapshot.remoteDriveCount))}`,
    `Direct Synced Clouds: ${Math.max(0, Math.trunc(snapshot.syncedCloudCount))}`,
    `Anonymous Telemetry: ${snapshot.telemetryEnabled ? 'on' : 'off'}`,
    `Notifications: ${snapshot.notificationsEnabled ? 'on' : 'off'}`,
    `Battery Unrestricted: ${snapshot.batteryExempt ? 'yes' : 'no'}`,
    `Client Security Checks: ${snapshot.securityChecksOk === null ? 'pending' : snapshot.securityChecksOk ? 'ok' : 'warn'}`,
    `PC Canary Tripwire: ${snapshot.pcCanaryActive ? 'live' : 'unavailable'}`,
  ];
  return sanitizeIssueText(lines.join('\n'), 1000);
}

function encodeQuery(params: Record<string, string>): string {
  return Object.entries(params)
    .filter(([, v]) => v.length > 0)
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
    .join('&');
}

/**
 * Builds a pre-filled GitHub Issue URL targeting `.github/ISSUE_TEMPLATE/bug_report.yml`.
 * Every text field is scrubbed to strip tokens, cookies, emails, IPs, and user paths,
 * and the final URL is capped under MAX_ISSUE_URL_LENGTH for reliable browser handoff.
 */
export function buildGitHubIssueUrl(input: BugReportInput): string {
  const rawTitle = (input.title && input.title.trim()) || input.summary.trim().split(/\r?\n/)[0] || 'Issue report';
  const cleanTitle = sanitizeIssueText(rawTitle.replace(/^\[BUG\]\s*/i, ''), 90);
  const title = `[BUG] ${cleanTitle || 'Issue report'}`;
  const version = sanitizeIssueText(input.appVersion || 'unknown', 40);
  let summary = sanitizeIssueText(input.summary, 1200);
  let steps = sanitizeIssueText(input.steps, 900);
  let diagnostics =
    input.includeDiagnostics !== false && input.diagnostics
      ? formatMobileDiagnostics(input.diagnostics)
      : '';

  const build = () => {
    const params: Record<string, string> = {
      template: BUG_REPORT_TEMPLATE,
      title,
      platform: input.platform,
      version,
      category: input.category,
      summary,
      steps,
      diagnostics,
    };
    return `${GITHUB_ISSUES_NEW_URL}?${encodeQuery(params)}`;
  };

  let url = build();
  // Loop truncation so heavy percent-encoding (e.g. CJK / emojis / newlines) never exceeds the URL cap.
  let guard = 0;
  while (url.length > MAX_ISSUE_URL_LENGTH && guard < 24) {
    guard++;
    if (diagnostics.length > 0) {
      diagnostics = diagnostics.length <= 80 ? '' : `${diagnostics.slice(0, Math.floor(diagnostics.length / 2)).trimEnd()}...`;
    } else if (steps.length > 0) {
      steps = steps.length <= 60 ? '' : `${steps.slice(0, Math.floor(steps.length / 2)).trimEnd()}...`;
    } else if (summary.length > 40) {
      summary = `${summary.slice(0, Math.max(20, Math.floor(summary.length / 2))).trimEnd()}...`;
    } else {
      break;
    }
    url = build();
  }
  return url;
}
