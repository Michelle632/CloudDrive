# External NishDrop P2P Integration Guide

NS Cloud Drive integrates **NishDrop** strictly as an **external, third-party black-box dependency** so Desktop ↔ Mobile (and PC ↔ PC) can transfer files directly over the internet with **zero file bytes stored on or routed through our VPS**.

> **Strict Boundary Rules**
> - **Zero copied/vendored source:** No NishDrop Go, TS, or JS source files are copied or forked into CloudDrive.
> - **Zero server secrets:** Only safe public config fields (`server`, `supabaseUrl`, `supabaseAnonKey`, `displayName`, `appId`, `stunServers`, `iceServers`, `maxSpeedBytesPerSec`, `autoAccept`, plus `sessionId` in mobile TS) pass through our adapters. Python **rejects** forbidden secret keys (`service_role`, admin keys, private keys) with `ValueError` (`400`), while TypeScript **strips** any non-allowlisted keys before passing config natively.
> - **0 MB idle RAM:** Desktop spawns `nishdrop serve` strictly on demand for active P2P transfers and sends `quit` (with bounded wait + kill fallback) as soon as the transfer finishes.

---

## 1. Smart 3-Tier Connection Waterfall

| Tier | Route Badge | Transport | VPS File Bytes |
| :--- | :--- | :--- | :--- |
| **Tier 1** | `LAN` | Existing direct Wi-Fi beacon (`58409`) / HTTP (`58407`) | **0** |
| **Tier 2** | `P2P Direct` | NishDrop WebRTC DTLS + SCTP direct device-to-device | **0** |
| **Tier 3** *(optional)* | `Relay` | Custom TURN `iceServers` passed to NishDrop **only** when Tiers 1 & 2 fail (disabled by default) | Optional user-configured TURN only |

Route badge mapping from NishDrop's `route` event:
- `"LAN Direct"` → **`LAN`**
- `"Direct P2P"` → **`P2P Direct`**
- `"TURN Relay"` → **`Relay`**

---

## 2. Files Added in CloudDrive

### Desktop (Windows + Linux)
- [nishdrop_adapter.py](file:///c:/Users/Naboraj_sarkar/Documents/Codex/CloudDrive/src/companion/nishdrop_adapter.py) — On-demand Python stdio JSON-RPC adapter (`NishDropSidecarSession`, `NishDropManager`) supporting the full **Protocol v1** command set: `probe`, `send`, `receive`, `request`, `accept`, `reject`, `pause`, `resume`, `cancel`, `cancel_all`, `chat`, `set_limit`, `set_max_concurrent`, `list`, plus `diagnostics` and `manifest` event tracking.
- [NishDropAdapter.ps1](file:///c:/Users/Naboraj_sarkar/Documents/Codex/CloudDrive/src/services/NishDropAdapter.ps1) — Pure 7-bit ASCII StrictMode-safe PowerShell wrapper (`Resolve-NishDropBinary`, `ConvertTo-NishDropRouteBadge`, `Invoke-NishDropPing`, `Invoke-NishDropProbe`).
- [companion_server.py](file:///c:/Users/Naboraj_sarkar/Documents/Codex/CloudDrive/src/companion/companion_server.py) — Authenticated endpoints for automatic pairing-code exchange (paired devices never type an 8-digit code!):
  - `GET /api/v1/p2p/status`
  - `GET /api/v1/p2p/probe` (live Room API + VPS Realtime WebSocket RTT health check)
  - `POST /api/v1/p2p/send` (validates strict drive containment + sensitive subpath blocking)
  - `POST /api/v1/p2p/receive`
  - `POST /api/v1/p2p/control` (`pause` | `resume` | `cancel` | `accept` | `reject` | `chat` | `set_limit`)
  - `POST /api/v1/p2p/cancel-all` (instant emergency stop for all active P2P sessions)
  - `/api/v1/health` advertises `"p2p-nishdrop"` in `capabilities` when `nishdrop` is installed.
- **Optional in-process upgrade (`core/capi`):** Once NishDrop publishes `nishdrop.dll` / `libnishdrop.so` / `libnishdrop.dylib` on Jan 1, Desktop can optionally load the shared library in-process via P/Invoke / `ctypes` to eliminate spawning `nishdrop.exe` and avoid extra Windows Firewall prompts.

### Mobile (Expo / Android)
- [p2pAdapter.ts](file:///c:/Users/Naboraj_sarkar/Documents/Codex/CloudDrive/mobile/src/lib/p2pAdapter.ts) — Thin TypeScript interface (`P2PBridgeAdapter`), `resolveConnectionWaterfall()`, `mapNishDropRoute()`, `stripForbiddenConfigKeys()`, full Protocol v1 events (`manifest`, `diagnostics`, `probe_result`, `session_started`, `sessions`, `ack`), and `createNativeNishDropAdapter()`.
- `mobile/modules/nishdrop-p2p/` — Drop-in Expo local native module wrapping `nishdrop-core.aar` (`core/bridge` `Session` + `SessionManager`) via reflection so Android builds stay green even before the AAR is generated.
- [companionClient.ts](file:///c:/Users/Naboraj_sarkar/Documents/Codex/CloudDrive/mobile/src/lib/companionClient.ts) — `p2pStatus()`, `p2pProbe()`, `p2pSend()`, `p2pReceive()`, `p2pControl()`, `p2pCancelAll()`.
- [transferQueue.ts](file:///c:/Users/Naboraj_sarkar/Documents/Codex/CloudDrive/mobile/src/lib/transferQueue.ts) & [TransferQueueBar.tsx](file:///c:/Users/Naboraj_sarkar/Documents/Codex/CloudDrive/mobile/src/components/TransferQueueBar.tsx) — Optional `routeBadge` pill (`LAN` / `P2P Direct` / `Relay`).

---

## 3. Android `.aar` Drop-In Path (Once `gomobile` Is Installed)

1. Install `gomobile` (Go 1.27 + Android NDK `27.1.12297006` are already present):
   ```powershell
   go install golang.org/x/mobile/cmd/gomobile@latest
   gomobile init
   ```
2. Build the external AAR from NishDrop:
   ```powershell
   Push-Location D:\NSCODEX\Projects\Nishdrop\NishDrop
   .\scripts\build-android-aar.ps1
   Pop-Location
   ```
3. Copy `dist\android\nishdrop-core.aar` into:
   ```text
   mobile\modules\nishdrop-p2p\android\libs\nishdrop-core.aar
   ```
4. Register `add(NishDropP2PPackage())` in `MainApplication.kt` (or migrate `NishDropP2PModule.kt` to Expo's `Module` DSL) and rebuild the Android APK — `NishDropP2PModule.kt` automatically detects `bridge.Bridge` via reflection with **zero adapter code edits**.

---

## 4. Jan 1 Public Launch Swap (Zero Business-Logic Changes)

| Surface | Pre-launch (Today) | Post-Launch (Jan 1) |
| :--- | :--- | :--- |
| **Desktop CLI binary** | `C:\Users\Naboraj_sarkar\.nishdrop\bin\nishdrop.exe` (or `NSCD_NISHDROP_BIN`) | Official GitHub Release binary on `PATH` (or `NSCD_NISHDROP_BIN`) |
| **Node / TS SDK** | Local `D:\NSCODEX\Projects\Nishdrop\NishDrop\sdk` contract | `npm install @nishdrop/sdk` (one-line dependency swap) |
| **Android Native** | Reflection stub compiled cleanly without AAR | Drop release `nishdrop-core.aar` into `mobile/modules/nishdrop-p2p/android/libs/` |
