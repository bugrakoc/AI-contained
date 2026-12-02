# M3 migration workflow — product integration

## Scope and evidence

The historical controlled M2 → M3 → M2 test and the subsequent consolidated migration → rollback → migration retry have passed on the reviewed existing Fedora NVIDIA deployment (2026-12-02; a8757a5, 293/293 CI tests). See [M3 acceptance evidence](M3.md#m33-scoped-acceptance--closed-2026-12-02). Retain the security mechanisms and exact data-preserving rollback semantics demonstrated on the operator's Fedora host. Development commands and historical approval constants remain regression fixtures; the consolidated interface is still restricted to reviewed local lineage. This contract is not a claim of portable or production-ready migration.

M3.3-H implementation and regression gate passed at f0f5fbf (310/310 tests); see [M3 evidence](M3.md). Hardened host lifecycle code has not been exercised on the live deployment. Use consolidated commands; superseded shell mutation entry points are retired on this branch. The lock is cooperative, not a barrier against an older checkout or direct host commands.

## Operator interface

- `ai-contained migrate`: discover the active installation, present a compact exact plan with image provenance, writable volumes, backup location/capacity, expected downtime, GPU requirements and rollback effects. Obtain explicit approval before mutation. Recheck under lifecycle lock. Execute preparation, backup/restore verification, fenced staging, activation and validation as one coordinated operation, with durable intent before each mutating stage.
- `ai-contained rollback`: identify the current transaction and its recorded recovery class; show exact data and service effects, obtain approval, stop/fence and recover the previous deployment with verified configuration and data. Do not restart old services automatically after an activation failure.
- `ai-contained status`: independently distinguish observed live health, on-disk guard integrity, transaction integrity, active transaction, pending step, recovery availability, retained data, and next supported review. Never expose secret values. Corruption, guard drift or failed observations require inspection; a supported rollback review is not authority to mutate. A completed rollback may retain a pending step in its historical forward journal.

No auto-updates, host provisioning, persistent SELinux changes, service enablement, broad device access, destructive restoration or global cleanup.

## Transaction identity and data ownership

Replace single fixed m3-adoption directory with a private per-attempt transaction registry and exclusive transaction creation under the existing lifecycle lock. A stable active-transaction reference identifies only one in-progress attempt; archive historical receipts without moving, deleting or rewriting them. Bind every receipt to transaction identity, plan digest, predecessor identity where applicable, and exact approved source/artifact evidence. Derive approval digests from current reviewed plans, not compiled-in operator receipts. Verify provenance before trusting local image IDs; keep controlled historical local evidence separate from portable release provenance.

Discover the actual active writable named-volume mapping from reviewed Quadlet source and runtime mounts; validate supported local driver/storage paths, owner, options, namespace, consumers, permissions and all existing guard/effective policy. Models stay read-only and are not copied. Snapshot current active writable data after quiescence, regardless of its volume names. Allocate unique verified rollback reserve volumes for this transaction. Preserve prior originals and all earlier recovery volumes until a separate explicit retention/purge operation.

After rollback, the reserve becomes the live writable previous deployment. It is no longer a pristine backup. Retry must use that live mapping as its source and create a new backup/reserve/transaction. Never silently adopt the old M3-era volumes, merge divergent application databases or overwrite post-activation data. If the operator wants to recover post-activation changes, make that a separate reviewed data-recovery operation.

## Failure handling

Before any new-role write authorization, rollback can restore exact captured prior configuration and reuse unchanged original data after verification. After new-role authorization, assume writes are possible even if startup failed. Fence both roles, stop exact scoped units, prove quiescence, verify reserve, publish captured prior mapping amended only for verified reserve volume names, reload and verify effective policy before permitting legacy. Preserve post-attempt originals. Durable rollback substeps must identify exact already-completed publications and allow safe rollback of a known interrupted transaction without replaying an unverified mutation. Unknown or foreign state remains a fail-closed exception. No seamless automatic migration resumption across reboot is required.

## Implementation order and acceptance

1. Generalize transaction identity, durable receipts, active transaction selection, and explicit live volume mapping across inventory, storage, archive, configuration, guard, quiescence and runtime adapters. Keep existing controlled commands and historical evidence separate.
2. Connect reusable preparation/staging/activation and rollback coordinators; remove human interaction between routine internal steps. Preserve approval boundaries, source/artifact revalidation, failure containment and independent checks. Scope every host mutation to project user units and exact reviewed Podman resources.
3. Implement concise status and one migration approval workflow, including interrupted rollback handling. Validate synthetic fault injection at every mutating boundary, both before and after data-write risk, collisions, tampered receipts, changed volume mapping, unexpected consumers, reboot and partial rollback.
4. Run migration → rollback → migration retry in disposable isolated fixtures and then approved actual deployment with current active M2 mapping, preserving both historical and new data. Verify real CPU/NVIDIA runtime separately. No historical transaction reset or overwrite. Do not expose general migration as production-ready until these pass.

The successful controlled host test does not waive fresh install, portable artifact provenance, lifecycle repair/update/uninstall, package approval/cache, CPU regression or narrow SELinux policy gates. Do not add new user-facing development approval commands merely to reproduce already validated evidence.
