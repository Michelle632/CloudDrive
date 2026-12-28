import { NativeEventEmitter, NativeModules, Platform } from 'react-native';

/**
 * Clean UI route badges driven by NishDrop's `route` event.
 * - "LAN Direct" -> "LAN"
 * - "Direct P2P" -> "P2P Direct"
 * - "TURN Relay" -> "Relay"
 */
export type TransferRouteBadge = 'LAN' | 'P2P Direct' | 'Relay';

export interface NishDropIceServerConfig {
  urls: string[];
  username?: string;
  credential?: string;
}

/**
 * Public-only config matching @nishdrop/sdk & core/bridge contracts.
 * NEVER pass Supabase service_role or server admin secrets here.
 */
export interface NishDropConfig {
  server?: string;
  supabaseUrl?: string;
  supabaseAnonKey?: string;
  displayName?: string;
  appId?: string;
  stunServers?: string[];
  iceServers?: NishDropIceServerConfig[];
}

export interface NishDropProgressData {
  fileName: string;
  fileIndex: number;
  totalFiles: number;
  bytesDone: number;
  totalBytes: number;
  speedBps: number;
  verified: boolean;
  status: 'sending' | 'receiving' | string;
}

export type NishDropEvent =
  | { event: 'ready'; version: string; protocolVersion: number; commands: string[] }
  | { event: 'pong'; id?: string; version: string }
  | {
      event: 'room_ready';
      roomId: string;
      pairingCode: string;
      inviteToken: string;
      inviteUrl: string;
      totalFiles?: number;
      totalBytes?: number;
    }
  | { event: 'joined'; roomId: string; pairingCode: string; outputDir: string }
  | { event: 'peer_hello'; name: string; verified: boolean }
  | { event: 'route'; route: string }
  | { event: 'reconnecting'; state: string }
  | { event: 'recovered' }
  | { event: 'progress'; data: NishDropProgressData }
  | { event: 'paused'; paused: boolean }
  | { event: 'chat'; sender: string; text: string }
  | { event: 'file_complete'; file: string; verified: boolean; path?: string; size?: number }
  | { event: 'complete' }
  | { event: 'session_end'; id?: string; ok: boolean; error?: string }
  | { event: 'error'; id?: string; error: string }
  | { event: 'warning'; message: string }
  | { event: 'bye'; id?: string };

export interface P2PBridgeAdapter {
  isAvailable(): Promise<boolean>;
  startSession(config: NishDropConfig, onEvent: (ev: NishDropEvent) => void): Promise<void>;
  sendFiles(files: string[]): Promise<void>;
  receiveFiles(codeOrUrl: string, outputDir: string): Promise<void>;
  requestFiles(outputDir: string): Promise<void>;
  pause(): Promise<void>;
  resume(): Promise<void>;
  cancel(): Promise<void>;
  dispose(): void;
}

export interface WaterfallProbeInput {
  /** Tier 1: Try existing direct LAN connection (UDP 58409 / HTTP 58407). */
  tryLan: () => Promise<{ ok: boolean; endpoint?: string }>;
  /** Tier 2: Try NishDrop WebRTC DTLS+SCTP direct internet P2P (zero server file bytes). */
  tryP2PDirect: (opts: { iceServers?: NishDropIceServerConfig[] }) => Promise<{ ok: boolean; route?: string; sessionId?: string }>;
  /** Tier 3 (optional): Strict-NAT relay ICE servers (kept empty/disabled by default). */
  relayIceServers?: NishDropIceServerConfig[];
  /** Optional Tier 3 hook when custom TURN/relay servers are explicitly configured. */
  tryRelay?: (iceServers: NishDropIceServerConfig[]) => Promise<{ ok: boolean; route?: string; sessionId?: string }>;
}

