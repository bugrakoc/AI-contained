# Roadmap

Milestones require test evidence; no replacement of the existing personal stack before acceptance.

## M0 — Foundation
Document monolithic runtime architecture, persistent-data recovery, security, lifecycle and acceptance criteria; preserve GPLv3.

## M1 — Single-container offline inference and harness
Review exact component versions/digests, provenance and licenses. Build pinned single runtime image with Ollama, Open WebUI and lightweight supervisor. Rootless Quadlet, loopback authentication, explicit model/cache/UI volumes, CPU baseline and NVIDIA CDI profile; no silent SELinux relaxation. Operator-controlled model provisioning. Test local chat, vision, tool-call formatting, supervisor health/shutdown, offline restart and negative network/API cases. No extra application containers.

## M2 — Restricted execution within the monolith
Integrate restricted Open Terminal and preapproved Python, PDF/OCR and document tools into the same image. Dedicated workspace, distinct service identities and enforceable process-level filesystem/network restrictions. Test feasibility on rootless Fedora before enabling autonomous shell. Shared localhost, process inspection, GPU device access and service state must be evaluated. If confinement fails, keep autonomous shell disabled and request an architecture decision; do not silently add privileges or separate containers. Test resource limits, import/export, execution and denied access.

## M3 — Lifecycle, recovery and controlled provisioning
Implement host operator CLI for install/dry-run, status, start/stop, repair/reinstall, backup, update/rollback and uninstall. Repair recreates from approved local image, no downloads or deletion of volumes; separately confirmed reset/purge. Namespace resources and avoid collisions. Host-side metadata-only automatic update detection, configurable cadence and offline opt-out. Explicit update command downloads/applies reviewed updates. Implement approval-bound package requests with reviewed dependency closure and reproducible derivative image build, operator-owned package manifest and full service regression tests. Test rejection, tampering, stale/replayed approvals, bypass paths and rollback. No agent access to provisioning authority.

## M4 — Optional connected tools
Evaluate web search and fetch inside the monolithic runtime, default disabled; require enforceable execution-worker network isolation and constrained retrieval interfaces. Deny private/host/metadata destinations and redirects, bound responses, protect credentials. Binary import quarantined until operator approval. Cloud inference optional later. Test prompt injection and exfiltration risks. If egress isolation cannot be established, keep connected features disabled pending operator decision.

## Release gate
Clean Fedora install, coexistence with existing stack, offline run, functional and negative security tests, container repair with identical model/cache/workspace data, update/rollback and uninstall. Manual maintainer approval. No telemetry. Proposed first test release 0.1.0; version not finalized.
