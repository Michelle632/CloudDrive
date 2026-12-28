# Contributing to NS Cloud Drive

Thank you for your interest in contributing to **NS Cloud Drive**!

NS Cloud Drive mounts **Google Drive**, **TeraBox**, **Linux VPS (SSH/SFTP)**, **Proton Drive**, **MEGA**, and **S3-compatible** storage as native local drives on Windows and Linux, with a companion **Android mobile app** and **Liquid-Glass PWA**.

Please read our [Code of Conduct](CODE_OF_CONDUCT.md), [Security Policy](SECURITY.md), and [Privacy Policy](PRIVACY.md) before contributing.

---

## Quick Start for Contributors

1. **Fork** the repository and clone your fork.
2. **Create a branch** from `main` (e.g., `feat/my-theme` or `fix/mount-timeout`).
3. Make clean, focused commits with conventional messages (`feat:`, `fix:`, `docs:`, `ci:`, `refactor:`).
4. Run the test suite for every area you touch (see below).
5. **Open a Pull Request** targeting `main` and fill out the PR checklist.
6. Automated CI checks and **CodeRabbit** review will run on your PR. Address feedback, wait for green checks, and a maintainer will squash-merge it.

Looking for a first task? Check issues labeled [`good first issue`](https://github.com/naborajs/CloudDrive/labels/good%20first%20issue) or [`help wanted`](https://github.com/naborajs/CloudDrive/labels/help%20wanted).

---

## Architecture & Engineering Invariants

1. **PowerShell Strict Mode (`src/`, `tests/`):**
   - Every PowerShell script must run cleanly under `Set-StrictMode -Version Latest`.
   - Guard `.Count` on potentially null or scalar values with `@($items).Count`.

2. **7-bit ASCII Rule (`src/NSCloudDrive.ps1`):**
   - `src/NSCloudDrive.ps1` **MUST contain ZERO raw non-ASCII bytes**.
   - Use `[char]0x...` syntax (e.g., `[char]0x2605`, `[char]0x00A9`) to prevent Windows codepage corruption.

3. **Thread Safety:**
   - Never touch WPF UI elements from background threads — route through `$window.Dispatcher.Invoke(...)`.
   - Never pass PowerShell `ScriptBlock` to `[System.Threading.ThreadPool]::QueueUserWorkItem`. Use compiled C# helpers via `Add-Type`.

4. **Security & Secrets:**
   - **NEVER commit** tokens, cookies, API keys, `service_role` keys, `.keystore` files, or `.aar` pre-launch binaries.
   - Redact diagnostic text using `Format-SanitizedDiagnosticMessage` (PowerShell) or `redactSensitiveText` (Mobile TypeScript).
   - Report vulnerabilities privately via [SECURITY.md](SECURITY.md).

---

## Local Development Setup

### Desktop (Windows)
- **Prerequisites:** Windows 10/11 (64-bit), [WinFsp](https://winfsp.dev/) v2.0+, .NET Framework 4.8, `rclone` v1.65+.
- **Run from source:**
  ```powershell
  powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -File .\src\NSCloudDrive.ps1
  ```
- **Run automated tests:**
  ```powershell
  .\tests\Run-AllTests.ps1
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\Test-SecurityAudit.ps1
  ```
- **Build executable launcher:**
  ```powershell
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Build-Executable.ps1
  ```

### Companion Server & Linux Web Dashboard (`src/companion/`, `src/web/`)
- **Prerequisites:** Python 3.10+.
- **Run unit tests:**
  ```bash
  python -m unittest discover -s tests -p "test_*.py"
  ```

### Mobile App (`mobile/`, Expo / React Native)
- **Prerequisites:** Node.js 20+, npm.
- **Install & verify:**
  ```bash
  cd mobile
  npm ci
  npx tsc --noEmit
  npx jest --ci
  ```

---

## Submitting Good Bug Reports

Use the built-in **Report a Problem** button in Desktop (**Help**) or Mobile (**Settings**) to generate a redacted, pre-filled GitHub issue URL, or open the [Bug Report template](https://github.com/naborajs/CloudDrive/issues/new?template=bug_report.yml).

---

## Licensing & Trademark

NS Cloud Drive is released under the **GNU General Public License v3.0 (GPL-3.0)** (see [LICENSE](LICENSE)). Official names and logos are governed by [TRADEMARK.md](TRADEMARK.md).

By submitting a pull request, you confirm that:
1. Your contribution is licensed under **GPL-3.0**.
2. Your code is original or GPL-3.0-compatible with proper attribution.
3. Zero proprietary secrets or private credentials are included.

---

## Community & Contact

- **Discussions:** [GitHub Discussions #1](https://github.com/naborajs/CloudDrive/discussions/1)
- **Support:** [SUPPORT.md](SUPPORT.md)
- **Maintainer:** **NABORAJ SARKAR** (`nishant.ns.business@gmail.com`)
