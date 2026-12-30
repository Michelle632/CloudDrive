import { buildTelemetryPayload, computeBinaryReleaseDownloads } from '../src/lib/telemetry';

jest.mock('expo-crypto', () => ({
  CryptoDigestAlgorithm: { SHA256: 'SHA256' },
  digestStringAsync: jest.fn(async (_alg: string, input: string) =>
    input.length > 0 ? 'a'.repeat(64) : '0'.repeat(64)
  ),
  getRandomBytesAsync: jest.fn(async () => new Uint8Array(16)),
}));

jest.mock('@react-native-async-storage/async-storage', () => ({
  getItem: jest.fn(async () => null),
  setItem: jest.fn(async () => {}),
}));

describe('telemetry & binary download accounting', () => {
  it('excludes .sha256, .sha512, and .sig sidecars from download totals', () => {
    const sample = [
      {
        assets: [
          { name: 'NSCloudDrive-v2.2.12-Windows-x64.zip', download_count: 7 },
          { name: 'NSCloudDrive-v2.2.12-Windows-x64.zip.sha256', download_count: 2 },
          { name: 'NSCloudDrive.exe', download_count: 8 },
          { name: 'NSCloudDrive.exe.sha256', download_count: 2 },
          { name: 'NSCloudDrive-v2.2.12-Linux-x64.tar.gz', download_count: 2 },
          { name: 'NSCloudDrive-v2.2.12-Linux-x64.tar.gz.sha512', download_count: 1 },
          { name: 'NSCloudDrive-v2.2.12-Android.apk', download_count: 2 },
          { name: 'NSCloudDrive-v2.2.12-Android.apk.sig', download_count: 1 },
        ],
      },
    ];
    expect(computeBinaryReleaseDownloads(sample)).toBe(19);
  });

  it('preserves android and ios platforms natively in telemetry payloads', async () => {
    const androidPayload = await buildTelemetryPayload('id-1', '2.2.12', 'android');
    const iosPayload = await buildTelemetryPayload('id-2', '2.2.12', 'ios');
    expect(androidPayload.platform).toBe('android');
    expect(iosPayload.platform).toBe('ios');
    expect(androidPayload.hash).toMatch(/^[a-f0-9]{64}$/);
  });
});
