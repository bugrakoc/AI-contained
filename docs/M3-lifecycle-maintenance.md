# M3.6 — Lifecycle maintenance and candidate activation (in development)

Maintainer authorized M3.6 on 2026-12-04 after scoped M3.5 acceptance.
Baseline: 750e062f2f6f76e89ee7cc82d619aeb861efa022 (M3.5 closeout;
444/444 exact implementation CI, last full native 442/442). Historical
acceptance is unchanged. M3.6 is not a release or permission to mutate the host.

## Implementation sequence and gates

1. **Candidate review and qualification.** Reuse historical build evidence,
   verified package/cache receipts and the canonical lifecycle lock. Verify
   exact local image ID, candidate tag, platform, inherited runtime image
   configuration and ownership where available. Preserve old receipts.
   Separately qualify candidates with disposable, confined smoke tests on
   synthetic data, no production volumes, no network or GPU, exact image
   identity and durable validation evidence. No activation based solely on
   build receipt, tag, smoke test or mutable label.
2. **Maintenance transaction model.** Design independent lifecycle records
   that bind the actual current deployment, effective unit policy, image
   identities, persistent volume mapping, prior known-good state and exact
   operator approval. Preserve M3.3 migration and rollback evidence. Define
   interaction with existing migration guard, status and rollback commands
   before changing a unit. Fail closed for incomplete or foreign state.
3. **Backup and restore.** Explicitly reviewed scope, free-space check,
   quiescence, safe archive/inventory verification, restoration to fresh
   volumes, no overwrite of current user data. Preserve original data and
   prior recovery material. Clearly distinguish model storage, credentials
   and writable data in the plan. Do not imply untested backup coverage.
4. **Candidate activation, repair, update and rollback.** Offline local
   operations by default; network/software acquisition and application
   are separately approved. Revalidate exact plan under lock, fence before
   risky transitions, preserve unaffected components and validate actual
   runtime policy/health. Record intent durably before mutation; abort and
   contain on failure, no automatic resumption or recovery. Offer separately
   reviewed rollback with known-good images/configuration and verified
   data recovery; never silently discard post-activation writes.
5. **Data-preserving uninstall and retention.** Prove ownership and absence
   of consumers before removal. Retain active and previous known-good
   artifacts and explicitly pinned/recovery resources; do not globally
   prune. Preserve all user data by default. Purge, if implemented, is a
   separately reviewed destructive action. Historical evidence protected.
6. **Regression and native gate.** Keep all existing tests. Cover drift,
   tampering, expired/replayed approval, concurrent invocation, failure at
   each mutation boundary, interrupted rollback, unrelated containers,
   persistent data, repair and uninstall. Group native tests where safe.
   Use disposable resources first and request explicit operator approval
   for deployment changes. No acceptance before applicable gates pass.

M3.7 hardware/resource/SELinux work and M3.8 guided UX remain separate.
No automatic downloads/updates, root privileges, host package or SELinux
changes, new daemon, global prune, main merge or release.

## Checkpoint 1a — read-only local candidate review

```sh
./ai-contained candidates
```

This command produces JSON, exits nonzero on reported blockers, and holds
the same cooperative lifecycle lock as package/cache maintenance. It checks
the existing reviewed M3 base and active-or-completely-stopped deployment
prerequisites, invokes the existing cache inventory verifier (including
disposed archive receipts), and inspects only exact retained completed
candidate references. Both immutable ID and tag must resolve to identical
image inspection and inherited configuration. Candidate provenance labels
must match the build plan. Managed builds require an exact unique published
journal and matching ownership label. Older verified historical receipts
without a journal are distinguished as historical-receipt-only, not granted
new ownership. Missing or ambiguous evidence is not repaired automatically.
Unbuilt and retired slots without build receipts are not candidates.
No package execution, container creation, image pull, activation, deletion,
service start/stop, or modification of retained evidence. The lock can create
its ordinary private synchronization file; the report does not change
deployment or cache contents.

A verified result means only local identity/configuration correspondence,
not a smoke test, independent attestation, runtime security proof or
authorization. All rows and the report explicitly keep activation_authorized
and runtime_validated false. The historical package evidence reconstruction
is intentionally limited to the original reviewed local base; generalized
portable lineage is still open. The existing same-UID cooperative trust
boundary applies. No use of this report as an approval token.

Initial code and eleven added regression cases are committed on
m3-lifecycle. Exact-revision CI and native read-only compatibility are
pending; no host validation or state changes performed in this checkpoint.
