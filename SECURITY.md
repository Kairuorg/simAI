# Security Policy

Status: **Draft.** The project has no release yet.

## Reporting a vulnerability

Once the repository is public, please report vulnerabilities privately through
GitHub Security Advisories ("Report a vulnerability") rather than through public
issues. Until then, there is no supported version.

## Supported versions

None yet.

## Security principles

See [THREAT_MODEL.md](THREAT_MODEL.md) and
[docs/architecture/security-model.md](docs/architecture/security-model.md).
In short: deterministic authorization at the tool boundary, deny by default,
parameter-bound single-use approvals, taint tracking for untrusted content, encrypted
secrets, no mandatory telemetry.

## If a secret is committed

Deleting the file is **not** enough: the secret remains in Git history and possibly in
forks, caches and CI logs.

1. **Revoke or rotate the credential immediately** at the provider. This step is mandatory.
2. Check the provider's logs for misuse.
3. Remove it from history (`git filter-repo --replace-text` or `--invert-paths`), then
   force-push only with the maintainer's explicit approval, and ask collaborators to re-clone.
4. Re-run `gitleaks` over the full history (`--log-opts=--all`).
5. Record the incident in the CHANGELOG security section if users are affected.

## Supply chain

- Python dependencies are locked with hashes (`uv.lock`), and frontend dependencies with a lockfile.
- GitHub Actions are pinned to full commit SHAs. Dependabot uses a cooldown period.
- Prefer few, well-maintained dependencies. LiteLLM is intentionally not a
  dependency (see ADR-0005).
