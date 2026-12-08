# Acceptance tests and evidence

Record exact commit, pinned artifacts, platform, commands and sanitized evidence. Mandatory skipped tests are not passes. Use synthetic private data and disposable credentials where appropriate.

| ID | Gate | Test |
| --- | --- | --- |
| A01 | M1 | Rootless Core, SELinux enforcing, capability and mount restrictions, only authenticated loopback UI published; separate namespaces and mounts, GPU only on inference, raw Ollama loopback inaccessible from WebUI, allowlisted inference API accessible only on the private network. |
| A02 | M1 | No external network/host routes including IPv6, no runtime pulls, automatic dependency/model installs or plugin bypasses. |
| A03 | M1 | CPU/NVIDIA chat, streaming, vision, tool-call formatting; separate health checks, independent WebUI restart without unloading Ollama, inference restart and systemd target graceful shutdown; read-only model storage and writable cache behavior verified. |
| A04 | M2 | Execution has no GPU, private Core state, host files, engine socket or unauthorized Core endpoints; no direct or indirect internet. |
| A05 | M2 | Approved code/PDF/OCR/document tools work; autonomous package acquisition fails; resource limits and cleanup verified. |
| A06 | M3 | Install dry-run, idempotency, collision detection and no host changes without approval; existing stack untouched. |
| A07 | M3 | Repair each container and full stack from approved local images; verify volumes, models, caches, chats, workspace, manifests and eventually credentials retained; no pulls. Missing image fails closed. |
| A08 | M3 | Package approval binds exact plan; reject/no approval, replay, tampering, dependency drift and agent direct calls do nothing; approved image survives repair; rollback tested. |
| A09 | M3 | Explicit update downloads/applies reviewed artifacts; failed update restores compatible image/state; backup/restore and data-preserving uninstall; scoped purge separately confirmed. |
| A19 | M4 | OpenCode uses approved local model through restricted inference API; real repository edit/build/test workflow, meaningful regression checks, model/context and memory qualification; record review/rework and failure evidence. |
| A20 | M4 | Development isolation: deny raw management APIs, unauthorized Core/Execution/Cloud/Connectivity access, host/private mounts, credentials, engine socket, external egress and unapproved dependency acquisition; verify rootless/SELinux and resource limits. |
| A21 | M4 | Guided opt-in installation (default omit), clean installation without Development acquisition/build/service/volumes/network/API exposure, ordinary Core/Execution functionality and lifecycle without Development, explicit later addition without reinstall or loss of existing data, independent opt-in start/stop, verified approved image, scoped persistent repositories/caches, repair/update/rollback and data-preserving removal with separately approved purge; unchanged existing stack and no unapproved protected-branch changes or pushes. |
| A10 | M6 | Connectivity has no engine socket, private workspace or cloud credentials; search/fetch deny host/private/metadata addresses, redirect/rebinding bypasses and oversized responses. |
| A11 | M6 | Checker receives metadata only, cannot acquire executable artifacts or apply updates; strict offline disables checks; binary download quarantine and operator import verified. |
| A12 | M5 | Official subscription sign-in and persistent credential recovery; no paid API requirement or fallback; provider terms/entitlements reviewed. |
| A13 | M5 | Cloud provider-only egress, no general web, private volumes, web credentials or unauthorized Core API; separate provider credential access tested; native agent shell/tool restrictions and nested sandbox verified without weakening outer controls. |
| A14 | M5 | Delegation targets only authorized local models; bounded scope, iterations, time/output and retries; no recursion or paid delegation; local tools work without raw traces sent to cloud. |
| A15 | M5 | All four operating profiles verified; cloud and web separate opt-in; stopped optional containers and denied bypass paths; no silent mode switching. |
| A16 | M7 | Synthetic sensitive markers test initial cloud prompts, delegated responses, attachments, background tasks, history, logs and alternate outbound paths; required actual-content approval cannot be bypassed. |
| A17 | M7 | Measure local/hybrid workload reliability, latency, memory/VRAM, output quality and cloud usage where observable. No unmeasured savings claim. |
| A18 | M7 | Clean Fedora install, existing-stack coexistence, recovery, licensing and maintainer manual acceptance. |

Gate IDs are stable; A19–A21 are new M4 gates. A10–A11 move to M6 and A16–A18 to M7. A15 retains its M5 scope; web-enabled profile checks requiring Connectivity remain open until M6. Historical evidence below retains its original scope and numbering.

