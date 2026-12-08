# Roadmap

Approved six-container, five-component architecture (three optional satellites: Development, Cloud agents and Connectivity); no pods. Milestones require test evidence; no replacement of existing personal stack before acceptance.

## M0 — Foundation (completed)
Consolidate four-component design, security, persistent-data recovery, subscription integration and acceptance criteria. Preserve GPLv3. Review foundation before implementation.

## M1 — Core (accepted for NVIDIA development, 2026-11-30)
Review exact upstream versions, image digests, provenance and licenses. Build independently pinned WebUI and inference images; inference supervisor runs Ollama and the allowlist proxy. Use a systemd target for the two standalone services. Test independent restart and API isolation. Rootless Quadlet, authenticated loopback UI, internal-only Ollama, explicit models/cache/UI volumes. CPU baseline and NVIDIA CDI profile, no silent SELinux relaxation. Operator model provisioning and read-only runtime model storage where compatible. Test local chat, vision, tool-call formatting, shutdown and offline networking.

## M2 — Execution (NVIDIA development validation passed, 2026-11-30; merged into main)
Build restricted Open Terminal image with preapproved Python, PDF/OCR, document tools and optional data/media profiles. Dedicated workspace, no GPU or internet, no unauthorized Core management API access. Test actual network isolation, resource limits, imports/exports, approved execution and denied package acquisition.

M2 R2 validated local agent tool calls, original filesystem attachments, byte-exact artifact downloads, document/data workflows and bilingual OCR, independent R1 service restarts, R2 revision rollback/reactivation and persistent chats/workspace. See [M2 evidence](docs/M2.md). Scope is the existing NVIDIA development deployment, not complete release-gate assurance.

## M3 — Lifecycle and software approval (in development; see [M3 status](docs/M3.md))
Extend the basic M1 lifecycle helper into the unified on-demand CLI and standard Quadlets; install/plan/dry-run, start/stop, status/doctor, repair one/all, backup, update/rollback, uninstall and scoped purge. No custom resident host daemon. Preserve data by default, detect collisions, retain approved local images and manifests. Implement approval-bound package requests and reproducible Execution derivative image build; test rejection, tampering, stale/replayed approvals, bypass paths, failure recovery and rollback. Manual downloads/application only; update checker integration follows M6.

