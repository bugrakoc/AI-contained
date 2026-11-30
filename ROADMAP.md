# Roadmap

Approved five-container, four-component architecture; no pods. Milestones require test evidence; no replacement of existing personal stack before acceptance.

## M0 — Foundation (completed)
Consolidate four-component design, security, persistent-data recovery, subscription integration and acceptance criteria. Preserve GPLv3. Review foundation before implementation.

## M1 — Core (accepted for NVIDIA development, 2026-11-30)
Review exact upstream versions, image digests, provenance and licenses. Build independently pinned WebUI and inference images; inference supervisor runs Ollama and the allowlist proxy. Use a systemd target for the two standalone services. Test independent restart and API isolation. Rootless Quadlet, authenticated loopback UI, internal-only Ollama, explicit models/cache/UI volumes. CPU baseline and NVIDIA CDI profile, no silent SELinux relaxation. Operator model provisioning and read-only runtime model storage where compatible. Test local chat, vision, tool-call formatting, shutdown and offline networking.

## M2 — Execution (next milestone)
Build restricted Open Terminal image with preapproved Python, PDF/OCR, document tools and optional data/media profiles. Dedicated workspace, no GPU or internet, no unauthorized Core management API access. Test actual network isolation, resource limits, imports/exports, approved execution and denied package acquisition.

## M3 — Lifecycle and software approval
Extend the basic M1 lifecycle helper into the unified on-demand CLI and standard Quadlets; install/plan/dry-run, start/stop, status/doctor, repair one/all, backup, update/rollback, uninstall and scoped purge. No custom resident host daemon. Preserve data by default, detect collisions, retain approved local images and manifests. Implement approval-bound package requests and reproducible Execution derivative image build; test rejection, tampering, stale/replayed approvals, bypass paths, failure recovery and rollback. Manual downloads/application only; update checker integration follows M4.

### M3 — Build cache and clean failure recovery
Use a dedicated rootless, installer-owned cache under `$XDG_CACHE_HOME/ai-contained` (fallback `~/.cache/ai-contained`), separate from persistent model, workspace, UI, and credential data. Acquire into a private staging directory; publish complete verified bundles atomically and key them by base image digest, platform and dependency-lock hashes. A retry may reuse a complete matching bundle only after rechecking its provenance metadata and archive hashes; incomplete, mismatched, or tampered artifacts are never installed. Reusing a bundle must not bypass explicit build approval or update policy.

Remove disposable containers, staging files and temporary build resources on success or failure (including handled signals). Keep at most one verified failed-build bundle by default, with provisional limits of seven days and 2 GiB; oversized bundles are not retained. Remove the bundle after a successful build unless the operator explicitly opts to keep a bounded cache. Keep bounded, sanitized diagnostic logs (provisional defaults: last three build logs, at most 30 days and 20 MiB total), with explicit paths and clear cleanup commands. Do not retain secrets in logs or cache. Apply age/size cleanup during subsequent CLI invocations, not via a background daemon; provide explicit cache status and clean operations, and explain that an unused installer cannot automatically expire files. Use locks to prevent deleting resources of an active operation. Detect and report abandoned installer-owned resources after interruption, with safe scoped recovery based on explicit ownership records and labels; never infer ownership from a broad name prefix or globally prune Podman. Uninstall cleans installer-owned transient resources and cache by default while preserving persistent data and unrelated resources; destructive data purge remains separately explicit. Test failures, interruption, retry, successful cleanup, expiry, concurrent invocation, uninstall and coexistence with unrelated containers/images/volumes.


## M4 — Connectivity
Build optional Connectivity image with constrained search/fetch, quarantined downloads and metadata-only automatic update detection. No engine socket, cloud credentials or private workspace. Strict offline disables checks. Deny private/host/metadata destinations, redirects and rebinding; bound responses. Explicit operator import of binaries. No direct worker egress. Test search/fetch, update notifications, privacy and security.

## M5 — Subscription-based cloud orchestration
Build optional Cloud agents image with official pinned Codex and Claude Code, restricted adapter and provider-specific credential storage. Verify current subscription eligibility, provider terms and supported authentication; no API credits mandatory. Provider-only egress, native tool restrictions, no private mounts; safe nested sandbox operation. Integrate Open WebUI and local delegation MCP with bounded local-only targets and tool scopes. No automatic paid fallback, recursive delegation or CLI updates. Support explicit local-only, local+web, hybrid and fully connected profiles.

## M6 — Validation and release preparation
Test outbound content review, background tasks, privacy, cross-container credential separation, direct and indirect network bypasses, local delegation reliability, resource consumption and subscription usage metrics where available. Compare local, cloud and hybrid workflows; measure rather than promise savings. Verify clean Fedora install, coexistence, repair with persistent data, backup/rollback, uninstall and licensing. No telemetry. Proposed first testing release 0.1.0; version subject to maintainer approval. Publish only after review and mandatory gates pass; optional unvalidated features remain disabled and documented.

## Later
Additional Linux distributions, AMD GPU profiles, optional conventional API providers, desktop integration and packaging. No automatic software downloads/updates.