export interface WaterfallResult {
  connected: boolean;
  tier: 1 | 2 | 3 | 0;
  routeBadge: TransferRouteBadge | 'Offline';
  endpoint?: string;
  sessionId?: string;
  attemptedTiers: Array<'LAN' | 'P2P Direct' | 'Relay'>;
  error?: string;
}

export const DEFAULT_NISHDROP_APP_ID = 'ns-clouddrive';

export function mapNishDropRoute(rawRoute: string): TransferRouteBadge {
  const clean = String(rawRoute || '').trim();
  if (clean === 'LAN Direct') return 'LAN';
  if (clean === 'Direct P2P') return 'P2P Direct';
  if (clean === 'TURN Relay') return 'Relay';
  const low = clean.toLowerCase();
  if (low.includes('lan')) return 'LAN';
  if (low.includes('relay') || low.includes('turn')) return 'Relay';
  return 'P2P Direct';
}

export function stripForbiddenConfigKeys(config: NishDropConfig): NishDropConfig {
  const safe: NishDropConfig = {
    appId: config.appId || DEFAULT_NISHDROP_APP_ID,
  };
  if (typeof config.server === 'string' && config.server.trim()) safe.server = config.server.trim();
  if (typeof config.supabaseUrl === 'string' && config.supabaseUrl.trim()) {
    safe.supabaseUrl = config.supabaseUrl.trim();
  }
  if (typeof config.supabaseAnonKey === 'string' && config.supabaseAnonKey.trim()) {
    safe.supabaseAnonKey = config.supabaseAnonKey.trim();
  }
  if (typeof config.displayName === 'string' && config.displayName.trim()) {
    safe.displayName = config.displayName.trim().slice(0, 64);
  }
  if (Array.isArray(config.stunServers) && config.stunServers.length > 0) {
    safe.stunServers = config.stunServers.filter((u) => /^stuns?:/i.test(u.trim())).slice(0, 8);
  }
  if (Array.isArray(config.iceServers) && config.iceServers.length > 0) {
    safe.iceServers = config.iceServers
      .map((s) => ({
        ...s,
        urls: Array.isArray(s.urls)
          ? s.urls.map((u) => u.trim()).filter((u) => /^(stuns?|turns?):/i.test(u)).slice(0, 4)
          : [],
      }))
      .filter((s) => s.urls.length > 0)
      .slice(0, 8);
  }
  return safe;
}

/**
 * Smart 3-tier connection waterfall:
 *   1. LAN (existing direct Wi-Fi beacon 58409 / HTTP 58407)
 *   2. P2P Direct (NishDrop WebRTC DTLS+SCTP — zero VPS file bytes)
 *   3. Relay (optional custom TURN iceServers only when Tiers 1 & 2 fail)
 */
export async function resolveConnectionWaterfall(input: WaterfallProbeInput): Promise<WaterfallResult> {
  const attemptedTiers: Array<'LAN' | 'P2P Direct' | 'Relay'> = [];
  let lastError = '';

  // Tier 1: Same Wi-Fi / LAN
  attemptedTiers.push('LAN');
  try {
    const lan = await input.tryLan();
    if (lan.ok) {
      return {
        connected: true,
        tier: 1,
        routeBadge: 'LAN',
        endpoint: lan.endpoint,
        attemptedTiers,
      };
    }
  } catch (err) {
    lastError = err instanceof Error ? err.message : String(err ?? '');
  }

  // Tier 2: Remote Internet Direct P2P (NishDrop WebRTC)
  attemptedTiers.push('P2P Direct');
  try {
    const p2p = await input.tryP2PDirect({});
    if (p2p.ok) {
      return {
        connected: true,
        tier: 2,
        routeBadge: mapNishDropRoute(p2p.route || 'Direct P2P'),
        sessionId: p2p.sessionId,
        attemptedTiers,
      };
    }
  } catch (err) {
    lastError = err instanceof Error ? err.message : String(err ?? '');
  }

  // Tier 3: Optional strict-NAT Relay fallback (only when explicitly configured)
  const relayServers = input.relayIceServers ?? [];
  if (relayServers.length > 0) {
    attemptedTiers.push('Relay');
    try {
      const relayRes = input.tryRelay
        ? await input.tryRelay(relayServers)
        : await input.tryP2PDirect({ iceServers: relayServers });
      if (relayRes.ok) {
        return {
          connected: true,
          tier: 3,
          routeBadge: mapNishDropRoute(relayRes.route || 'TURN Relay'),
          sessionId: relayRes.sessionId,
          attemptedTiers,
        };
      }
    } catch (err) {
      lastError = err instanceof Error ? err.message : String(err ?? '');
    }
  }

  return {
    connected: false,
    tier: 0,
    routeBadge: 'Offline',
    attemptedTiers,
    error: lastError || 'All connection tiers failed.',
  };
}