If cloud disclosure controls or internal API/egress restrictions fail, keep the affected functionality disabled. No claim of completed security assurance.

## M1 development evidence — 2026-11-30

See [M1 runtime evidence and limitations](M1.md). Final tested repository revision: `ab5c6af`. NVIDIA development regression passed on the existing Fedora 44 deployment, with maintainer accepted 2026-11-30 for NVIDIA development. A01: tested confinement, authentication, mounts, GPU separation and inference filtering passed. A02: tested IPv4/IPv6/DNS isolation and management-route denials passed; gateway all-port isolation and comprehensive bypass/package acquisition tests remain open. A03: NVIDIA inference, streaming, vision, synthetic tool call, health, persistence and independent restart passed; explicit synchronized shutdown passed. CPU profile and fresh install/import regression remain untested. These are scoped results, not complete passes of every broad release gate. At M1, A04–A18 had not been executed. Retain outstanding gates before public release.

## M2 R2 development evidence — 2026-11-30

See [M2 evidence](M2.md). Tested R2 build source 9cf7c22 with GPU smoke fixture correction 1a32e51; lifecycle helper tested at e1b68a8 (28/28 unit tests). Exact running image IDs recorded in M2 evidence. Operator confirms Skills was enabled in successful native list/read chat and conversation history remains accessible after revision rollback/reactivation. A04: tested rootless Execution network=none, only loopback, no GPU/engine/private Core mounts, direct inference access denied, dedicated IPC/auth, restricted reviewed machine paths and configuration; these checks do not prove absence of every indirect bypass or upstream vulnerability. A05: approved tool suite smoke tests and real spreadsheet/CSV/PDF/OCR, original file integrity, persistent outputs and resource limits passed within tested workloads; no runtime package installation/network attempts in agent traces, offline runtime and pinned build policy tested. R1 independent restart tests and R2 revision roundtrip passed, six artifact hashes and Execution identity unchanged. OCR raw Izmir versus corrected İzmir discrepancy and inference reclaim pressure documented. No claim of exhaustive package bypass/resource exhaustion testing. M2 development validation passed and merged via PR #2; CPU, fresh install, full reboot, generalized lifecycle, base security updates/provenance and broader release security gates remain open. A06–A18 remain outstanding except overlapping scoped development evidence.

## M3 scoped development evidence

See [M3 evidence](M3.md). M3.1 (17a6de5), M3.2a (4f86fbe) and M3.2b.1 (21dc888) passed scoped operator tests (34, 40, 46 tests respectively), including read-only discovery, deterministic previews, both-profile collision detection and isolated Quadlet generation. Actual standardized installation, approval, repair, package installation, rollback and backup remain untested. No complete A06–A09 pass.

### M3.3 consolidated migration evidence — 2026-12-02

Scoped NVIDIA development acceptance, not a complete release-gate pass. See [M3 acceptance evidence](M3.md#m33-scoped-acceptance--closed-2026-12-02). Tested revision a8757a5, CI [46956013399](https://github.com/bugrakoc/AI-contained/actions/runs/46956013399) 293/293 tests. Approval-bound consolidated migration, rollback (7/7 stages) and migration retry (11/11 stages) succeeded on the reviewed existing deployment, using the current restored volume mapping on retry and a fresh verified recovery reserve. Operator confirmed conversation history, local models, actual inference, Open Terminal commands and workspace files after rollback and final retry. M3 alone healthy/permitted with startup fences and no pending journal step. This adds scoped adoption/approval and backup/rollback evidence relevant to A06/A09; it does not close them. General fresh install, repair, package approval, update/uninstall/purge, CPU migration and reboot, portable provenance and remaining security gates are outstanding. No complete A06–A09 pass. M3.4 not started.

### M3.3-H hardening evidence — 2026-12-02

Implementation and regression gate complete at `f0f5fbf`: [310/310 CI tests](https://github.com/bugrakoc/AI-contained/actions/runs/46968025379), including 17 new hardening tests and all prior regressions. See [M3 evidence](M3.md). Explicit runtime checks, failure/containment reporting, guard and journal diagnostic status, shared lock contention, retired legacy mutation entry points, path/archive diagnostics and advisory memory reporting. No new live Fedora migration or rollback performed; the existing live acceptance remains at a8757a5. A06–A09 and broader release gates remain open. M3.4 awaits maintainer direction.
