# Roadmap

Milestones require test evidence; no replacement of the existing personal stack before acceptance.

## M0 — Foundation
Document architecture, security, lifecycle and acceptance criteria; preserve GPLv3.

## M1 — Offline inference and harness
Review exact image versions/digests, provenance and licenses. Rootless Quadlet deployment; separate Ollama and Open WebUI services, loopback authentication and inference-only gateway. CPU baseline, NVIDIA CDI profile; no silent SELinux relaxation. Operator-controlled model provisioning. Test local chat, vision, tools, restart and negative network/API cases.

## M2 — Restricted execution
Review restricted Open Terminal variants; build pinned minimal derivative with preapproved Python, PDF/OCR and document tools. Separate workspace, API and network; no autonomous third-party software acquisition. Test resource limits, import/export, code execution and denied access.

## M3 — Lifecycle and controlled provisioning
Implement operator CLI for install/dry-run, status, start/stop, backup, update/rollback and uninstall. No host changes without approval. Namespace all resources and avoid collisions. Introduce isolated metadata-only automatic update detection, configurable cadence and offline opt-out. Explicit update command downloads/applies reviewed updates. Implement approval-bound package requests with reviewed dependency closure and separate image build; test rejection, tampering, stale/replayed approvals, bypass paths and rollback. No agent access to provisioning authority.

## M4 — Optional connected tools
Separate web search and fetch, default disabled. Deny private/host/metadata destinations and redirects, bound responses, protect credentials. Binary import quarantined until operator approval. Cloud inference optional later. Test prompt injection and exfiltration risks.

## Release gate
Clean Fedora install, coexistence with existing stack, offline run, functional and negative security tests, update/rollback and uninstall. Manual maintainer approval. No telemetry. Proposed first test release 0.1.0; version not finalized.
