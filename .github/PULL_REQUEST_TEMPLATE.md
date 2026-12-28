## Summary

Describe what changed and why.

- **Related Issue:** Closes #

## Type of Change

- [ ] Bug fix
- [ ] New feature / cloud provider / theme
- [ ] Performance / RAM optimization
- [ ] Mobile app / Companion Server
- [ ] Security hardening
- [ ] CI / build / packaging
- [ ] Documentation / community

## Quality & Security Checklist

- [ ] Targeted tests passed locally (Desktop: `.\tests\Run-AllTests.ps1`, Python: `python -m unittest discover -s tests -p "test_*.py"`, Mobile: `cd mobile && npx tsc --noEmit && npx jest --ci`)
- [ ] All modified PowerShell scripts run cleanly under `Set-StrictMode -Version Latest`
- [ ] `src/NSCloudDrive.ps1` contains **0 raw non-ASCII bytes** (uses `[char]0x...` syntax)
- [ ] Zero PowerShell `ScriptBlock` passed to CLR `ThreadPool.QueueUserWorkItem`
- [ ] **No secrets, `service_role` keys, OAuth tokens, cookies, `.keystore`, or private paths** added to source, logs, URLs, or commits
- [ ] Diagnostic strings and issue/error output pass through `Format-SanitizedDiagnosticMessage` / `redactSensitiveText`
- [ ] Documentation updated if user-facing behavior, config, or security changed
- [ ] Contribution is licensed under **GNU GPL-3.0** (see [CONTRIBUTING.md](CONTRIBUTING.md))
