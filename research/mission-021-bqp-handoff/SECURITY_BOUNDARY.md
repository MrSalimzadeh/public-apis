# MISSION 021 — SECURITY BOUNDARY (producer-side)

## What the producer enforces

- **No secrets** in source, repo, or artifacts — this repository ships no
  credentials, tokens, or private endpoints.
- **Atomic publication** — atomic writer; in-memory serialization; no silent
  overwrite; no partial publication.
- **Provenance honesty** — checksum covers the canonical payload; the mutable
  fields (`generated_at`, `source.ref`) are excluded; no signature/authenticity
  claims.
- **Schema-enforced rejection** — validator checks every record; any failure
  is hard.
- **API/MCP separation** — enforced by parser, validator, schema, and tests.

## What the producer does NOT do (by design)

- No live execution of any cataloged API.
- No production-environment deployments.
- No BQP-specific client integrations.
- No BQP runtime/credentials/provider config.
- No wildcards, no secrets in provenance or bundles.
- No network calls at build time.
- No external scanning / crawling / HTTP probes.

## Secrets/credentials

- This repo never contains credentials, keys, or tokens.
- The producer cannot even technically deploy anything external — no
  credentials are required by the pipeline.
- The consumer (Agent 3) is expected to enforce BQP-side credential boundaries
  — the producer provides only the structural contract.

## Trust boundary

- **Trust boundary #1** — consumer reads the bundle and verifies its SHA-256.
- **Trust boundary #2** — consumer decisions about records (executable vs not)
  are made from the data only — no execution.
- **Trust boundary #3** — the checksum confirms data integrity, NOT
  authenticity, origin, or freshness.
- **Not enforced by the producer** — any authority claims
  ("production-verified", "authorized by the owner") must be created by the
  owner/consumer, not by the producer.

## Malicious-input posture

- Garbage bytes / invalid JSON / unknown fields → schema-reject or hard-fail.
- Missing MCP section → exit 2 with no artifacts.
- Missing required field → hard reject.
- Atomic-write crash → file intact.

## What the producer does NOT enforce

- That the consumer validator is run by BQP (consumer-side responsibility).
- That downstream BQP storage honors the contracts (the producer only ships the contract).
- That the bundle actually is what the README describes (stale by
  design; owner decision pending).