interface NativeNishDropBridge {
  isAarAvailable(): Promise<boolean>;
  newSession(configJSON: string): Promise<boolean>;
  sendFiles(filesJSON: string): Promise<boolean>;
  receiveFiles(codeOrUrl: string, outputDir: string): Promise<boolean>;
  requestFiles(outputDir: string): Promise<boolean>;
  pause(): Promise<void>;
  resume(): Promise<void>;
  cancel(): Promise<void>;
}

export function createNativeNishDropAdapter(): P2PBridgeAdapter {
  const nativeMod =
    Platform?.OS === 'android'
      ? (NativeModules?.NishDropP2P as NativeNishDropBridge | undefined)
      : undefined;
  let listener: ((ev: NishDropEvent) => void) | null = null;
  let subscription: { remove: () => void } | null = null;

  return {
    async isAvailable(): Promise<boolean> {
      if (!nativeMod?.isAarAvailable) return false;
      try {
        return await nativeMod.isAarAvailable();
      } catch {
        return false;
      }
    },
    async startSession(config: NishDropConfig, onEvent: (ev: NishDropEvent) => void): Promise<void> {
      if (!nativeMod) {
        throw new Error('NishDrop Android AAR (nishdrop-core.aar) is not bundled in this build yet.');
      }
      listener = onEvent;
      subscription?.remove();
      try {
        const emitter = new NativeEventEmitter(nativeMod as unknown as ConstructorParameters<typeof NativeEventEmitter>[0]);
        subscription = emitter.addListener('NishDropP2PEvent', (payload: { eventJSON?: string }) => {
          if (!payload?.eventJSON || !listener) return;
          try {
            const parsed = JSON.parse(payload.eventJSON) as NishDropEvent;
            if (parsed && typeof parsed.event === 'string') {
              listener(parsed);
            }
          } catch {
            // Ignore malformed native event payload
          }
        });
      } catch {
        subscription = null;
      }
      const safe = stripForbiddenConfigKeys(config);
      try {
        await nativeMod.newSession(JSON.stringify(safe));
      } catch (err) {
        subscription?.remove();
        subscription = null;
        listener = null;
        throw err;
      }
    },
    async sendFiles(files: string[]): Promise<void> {
      if (!nativeMod) throw new Error('NishDrop native module unavailable.');
      await nativeMod.sendFiles(JSON.stringify(files));
    },
    async receiveFiles(codeOrUrl: string, outputDir: string): Promise<void> {
      if (!nativeMod) throw new Error('NishDrop native module unavailable.');
      await nativeMod.receiveFiles(codeOrUrl, outputDir);
    },
    async requestFiles(outputDir: string): Promise<void> {
      if (!nativeMod) throw new Error('NishDrop native module unavailable.');
      await nativeMod.requestFiles(outputDir);
    },
    async pause(): Promise<void> {
      await nativeMod?.pause();
    },
    async resume(): Promise<void> {
      await nativeMod?.resume();
    },
    async cancel(): Promise<void> {
      await nativeMod?.cancel();
    },
    dispose(): void {
      subscription?.remove();
      subscription = null;
      listener = null;
    },
  };
}
