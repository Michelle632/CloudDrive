import {
  createNativeNishDropAdapter,
  DEFAULT_NISHDROP_APP_ID,
  mapNishDropRoute,
  resolveConnectionWaterfall,
  stripForbiddenConfigKeys,
} from '../src/lib/p2pAdapter';
import { CompanionApiClient } from '../src/lib/companionClient';

describe('NishDrop P2P adapter & 3-tier connection waterfall', () => {
  it('maps NishDrop route events cleanly into UI badges', () => {
    expect(mapNishDropRoute('LAN Direct')).toBe('LAN');
    expect(mapNishDropRoute('Direct P2P')).toBe('P2P Direct');
    expect(mapNishDropRoute('TURN Relay')).toBe('Relay');
    expect(mapNishDropRoute('Direct P2P (IPv6)')).toBe('P2P Direct');
  });

  it('strips non-allowlisted secret fields from NishDrop config', () => {
    const clean = stripForbiddenConfigKeys({
      displayName: 'NABORAJ-Phone',
      stunServers: ['stun:stun.cloudflare.com:3478', 'http://bad'],
      iceServers: [{ urls: ['turn:turn.example.com:3478'], username: 'u', credential: 'p' }],
      maxSpeedBytesPerSec: 10 * 1024 * 1024,
      autoAccept: false,
      // @ts-expect-error testing runtime stripping of forbidden keys
      supabaseServiceRoleKey: 'MUST_NOT_PASS',
    });
    expect(clean.appId).toBe(DEFAULT_NISHDROP_APP_ID);
    expect(clean.stunServers).toEqual(['stun:stun.cloudflare.com:3478']);
    expect(clean.maxSpeedBytesPerSec).toBe(10 * 1024 * 1024);
    expect(clean.autoAccept).toBe(false);
    expect((clean as Record<string, unknown>).supabaseServiceRoleKey).toBeUndefined();
  });

  it('prefers Tier 1 (LAN) when reachable', async () => {
    const res = await resolveConnectionWaterfall({
      tryLan: async () => ({ ok: true, endpoint: 'http://192.168.1.9:58407' }),
      tryP2PDirect: async () => {
        throw new Error('should not be called');
      },
    });
    expect(res).toEqual({
      connected: true,
      tier: 1,
      routeBadge: 'LAN',
      endpoint: 'http://192.168.1.9:58407',
      attemptedTiers: ['LAN'],
    });
  });

  it('falls back from LAN to Tier 2 (P2P Direct) with zero relay usage', async () => {
    const res = await resolveConnectionWaterfall({
      tryLan: async () => ({ ok: false }),
      tryP2PDirect: async () => ({ ok: true, route: 'Direct P2P', sessionId: 'sess-123' }),
      relayIceServers: [{ urls: ['turn:turn.example.com:3478'] }],
    });
    expect(res.connected).toBe(true);
    expect(res.tier).toBe(2);
    expect(res.routeBadge).toBe('P2P Direct');
    expect(res.sessionId).toBe('sess-123');
    expect(res.attemptedTiers).toEqual(['LAN', 'P2P Direct']);
  });

  it('falls back to Tier 3 (Relay) only when custom iceServers are provided and Tiers 1 & 2 fail', async () => {
    const res = await resolveConnectionWaterfall({
      tryLan: async () => {
        throw new Error('lan timeout');
      },
      tryP2PDirect: async ({ iceServers }) => {
        if (iceServers && iceServers.length > 0) {
          return { ok: true, route: 'TURN Relay', sessionId: 'sess-relay' };
        }
        return { ok: false };
      },
      relayIceServers: [{ urls: ['turn:turn.example.com:3478'], username: 'u', credential: 'c' }],
    });
    expect(res.connected).toBe(true);
    expect(res.tier).toBe(3);
    expect(res.routeBadge).toBe('Relay');
    expect(res.attemptedTiers).toEqual(['LAN', 'P2P Direct', 'Relay']);
  });

  it('reports honest Offline when LAN and P2P Direct fail and Relay is disabled', async () => {
    const res = await resolveConnectionWaterfall({
      tryLan: async () => ({ ok: false }),
      tryP2PDirect: async () => {
        throw new Error('webrtc blocked');
      },
    });
    expect(res.connected).toBe(false);
    expect(res.tier).toBe(0);
    expect(res.routeBadge).toBe('Offline');
    expect(res.attemptedTiers).toEqual(['LAN', 'P2P Direct']);
    expect(res.error).toContain('webrtc blocked');
  });

  it('calls companion P2P endpoints for automatic pairing-code exchange', async () => {
    const seen: string[] = [];
    const mockFetch = (async (url: string) => {
      seen.push(url);
      return { ok: true, status: 200, json: async () => ({ ok: true, available: true, sessions: [] }) } as unknown as Response;
    }) as typeof fetch;

    const client = new CompanionApiClient({
      endpoint: 'http://192.168.1.9:58407',
      bearerToken: 'nscd_dev_test',
      fetchImpl: mockFetch,
    });
    await client.p2pStatus();
    await client.p2pProbe();
    await client.p2pSend({ drive: 'pc_1', path: 'clip.mp4' });
    await client.p2pReceive({ drive: 'pc_1', subdir: 'MobileUploads', code: '1234 5678' });
    await client.p2pControl('sess-1', 'set_limit', { maxSpeedBytesPerSec: 2097152 });
    await client.p2pControl('sess-1', 'chat', { text: 'hello' });
    await client.p2pCancelAll();

    expect(seen.map((u) => new URL(u).pathname)).toEqual([
      '/api/v1/p2p/status',
      '/api/v1/p2p/probe',
      '/api/v1/p2p/send',
      '/api/v1/p2p/receive',
      '/api/v1/p2p/control',
      '/api/v1/p2p/control',
      '/api/v1/p2p/cancel-all',
    ]);
  });

  it('filters invalid ICE server URLs cleanly', () => {
    const clean = stripForbiddenConfigKeys({
      iceServers: [
        { urls: ['turn:turn.example.com:3478', 'http://invalid.example.com'], username: 'u', credential: 'c' },
        { urls: ['ftp://nope.invalid'] },
      ],
    });
    expect(clean.iceServers).toEqual([
      { urls: ['turn:turn.example.com:3478'], username: 'u', credential: 'c' },
    ]);
  });

  it('reports honest unavailable state when nishdrop-core.aar native module is absent', async () => {
    const adapter = createNativeNishDropAdapter();
    expect(await adapter.isAvailable()).toBe(false);
    await expect(adapter.startSession({ appId: 'ns-clouddrive' }, () => {})).rejects.toThrow(/aar/i);
    await expect(adapter.sendFiles(['/tmp/a.bin'])).rejects.toThrow(/unavailable/i);
    adapter.dispose();
  });
});
