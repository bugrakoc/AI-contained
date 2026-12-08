# Roadmap

Approved six-container, five-component architecture (Execution optional; Development, Cloud agents and Connectivity optional satellites); no pods. Milestones require test evidence; no replacement of existing personal stack before acceptance.

## Engineering policy — simple and secure

At each milestone, review proposed and existing mechanisms against the primary host-protection threat model and [design principles](docs/architecture.md#design-principles--simple-and-secure). Reuse proven mechanisms and upstream features, remove demonstrably redundant machinery when touched, and document concrete justification for additional services, state machines or abstractions. Prefer functional delivery, focused tests and usable defaults. Avoid speculative rewrites or hardening; the approved M3 subtractive initiative preserves essential outcomes, data, confinement and evidence rather than previous implementations. Revise requirements only with maintainer approval. Requalify any changed safety boundary before acceptance.

### Simplification priorities (2026-12-08)

- M3: In-flight M3.6 Execution qualification is complete. The maintainer approved all ten simplification decisions on 2026-12-08. Replace historical migration and dual lifecycle paths; simplify recovery, provisioning and cache; make Execution optional; retain enforced runtime security. See [approved scope and S1 plan](docs/M3-simplification.md).
- M4: Keep Development genuinely optional, reuse existing inference and extend the existing proxy for only required inference operations where practical. Use one approved workspace, straightforward toolchain profiles and operator-controlled dependency provisioning; allow agent-authored code and local build artifacts in the sandbox. No separate inference backend, orchestration platform or enterprise authorization system. Use a configurable inference endpoint for both same-device and approved LAN development; reuse the existing proxy and avoid a separate gateway service unless a demonstrated boundary requires it.
- M5: Prefer official subscription CLIs and upstream integrations; add a small bounded delegation adapter only if needed. Keep provider credentials and host access isolated, default to local processing, and disable unsupported or unsafe optional capabilities rather than build elaborate substitutes. Do not add centralized identity, generic agent routing frameworks, or custom DLP infrastructure. Retain disclosure safeguards and existing gates.
- M6: Reuse established search/fetch components, simple allowlists and explicit download/import approval; no generic network proxy, custom crawler, host daemon or enterprise network policy system. Metadata-only update detection remains distinct from acquisition/application.
- M7: Run practical native functional, isolation, recovery and release tests against the stated threat model. Consolidate repetitive evidence collection where possible; do not mark skipped mandatory checks as passes or expand scope merely to simulate enterprise threats.

## M0 — Foundation (completed)
Consolidate four-component design, security, persistent-data recovery, subscription integration and acceptance criteria. Preserve GPLv3. Review foundation before implementation.

## M1 — Core (accepted for NVIDIA development, 2026-11-30)
Review exact upstream versions, image digests, provenance and licenses. Build independently pinned WebUI and inference images; inference supervisor runs Ollama and the allowlist proxy. Use a systemd target for the two standalone services. Test independent restart and API isolation. Rootless Quadlet, authenticated loopback UI, internal-only Ollama, explicit models/cache/UI volumes. CPU baseline and NVIDIA CDI profile, no silent SELinux relaxation. Operator model provisioning and read-only runtime model storage where compatible. Test local chat, vision, tool-call formatting, shutdown and offline networking.

## M2 — Execution (NVIDIA development validation passed, 2026-11-30; merged into main)
Build restricted Open Terminal image with preapproved Python, PDF/OCR, document tools and optional data/media profiles. Dedicated workspace, no GPU or internet, no unauthorized Core management API access. Test actual network isolation, resource limits, imports/exports, approved execution and denied package acquisition.

M2 R2 validated local agent tool calls, original filesystem attachments, byte-exact artifact downloads, document/data workflows and bilingual OCR, independent R1 service restarts, R2 revision rollback/reactivation and persistent chats/workspace. See [M2 evidence](docs/M2.md). Scope is the existing NVIDIA development deployment, not complete release-gate assurance.

## M3 — Lifecycle and software approval (simplification scope approved; implementation not authorized)

M3.1–M3.5 scoped historical acceptance remains valid. The maintainer confirms M3.6 Execution qualification complete; final integrated evidence is recorded at [e1372f77](https://github.com/bugrakoc/AI-contained/commit/e1372f77c2f21ce15d603e97b74f847051357c66). This is not full M3 or release acceptance. Historical evidence: [M3](docs/M3.md), [maintenance](docs/M3-lifecycle-maintenance.md), [packages](docs/M3-package-management.md), [cache](docs/M3-cache-lifecycle.md), [portable validation](docs/M3-portable-validation.md), [distribution](docs/M3-release-distribution.md).

The [approved simplification specification](docs/M3-simplification.md) supersedes remaining original M3.6 requirements where explicitly revised. Preserve host isolation, user data and operator-only provisioning. Execution is optional (included by default; Core-only contains WebUI and inference). No automatic historical adoption; normalize existing development deployments once, after separate authorization.

| Phase | Scope | Status |
| --- | --- | --- |
| M3-S0 | Review and scope decisions | Approved 2026-12-08 |
| M3-S1 | Unified install, status, start/stop, repair, optional Execution | Await explicit implementation authorization |
| M3-S2 | Backup, restore, update, rollback, data-preserving uninstall | Planned |
| M3-S3 | Software provisioning and temporary cache simplification | Planned |
| M3-S4 | Delete retired machinery; consolidate CLI, tests, docs | Planned |
| M3-S5 | Disposable qualification and separately approved existing-deployment normalization | Planned |

Work on a dedicated branch after approval; no existing deployment changes before separate S5 approval. Use standard rootless Podman and Quadlet, explicit CPU/NVIDIA profiles, no silent host-policy changes, one lock and one desired configuration. No migration transaction framework, automatic intermediate-stage recovery or elaborate cache ownership and expiry. Report unknown residues; never globally prune or remove data without distinct approval. Protect current/previous approved images and necessary backups. Keep qualified recipes and material security reviews; final distribution provenance, licensing, registry acquisition and publication move to M7. Integrate M3.8 guided UX into S1–S5. No mandatory manual hash copying, no blanket approval or automatic download/update. Requalify changed boundaries before acceptance.

## M4 — Local development (OpenCode)
Build an optional, on-demand Development container with pinned OpenCode, Git, reviewed language toolchains and build/test tooling. Development is opt-in at initial installation, not merely at runtime: default to omitting it unless the operator selects it. An installation without Development must not acquire or build its image or toolchains, create its private volumes, provision its service or dedicated network/API path, or require it for ordinary Core/Execution lifecycle and use. Offer guided component selection at install and an explicit later add/remove workflow through the same approval-bound lifecycle interface; preserve existing data and deployment, with no Development data purge by default. Reuse the existing Ollama inference service through a dedicated, narrowly allowlisted local inference interface; no second model server or raw management API access. Support both same-device Development and a standalone Development-only installation on a second device on the same LAN, with an operator-configured inference endpoint. LAN inference is explicitly enabled on the inference host, off by default, and limited to the intended LAN interface/subnet and approved inference operations/models; use a revocable shared token and established encrypted transport (TLS or an operator-managed secure tunnel), not custom PKI or per-device identity infrastructure. Bound request size/context/concurrency; keep raw Ollama and management APIs inaccessible. Each device manages its own containers and persistent data, with no remote engine socket, shared filesystem requirement, distributed control plane, local model download or Core/Execution installation on the Development-only device. Development runtime may reach only the authorized inference endpoint, not arbitrary LAN hosts or the internet. No dependency on M5/M6. Keep the existing network-isolated Execution container and its private workspace unchanged. Provide explicitly scoped development repositories/worktrees, persistent build caches and separately managed development state; no broad host mounts, host credentials, engine sockets, private Core/Execution data or cloud credentials. Default-deny external runtime egress; acquire dependencies and software only through reviewed, operator-approved provisioning, reusing M3 lifecycle and package-approval principles. Preserve rootless Podman, SELinux, resource limits, independent repair/rollback and data-preserving uninstall.

Qualify local coding with Ornith 1.5 35B (initial candidate; compare Q6_K and Q5 variants, context/cache settings and inference/build memory pressure). Measure actual context capacity, tool reliability, correctness, regression tests, resource consumption and review/rework effort on representative tasks; do not assume benchmark scores or promised token savings. Begin with human-mediated task handoff and review: local implementation/tests, cloud or human architecture and final review. No automatic cloud orchestration, automatic commits to protected branches, credentialed pushes or unrestricted dependency acquisition in M4. Keep M5 subscription orchestration independent; define any future cross-agent integration only after qualification. Acceptance requires native functionality, lifecycle/data retention and demonstrated isolation.

## M5 — Subscription-based cloud orchestration
Build optional Cloud agents image with official pinned Codex and Claude Code, restricted adapter and provider-specific credential storage. Verify current subscription eligibility, provider terms and supported authentication; no API credits mandatory. Provider-only egress, native tool restrictions, no private mounts; safe nested sandbox operation. Integrate Open WebUI and local delegation MCP with bounded local-only targets and tool scopes. No automatic paid fallback, recursive delegation or CLI updates. Support explicit local-only, local+web, hybrid and fully connected profiles.

## M6 — Connectivity
Build optional Connectivity image with constrained search/fetch, quarantined downloads and metadata-only automatic update detection. No engine socket, cloud credentials or private workspace. Strict offline disables checks. Deny private/host/metadata destinations, redirects and rebinding; bound responses. Explicit operator import of binaries. No direct worker egress. Test search/fetch, update notifications, privacy and security.


The M5 scope is unchanged. Core cloud authentication, provider-only inference, Open WebUI integration and bounded local delegation must work without either Development or Connectivity installed. Web-dependent integration and acceptance checks remain pending until M6; report unavailable capabilities explicitly and do not enable unimplemented Connectivity capabilities.

## M7 — Validation and release preparation
Test outbound content review, background tasks, privacy, cross-container credential separation, direct and indirect network bypasses, local delegation reliability, resource consumption and subscription usage metrics where available. Compare local, cloud and hybrid workflows; measure rather than promise savings. Verify clean Fedora install, coexistence, repair with persistent data, backup/rollback, uninstall and licensing. No telemetry. Proposed first testing release 0.1.0; version subject to maintainer approval. Publish only after review and mandatory gates pass; optional unvalidated features remain disabled and documented.

## Later
Additional Linux distributions, AMD GPU profiles, optional conventional API providers, desktop integration and packaging. No automatic software downloads/updates.

### M3.8 — Guided operator experience (integrated into M3-S1–S5; mandatory M3 gate)

Human-readable plans, safe defaults, optional structured JSON, meaningful risk-based confirmation and scoped locking. Routine start/stop are direct operator actions; acquisition, installation, update, restoration and destructive operations require fresh scoped approval. Separate strong purge confirmation. Concise sanitized diagnostics and stderr progress without invented estimates. No approval of changed plans or weakened confinement. Qualify native workflows before M3 acceptance.
