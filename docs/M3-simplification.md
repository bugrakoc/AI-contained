# M3 simplification — approved scope and S1 implementation plan

Status: S0 scope approved; S1 accepted 2026-12-09 at 7ad238aa. S2 accepted 2026-12-09 within qualified scope; [qualification and remaining limits](M3-S2-qualification.md). S3 accepted 2026-12-09 within documented qualification scope; S4 not started. Review baseline: [e1372f77](https://github.com/bugrakoc/AI-contained/commit/e1372f77c2f21ce15d603e97b74f847051357c66). Maintainer confirms in-flight M3.6 Execution qualification complete; A06–A09 and release gates remain open.

## Approved scope

1. Retire M1/M2 migration as a supported product feature.
2. Replace dual lifecycle implementations.
3. Remove generalized migration transaction and continuation machinery.
4. Simplify backup and rollback.
5. Replace complex package orchestration; retain exact approval and isolation.
6. Retire elaborate M3.5 cache lifecycle; report unknown residues, never delete uncertain resources.
7. Preserve current runtime isolation and security adapters.
8. Defer final release distribution to M7; retain qualified recipes and material security review.
9. Adopt revised M3 roadmap, acceptance criteria and documentation.
10. Make Execution optional (included by default). This is the clearer wording for the approved "WebUI-only" option: Core remains WebUI plus inference.

Preserve necessary outcomes, not prior implementations. Historical evidence remains at pinned Git revisions. No generalized transaction engine, component framework or resident host daemon. S1–S5 require separate authorization; no existing-deployment changes before separately approved S5 cutover. Final distribution gates in M7. M4–M7 order unchanged.

## S1 detailed plan — one installation model

Goal: one local desired configuration and native systemd/Podman operations for Core+Execution and Core-only. Use a dedicated branch (proposed m3-simplification) after explicit authorization; keep main and live deployment unchanged until integrated acceptance. Temporary source coexistence is permitted only during replacement, not a supported dual runtime architecture. No automatic legacy dispatch or adoption.

### S1.1 — Configuration and resource scope

- Review lifecycle/preview.py, install_checks.py, portable_install.py, maintenance.py, artifacts.py, migration_diagnostics.py, migration_config.py and templates. Reuse only necessary narrow helpers; do not wrap legacy transaction code.
- Design a small private schema (JSON using Python standard library suggested), with explicit hardware profile, enabled components, immutable approved local image IDs, actual named volume mappings and secret references, not values. Reserve minimal previous-image field for S2 if necessary. No historical receipts, role ancestry or duplicated runtime inventory. Validate strict types, safe names, required dependencies, local ownership, no foreign resource reuse, and image existence/identity. Preserve all five mappings for the full profile; Core-only has its four Core volumes, no Execution workspace. Future normalization must use actual live mapping rather than guessed defaults.
- One authoritative desired state; render deterministic Quadlets from it, use Podman/systemd for observed state. Private XDG config/state, no agent-writable mounts; atomic same-directory replacement and one cooperative lock. Do not claim protection against malicious same-UID host code. Refuse unexpected managed source drift or incomplete publication. A minimal startup inhibition during incomplete config publication may be retained; no transaction journal or automatic replay.
- Use a static component mapping, not a registration database. Validate port/network collisions, local rootless engine, SELinux, CPU/NVIDIA profile, GPU/CDI prerequisites. No sudo or silent host policy change.

### S1.2 — Make Execution optional

- Default install Core+Execution; explicit Core-only profile. Core-only keeps filtered inference, authenticated loopback WebUI and private Core networking. No Execution acquisition/build requirement, container/unit, workspace, IPC service/socket/mount, or Execution API key creation. Existing unrelated resources are not adopted or deleted.
- Current WebUI Quadlet and target unconditionally depend on Execution/IPC. Render dependencies, mounts, secret references and target membership conditionally. Preserve installed-Execution configuration and enforcement.
- Current core/execution_webui_start.py unconditionally requires the Execution key, read-only IPC mount, socket, live schema and authentication. Design an explicit trusted startup mode with default full-profile behavior; never silently fall back when Execution is missing or unhealthy. Prefer reusing the same reviewed WebUI image/entrypoint with a narrowly scoped Core-only branch; verify actual standard image recipe before changes. In Core-only, disable machine/tool provisioning, relay, code execution, unapproved plugins, persisted config overrides, arbitrary connections and other denied APIs; keep applicable route/config guard protections. Do not assume disabling a single environment flag is sufficient. Review core/execution_guard.py, execution_config_policy.py, execution_http_policy.py and related policy tests; test persisted settings and direct API bypasses. Keep all full-profile checks unchanged. A changed WebUI image must be separately identified and qualified.
- Later addition of Execution is supported by target design; implement explicit add if small and safe in S1, otherwise complete in S2/S5 before M3 acceptance. No runtime toggle that grants provisioning authority. Removing an installed Execution service/data belongs to S2; retain its data by default.

### S1.3 — Lifecycle CLI and operations

- Proposed modules: lifecycle/config.py, host.py, install.py and narrow maintenance functions; names are illustrative, prefer fewer modules. Reuse existing templates and scoped checks, keep new path independent of migration registry and historical build reconstruction.
- Proposed CLI: install [profile selection], status, doctor, start [component], stop [component], repair [component], dry-run and JSON. Use human-readable defaults, exact local image selection from reviewed artifacts, concise approval on install/repair with fresh recheck under lock; routine start/stop are direct operator intent. No noninteractive blanket authorization; can initially reject unsupported noninteractive mutations. No runtime pulls or auto acquisition. Existing build artifacts are inputs, not S1 provisioning changes.
- Installation: preflight read-only, check collisions and images, review plan, lock/recheck, create only scoped resources, render/validate effective units, reload/start selected services, verify health and runtime security. Preserve preexisting data; never blindly remove on failure. Idempotent repeated install reports current state, refuses changed/foreign config rather than implicitly updating. Unknown partial state stops safely and reports manual repair/inspection, never resumes transaction or prunes.
- Start/stop use standard user systemd operations; ensure dependency ordering, no hidden activation of omitted components; independent WebUI restart does not unload inference. Repair only approved component and necessary dependents, with exact immutable images, existing volumes/credentials and no downloads. Refuse missing or changed data mappings, unexpected consumers or unsafe config. Recreate containers only, never delete named volumes. Full target repair supported. Report failed startup accurately and keep data; no automatic fallback.
- S1 excludes update/rollback, backup format replacement, restore, uninstall/purge, package workflows, cache deletion, historical normalization, release distribution and M4. Existing main commands remain available only at their current revision; do not promise compatibility from the new path.

### S1.4 — Tests and qualification

Add focused unit tests for schema, profiles, deterministic rendering, dependency selection, immutable images, dry-run no writes, collision detection, stale plan rejection, lock contention, failure reporting, missing image refusal, safe scoped resource operations and no migration-record dependency. Test full and Core-only startup behavior, no silent fallback, disabled machine routes/config mutation, stale persisted machine settings, prohibited runtime acquisition, no IPC/Execution secret in omitted profile. Preserve existing runtime-policy tests; new tests cover behavior, not retired implementation details.

Disposable Fedora CPU environment only after separate authorization for native mutations: install default and Core-only independently from approved local artifacts; verify rootless/SELinux, actual mounts/capabilities/network/no pulls, authentication, local inference with approved model, chat persistence, Execution tool/workspace persistence in full profile, no tool or machine access in Core-only. Exercise independent restart, start/stop, repair, repeated install, missing image, simulated interrupted configuration and failed health; verify unrelated resources unchanged, no data loss, no legacy records required. Check reboot/start behavior and startup inhibition. Run focused tests plus existing suite while code retained, report actual results; skipped mandatory checks are not passes. NVIDIA existing-host cutover is S5, not S1. If no native test access, report blockers and provide exact reproducible operator steps; do not claim pass.

### S1 exit gate

One implementation of ordinary install/status/start/stop/repair for both profiles, no historical transaction/registry requirement in new path, approved image identity and runtime confinement preserved, disposable qualification evidence and clear unresolved items. No existing deployment mutation. Maintainer reviews before S2. S4 removes superseded source/tests only after replacement coverage; S5 separately approved normalization inventories actual images/volumes/secrets and effective units, preserves backups and disables competing legacy startup. Do not release or merge unqualified replacement to main.

## Decisions still to validate

Schema/file names and exact module layout are engineering proposals, not mandates. Reuse existing WebUI image only if verified startup policy permits; otherwise qualify a changed image without weakening full-profile behavior. Native test environment availability, exact add-Execution sequencing, backup compatibility and final cutover procedure remain to be established. No implementation or tests performed by this planning commit.

## S1 implementation checkpoint 1 (authorized)

Implementation authorized by maintainer. Branch `m3-simplification` begins with pure desired configuration and profile rendering (`lifecycle/config.py`), plus explicit Core-only WebUI startup and machine-policy changes. No installer/lifecycle mutation is introduced in this checkpoint; old CLI and templates remain unchanged while replacement is built. A new reviewed WebUI image is required for Core-only; do not select an old full-profile image for that mode. Focused configuration and ASGI route tests added. Real pinned upstream startup, effective units, actual runtime isolation and native workloads remain unqualified. S1 is not accepted; no main merge or existing deployment changes.

## S1 implementation checkpoint 2 — unified lifecycle candidate

The temporary development entrypoint `python3 -B -m lifecycle.s1` adds fresh install preview/apply, status/doctor, start/stop and repair for both profiles, using one desired configuration, standard Quadlets, a single cooperative lock and a simple startup permit. A stable installation ID labels newly created volumes; no transaction lineage. The entrypoint refuses preexisting project resources rather than adopting them. Existing build receipts and reviewed vendor drop-in/network check helpers are reused as transitional low-level code (no migration record or journal is read). S4 will remove remaining obsolete imports and CLI duplication. S1 selects explicit local image IDs during development; final guided selection remains outstanding. No software downloads or data deletion. Unknown partial installation or stopped-container residue requires manual inspection, not automatic cleanup. Add/remove Execution after installation is deferred to S2/S5. Source/loaded-unit checks and structural runtime probes require native Fedora validation, including generator behavior, start/stop dependencies, app authentication, Core-only machine denials and actual inference. No existing deployment authorization. Do not run against the migrated installation.

## S1 native qualification checkpoint — 2026-12-09

Both profiles passed fresh installation, routine lifecycle, independent repair, reboot and recovery on disposable Fedora CPU accounts. See [S1 qualification](M3-S1-qualification.md) for exact artifacts, observed evidence, the narrowly updated Execution dependency lock and remaining limitations. No lifecycle implementation changes during native testing. Do not treat this as full security, model-tool, GPU or release qualification. Maintainer review and final CI are pending. Main and the existing NVIDIA deployment remain unchanged; S2 requires explicit authorization.

## S2 native qualification checkpoint — 2026-12-09

S1 was subsequently accepted and S2 authorized. S2 tested lifecycle scope passed in both disposable CPU accounts; targeted diagnostic corrections and 666-test CI passed. See [S2 qualification](M3-S2-qualification.md) for exact revisions, test evidence and unresolved gates. The maintainer accepted S2 within its qualified scope on 2026-12-09 and explicitly instructed that S3 must not start yet. Main and the existing NVIDIA deployment remain untouched.


## S3 authorization — 2026-12-09

Maintainer approved the revised subtractive S3 plan, superseding the earlier five-checkpoint proposal. See [M3-S3](M3-S3.md). No managed acquisition cache, package lifecycle or image-removal interface. S3.1 standard provisioning, S3.2 image customization, S3.3 qualification. Main, physical NVIDIA deployment, S4 and S5 remain out of scope.

S3.1 targeted standard provisioning qualification passed at 576e2c8f on disposable Fedora CPU accounts; see [native evidence and limits](M3-S3.md#s31-qualification--2026-12-09). S3 remains in development; customization and integrated qualification remain outstanding.

S3.2 targeted customization qualification passed at 20f01347, including Python-only, APT-only and combined offline construction and functional tests. See [S3.2 evidence and limitations](M3-S3.md#s32-qualification--2026-12-09). Integrated activation, rollback and failure retention still outstanding; S3 not accepted.

## S4 operator workflow and subtractive acceptance criteria

Maintainer approved the revised recommendation on 2026-12-09: finish S3.3 qualification first, then make S4 a genuinely subtractive milestone, not a cosmetic wrapper around engineering workflows. S4 implementation is not authorized yet. The temporary development CLI, verbose plans and multi-step confirmations exercised during S1–S3 are not the finished user interface.

- One ordinary entrypoint, `./ai-contained`, with concise human-readable defaults, optional JSON and explicit dry-run/diagnostics. Routine start/stop/status should be direct. Ordinary install/update/customize/add/remove/rollback/backup/restore/uninstall should be single commands with appropriate scoped confirmation; no mandatory --apply, manual hash copying, full image IDs, internal Python modules or uppercase confirmation phrases. Use simple y/N for ordinary approvals; retain distinct strong confirmation for destructive purge if supported.
- Automatically choose reviewed standard artifacts and immutable image identities, with clear selection when ambiguity materially matters. Select standard base automatically for customization; integrate acquisition, offline build, verification and ordinary deployment into the requested operation. Keep low-level diagnostics available without making them routine prerequisites. Example command shape: `./ai-contained customize execution --apt tree --python humanize`. Exact public command names/options may be finalized during S4. Install without Execution must not acquire/build it.
- Combine approvals wherever scope is already known. A single meaningful operator decision should authorize the explicitly requested acquisition/construction/deployment workflow, with a concise additional review only for material newly resolved dependencies or changed scope. If network metadata must be fetched before exact selection, make that authorized scope clear; never silently download, change reviewed inputs, or weaken confinement. Automatic hashes/signatures/identity checks remain; no routine separate build approval or manual hash review. No blanket approval of future unrelated operations. Do not conflate integrity with trust in arbitrary packages.
- Reevaluate remaining internal mechanisms against actual host-protection, data-preservation and recovery requirements. Delete retired migration, package lifecycle and managed cache machinery, unused wrappers and duplicated state/approval paths after replacement coverage. Prefer upstream functionality, fewer mechanisms and simpler failure behavior; do not retain sunk-cost code merely because qualified. Preserve rootless Podman, enforcing SELinux, controlled acquisition distinct from isolated runtime, offline construction, verified exact inputs, immutable selection, persistent data, necessary backup/rollback and refusal of uncertain destructive operations. No global pruning or implicit data deletion. Keep S5 normalization separate and approval-bound.
- Acceptance requires practical native demonstrations of the simple public interface (default and Core-only install, routine lifecycle, optional component management, customization, update/rollback, backup/restore and data-preserving uninstall/reinstall), regression coverage for material safety boundaries and concise documentation. Changed boundaries must be requalified; do not assume S1–S3 qualification proves modified workflows. No overall M3 acceptance on cosmetic CLI cleanup alone.

S3.3 integrated native qualification and regression verification passed within the documented scope on 2026-12-09. See [final S3 evidence and limits](M3-S3.md#s33-final-qualification--2026-12-09). Await explicit S3 acceptance and separate S4 implementation authorization. Remaining usability and internal complexity issues are S4 acceptance concerns; not waived by S3 qualification.

**Maintainer disposition (2026-12-09):** S3 accepted at qualified documentation revision `db19ee5f374f98b800f35153f970eaad515d701b`, with implementation `20f01347237d7e2e472995537d5814e74fbdd134`. All recorded limitations and revised S4 acceptance criteria remain in force. Explicit instruction: do not start S4 yet; prepare a handover for a new thread. S4 implementation requires subsequent authorization. No main merge, S5 work or physical NVIDIA deployment mutation authorized.

## S4 authorization and first deletion checkpoint — 2026-12-09

Maintainer approved the deletion-first plan after S3 acceptance. Work exclusively on `m3-simplification`; S5 and existing NVIDIA deployment changes remain unauthorized. Checkpoints: (1) retire old lifecycle code and extract necessary safety helpers, (2) reuse-first provisioning and build identity/staging, (3) integrated operation scope and locking, (4) public CLI and confirmations, (5) remaining cleanup and regression review, (6) disposable native qualification. This first source checkpoint removes the historical migration, managed cache and package orchestration paths, switches the entrypoint to the still-transitional replacement CLI, and retains archive, package validation and runtime policy checks. Release rehearsal and remaining obsolete builders/scripts are reviewed in subsequent cleanup; no claim of S4 completion or native validation. All historical source and evidence remain accessible at the accepted S3 baseline `1b51a31f91e9550ba76820d545996aaf1fa96e09`. Do not delete historical host resources or normalize deployments.

S4.2 first implementation: reuse-first scan of locally verified standard and customized receipts, matching reviewed recipe/lock inputs rather than historical CLI hashes. No base pull or package download for eligible existing images. Distinct resolved inputs are not silently chosen. Regression and native qualification pending; staging and obsolete build entrypoints remain for subsequent cleanup.
