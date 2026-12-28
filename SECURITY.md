# Security Policy — NS Cloud Drive

We take the security of **NS Cloud Drive** and our users' cloud accounts seriously. Thank you for helping keep the project safe through responsible disclosure.

---

## Supported Versions

| Version | Supported |
| --- | --- |
| `v2.2.x` (latest release) | :white_check_mark: Yes |
| `v2.1.x` | :warning: Critical fixes only |
| `< v2.1.0` | :x: No |

---

## Reporting a Vulnerability (Private Only)

**Please do NOT open a public GitHub issue, PR, or discussion for security vulnerabilities.**

Report vulnerabilities privately using either method:

1. **GitHub Security Advisories (preferred):**  
   [Submit a private security advisory](https://github.com/naborajs/CloudDrive/security/advisories/new)
2. **Direct email:**  
   `nishant.ns.business@gmail.com` (subject: `[SECURITY] NS Cloud Drive - <short title>`)

### What to Include
- Affected component (`Desktop Windows`, `Desktop Linux`, `Companion Server`, `Mobile Android`, `Web/PWA`, or `CI/CD`)
- Version or commit SHA
- Clear reproduction steps or minimal proof of concept
- Potential impact (e.g., auth bypass, path traversal, credential exposure, RCE)
- Suggested remediation, if you have one

### Response Timeline
- **Acknowledgement:** within **48 hours**
- **Triage & severity assessment:** within **5 business days**
- **Fix & coordinated disclosure:** targeting **14 days** for critical/high issues

---

## Open-Source Secrets & Key Policy

A common question from contributors and users is whether backend keys are safe in an open-source repo:

- **`SUPABASE_SERVICE_ROLE_KEY` and admin secrets are NEVER committed** to this repository or bundled into any release binary/APK. A `service_role` key bypasses Row-Level Security (RLS) and must remain strictly server-side in backend/Edge Function environment secrets.
- Only public, low-privilege endpoints (protected by RLS, rate limits, and input validation) may be referenced by clients.
- CI automatically scans production files on every pull request for OAuth tokens, private keys, and provider session cookies (`ya29.`, `1//`, `ndus=`, `BDUSS=`, PEM private keys).
- All real user credentials live exclusively on the user's device:
  - **Windows:** DPAPI-encrypted `PSCredential` / per-user ACLs
  - **Linux:** Per-user files with `chmod 600`
  - **Android:** Android Keystore (`allowBackup=false`, R8 hardening on release builds)

---

## Security Architecture Highlights

- **Zero secrets in QR codes:** Pairing uses ephemeral 2-minute sessions, explicit Desktop `Allow / Deny` approval, and cryptographic identity proof (`POST /api/v1/health/prove`).
- **Companion Server hardening:** LAN-only by default (can be toggled off in **Pair Mobile Device**), allowlisted folders only (OS system dirs and credential directories are blocked), symlink-safe deletion, `409` overwrite protection on move, and strict path-traversal guards.
- **Canary / honeypot tripwire:** Intentionally zero-privilege decoy tokens (`nscd_canary_*`, `NSCD_HONEY_API_*`) exist in client code solely to trigger server-side alerts and temporary IP blocking if someone reverse-engineers and replays them against the Companion Server.
- **Verified updates:** Desktop and Mobile update checks enforce HTTPS-only trusted GitHub hosts and mandatory **SHA-256 verification** before install.
- **Redacted diagnostics:** Built-in logs and the **Report a Problem** issue builder scrub tokens, cookies, Bearer headers, and passwords before display or submission.

---

## Out of Scope

- Missing theoretical headers on static docs or GitHub Pages
- Rate-limiting or brute-force attempts against decoy canary tokens (those lock out by design)
- Findings in third-party cloud providers themselves (report those to the respective provider)
- Denial of service against personal LAN setups without an auth or boundary bypass

See also: [PRIVACY.md](PRIVACY.md), [docs/engineering/SECURITY_HARDENING.md](docs/engineering/SECURITY_HARDENING.md), and [TRADEMARK.md](TRADEMARK.md).
