# Security

- Report vulnerabilities privately through GitHub Security Advisories on this repository.
- Secrets live only in environment variables / platform secret stores; `.env` is git-ignored.
- PII and secrets are redacted from questions and documents before any model or index sees them.
- Retrieved text that tries to instruct the model is quarantined and reported in the trace.
- Writes require an API key; keys map to tenants and are compared in constant time.
- The demo corpus contains *fake* PII and a planted prompt injection on purpose
  (`backend/data/corpus/13-oncall-wiki.md`) to exercise these guardrails.