M3.1 and M3.2 scoped validation completed; M3.3 transactional adoption accepted for the reviewed existing Fedora NVIDIA deployment (2026-12-02). Tested revision a8757a5, 293/293 CI tests, successful consolidated migration → rollback → migration retry, with manual application checks after rollback and retry. M3 was active at acceptance; portable installation and A06–A09 remain open. See [M3 acceptance evidence](docs/M3.md#m33-scoped-acceptance--closed-2026-12-02). See subsequent scoped M3.4 acceptance below.

M3.3-H: implementation and regression gate complete (2026-12-02, f0f5fbf; [310/310 CI tests](https://github.com/bugrakoc/AI-contained/actions/runs/46968025379)). See M3 evidence. Existing live acceptance remains tied to a8757a5; hardened revision has not been exercised on the live host. No architecture, image or resource-policy changes. M3.4 subsequently accepted.

M3.4 scoped acceptance complete (2026-12-03): [package-management evidence](docs/M3-package-management.md), 370/370 native and CI, real Python/APT acquisition, offline builds and disposable runtime validation. M3.5 cache lifecycle authorized; preserve reviewed images and evidence. No full A08 or activation acceptance.

M3.5 scoped acceptance complete (2026-12-04; explicitly accepted by maintainer): [cache lifecycle evidence and readiness review](docs/M3-cache-lifecycle.md#final-native-validation-and-readiness-review-2026-12-04), [444/444 CI](https://github.com/bugrakoc/AI-contained/actions/runs/47404035621), native cleanup/reuse/retirement/override/diagnostic gates passed, no blockers. No activation; older eligible bundles require explicit scoped cleanup, historical evidence protected, no hard aggregate quota. M3.5 closed at the tested scope. M3.6 authorized 2026-12-04 and in development: [lifecycle maintenance and candidate activation](docs/M3-lifecycle-maintenance.md). Native candidate review and Python/APT disposable qualification passed before simplification. M3.6-S authorized: remove unnecessary disposable recovery state and routine historical build reconstruction; reuse existing ownership and data-protection adapters. Consolidated simplification native gate passed at b3d44f9 (471/471, five verified candidates, two disposable smokes and approval rejection). Next: functional lifecycle management, not a new generalized transaction engine. M3.8 guided UX remains mandatory before release.

### M3 — Hardware-aware lifecycle
Adopt existing M2 data safely; generate manifests from reviewed artifacts rather than host-specific image IDs. Benchmark identical cold/warm inference workloads before adjusting RAM/swap budgets; measure load/prompt/generation time, memory pressure, refaults, swap, GPU usage and desktop responsiveness. Detect explicit CPU/NVIDIA mode, require CUDA accessibility and discovery for NVIDIA, test CPU and actual reboot/recovery, and design narrow persistent SELinux GPU access with explicit approval rather than silently persisting a host-wide boolean. Preserve old deployment and tested rollback images until replacement is accepted. Review pending base security updates, provenance, SBOM and license requirements; retain remaining release gates.

### M3 — CLI defaults and explicit overrides
Normal install, build, repair, update, and uninstall operations must have sensible safe defaults; no flags required for ordinary use. Automatically reuse a complete, matching verified failed-build bundle within retention limits, clean abandoned owned transient resources, and preserve persistent user data. Retain only the active image and one previous known-good rollback image per component by default, unless explicitly pinned; never remove resources still in use or not demonstrably owned. Proposed optional controls (names provisional): `--no-cache` (skip reuse and do not retain this operation's bundle), `--keep-cache` (retain verified bundle within configured limits), `--cache-max-age`, `--cache-max-size`, `--dry-run`, `cache status`, `cache clean`, and explicit `uninstall --purge-data`. Reject conflicting flags; report effective settings, retained resources and cleanup results. Overrides must not weaken isolation, bypass verification or grant authorization to download/install software implicitly. Noninteractive operation requires explicit approval of a specific reviewed plan; no blanket approval bypass. Test default workflows without flags, as well as each override, conflicts, and scoped destructive operations. Document defaults in CLI help and README.

### M3 — CLI progress feedback (minor UX addition; final integration)

Before M3 acceptance, add concise, flushed progress messages for long-running lifecycle operations, including migrate, rollback, builds, backup/restore, repair and updates as their implementations become available. Prefer named stages with completed/total counts where the total is known (for example, "[5/11] Archiving writable volumes"), and periodic elapsed-time activity messages during lengthy subprocesses or verification steps. Do not invent percentages or completion estimates for operations without measurable progress. Send progress to stderr, preserving machine-readable JSON on stdout and exact interactive approval boundaries. Report failures and containment status clearly, with sanitized diagnostic paths where appropriate; never expose credentials, private contents or raw sensitive command output. No changes to timeout, locking, approval, recovery or security semantics; no resident daemon. Test long silent steps, success/failure/interruption, redirected output and noninteractive previews. Schedule this as M3.8 integration/UX polish, after the current controlled migration test, not as a change to an in-progress transaction.

### M3 — Build cache and clean failure recovery
Use a dedicated rootless, installer-owned cache under `$XDG_CACHE_HOME/ai-contained` (fallback `~/.cache/ai-contained`), separate from persistent model, workspace, UI, and credential data. Acquire into a private staging directory; publish complete verified bundles atomically and key them by base image digest, platform and dependency-lock hashes. A retry may reuse a complete matching bundle only after rechecking its provenance metadata and archive hashes; incomplete, mismatched, or tampered artifacts are never installed. Reusing a bundle must not bypass explicit build approval or update policy.

Remove disposable containers, staging files and temporary build resources on success or failure (including handled signals). Keep at most one verified failed-build bundle by default, with provisional limits of seven days and 2 GiB; oversized bundles are not retained. Remove the bundle after a successful build unless the operator explicitly opts to keep a bounded cache. Keep bounded, sanitized diagnostic logs (provisional defaults: last three build logs, at most 30 days and 20 MiB total), with explicit paths and clear cleanup commands. Do not retain secrets in logs or cache. Apply age/size cleanup during subsequent CLI invocations, not via a background daemon; provide explicit cache status and clean operations, and explain that an unused installer cannot automatically expire files. Use locks to prevent deleting resources of an active operation. Detect and report abandoned installer-owned resources after interruption, with safe scoped cleanup based on explicit ownership records and labels; abort failed operations and start fresh rather than resume or reconcile publication. Never infer ownership from a broad name prefix or globally prune Podman. Uninstall cleans installer-owned transient resources and cache by default while preserving persistent data and unrelated resources; destructive data purge remains separately explicit. Test failures, interruption, retry, successful cleanup, expiry, concurrent invocation, uninstall and coexistence with unrelated containers/images/volumes.


## M4 — Local development (OpenCode)
Build an optional, on-demand Development container with pinned OpenCode, Git, reviewed language toolchains and build/test tooling. Reuse the existing Ollama inference service through a dedicated, narrowly allowlisted local inference interface; no second model server or raw management API access. Keep the existing network-isolated Execution container and its private workspace unchanged. Provide explicitly scoped development repositories/worktrees, persistent build caches and separately managed development state; no broad host mounts, host credentials, engine sockets, private Core/Execution data or cloud credentials. Default-deny external runtime egress; acquire dependencies and software only through reviewed, operator-approved provisioning, reusing M3 lifecycle and package-approval principles. Preserve rootless Podman, SELinux, resource limits, independent repair/rollback and data-preserving uninstall.

Qualify local coding with Ornith 1.5 35B (initial candidate; compare Q6_K and Q5 variants, context/cache settings and inference/build memory pressure). Measure actual context capacity, tool reliability, correctness, regression tests, resource consumption and review/rework effort on representative tasks; do not assume benchmark scores or promised token savings. Begin with human-mediated task handoff and review: local implementation/tests, cloud or human architecture and final review. No automatic cloud orchestration, automatic commits to protected branches, credentialed pushes or unrestricted dependency acquisition in M4. Keep M5 subscription orchestration independent; define any future cross-agent integration only after qualification. Acceptance requires native functionality, lifecycle/data retention and demonstrated isolation.

## M5 — Subscription-based cloud orchestration
Build optional Cloud agents image with official pinned Codex and Claude Code, restricted adapter and provider-specific credential storage. Verify current subscription eligibility, provider terms and supported authentication; no API credits mandatory. Provider-only egress, native tool restrictions, no private mounts; safe nested sandbox operation. Integrate Open WebUI and local delegation MCP with bounded local-only targets and tool scopes. No automatic paid fallback, recursive delegation or CLI updates. Support explicit local-only, local+web, hybrid and fully connected profiles.

## M6 — Connectivity
Build optional Connectivity image with constrained search/fetch, quarantined downloads and metadata-only automatic update detection. No engine socket, cloud credentials or private workspace. Strict offline disables checks. Deny private/host/metadata destinations, redirects and rebinding; bound responses. Explicit operator import of binaries. No direct worker egress. Test search/fetch, update notifications, privacy and security.


The M5 scope is unchanged. Web-dependent integration and acceptance checks remain pending until M6; do not enable unimplemented Connectivity capabilities.

## M7 — Validation and release preparation
Test outbound content review, background tasks, privacy, cross-container credential separation, direct and indirect network bypasses, local delegation reliability, resource consumption and subscription usage metrics where available. Compare local, cloud and hybrid workflows; measure rather than promise savings. Verify clean Fedora install, coexistence, repair with persistent data, backup/rollback, uninstall and licensing. No telemetry. Proposed first testing release 0.1.0; version subject to maintainer approval. Publish only after review and mandatory gates pass; optional unvalidated features remain disabled and documented.

## Later
Additional Linux distributions, AMD GPU profiles, optional conventional API providers, desktop integration and packaging. No automatic software downloads/updates.

### M3.8 — Guided operator experience (mandatory release gate)

Routine installation, package maintenance, repair, update, rollback and
uninstall must offer guided human-readable workflows with safe defaults,
clear plans and explicit meaningful confirmations; users must not hunt
for or manually copy cryptographic hashes. Default to human-readable
output for interactive use; retain full structured plans, exact evidence,
and machine-readable JSON through an explicit --json mode. Present
recognizable resource names, scope, network access, impact, persistence,
and risk before approval. The interactive frontend may bind a concise
affirmative confirmation to the exact in-memory reviewed plan and fresh
approval internally; never auto-answer prompts or authorize a changed
plan. Recheck under the existing lock, preserve expiry, cancellation,
noninteractive exact-plan authorization, default-deny and audit evidence.
Combine only actions whose entire scope is already reviewed; newly
discovered risk or expanded authorization requires fresh explicit consent.
Use stronger, meaningful typed confirmations for irreversible data
deletion. Provide concise progress, actionable sanitized failures and
diagnostic export. Test normal user workflows on native Fedora without
manual hash copying; no release until usability and security gates pass.
M3.6-S brings forward concise confirmations for packages, cache cleanup and qualification. Existing exact plan rechecks, expiry and isolation remain mandatory. Older migration approval protocols remain unchanged until their guided UX work.
