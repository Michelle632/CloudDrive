import {
  BUG_REPORT_CATEGORIES,
  buildGitHubIssueUrl,
  MAX_ISSUE_URL_LENGTH,
  sanitizeIssueText,
} from '../src/lib/issueReporter';

describe('issueReporter', () => {
  test('redacts tokens, cookies, emails, IPs, JWTs, and user paths', () => {
    const raw = [
      'Bearer super_secret_bearer_token_123456',
      'ndus=' + 'mock_terabox_cookie_value_999999',
      'BDUSS=' + 'mock_bduss_value_123456',
      'token=' + 'my_real_secret_token_abc',
      'Contact alice@example.com from 192.168.1.42:58407',
      'File at C:\\Users\\Alice\\Documents\\secret.pdf and /home/alice/notes.txt',
      'Decoy nscd_canary_7f9a2c1e8b4d0f3a6c5e9b2d1a8f4e7c',
      'JWT eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U',
    ].join('\n');

    const cleaned = sanitizeIssueText(raw, 2000);
    expect(cleaned).not.toContain('super_secret_bearer_token_123456');
    expect(cleaned).not.toContain('mock_terabox_cookie_value_999999');
    expect(cleaned).not.toContain('mock_bduss_value_123456');
    expect(cleaned).not.toContain('my_real_secret_token_abc');
    expect(cleaned).not.toContain('alice@example.com');
    expect(cleaned).not.toContain('192.168.1.42');
    expect(cleaned).not.toContain('C:\\Users\\Alice');
    expect(cleaned).not.toContain('/home/alice');
    expect(cleaned).not.toContain('nscd_canary_7f9a2c1e8b4d0f3a6c5e9b2d1a8f4e7c');
    expect(cleaned).not.toContain('eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9');
    expect(cleaned).toContain('[REDACTED_EMAIL]');
    expect(cleaned).toContain('[REDACTED_IP]');
    expect(cleaned).toContain('[USER_PATH]');
  });

  test('builds a valid pre-filled GitHub bug_report.yml URL with diagnostics', () => {
    const url = buildGitHubIssueUrl({
      platform: 'Android Mobile',
      appVersion: '2.2.11',
      category: BUG_REPORT_CATEGORIES[0],
      summary: 'PC shows offline even on same Wi-Fi (192.168.1.9:58407)',
      steps: '1. Open app\n2. Check Drives tab',
      includeDiagnostics: true,
      diagnostics: {
        appVersion: '2.2.11',
        osName: 'android',
        osVersion: '34',
        themeFamily: 'graphite-mono',
        themeMode: 'dark',
        pairedPcCount: 1,
        onlinePcCount: 0,
        remoteDriveCount: 3,
        syncedCloudCount: 1,
        telemetryEnabled: true,
        notificationsEnabled: true,
        batteryExempt: true,
        securityChecksOk: true,
        pcCanaryActive: false,
      },
    });

    expect(url.startsWith('https://github.com/naborajs/CloudDrive/issues/new?')).toBe(true);
    expect(url).toContain('template=bug_report.yml');
    expect(url).toContain('platform=Android%20Mobile');
    expect(url).toContain('version=2.2.11');
    expect(url).not.toContain('192.168.1.9');
    expect(url).toContain('%5BREDACTED_IP%5D');
    expect(url.length).toBeLessThanOrEqual(MAX_ISSUE_URL_LENGTH);
  });

  test('omits diagnostics when user opts out and caps heavily percent-encoded URLs', () => {
    const url = buildGitHubIssueUrl({
      platform: 'Android Mobile',
      appVersion: '2.2.11',
      category: 'Other',
      summary: '測'.repeat(1200) + ' C:/Users/Alice/file.txt /Users/Alice/doc.md ' + '-----BEGIN ' + 'PRIVATE KEY-----\nabc\n-----END ' + 'PRIVATE KEY-----',
      steps: '語'.repeat(1200),
      includeDiagnostics: false,
      diagnostics: {
        appVersion: '2.2.11',
        osName: 'android',
        osVersion: '34',
        themeFamily: 'graphite-mono',
        themeMode: 'dark',
        pairedPcCount: 1,
        onlinePcCount: 1,
        remoteDriveCount: 2,
        syncedCloudCount: 0,
        telemetryEnabled: false,
        notificationsEnabled: true,
        batteryExempt: false,
        securityChecksOk: true,
        pcCanaryActive: true,
      },
    });

    expect(url).not.toContain('diagnostics=');
    expect(url).not.toContain('Alice');
    expect(url).not.toContain('PRIVATE%20KEY');
    expect(url.length).toBeLessThanOrEqual(MAX_ISSUE_URL_LENGTH);
  });
});
