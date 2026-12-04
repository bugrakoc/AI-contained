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

Initial code and eleven added regression cases passed 455/455 at
378ef27 ([CI run 47406281150](https://github.com/bugrakoc/AI-contained/actions/runs/47406281150)). Documentation revision 618b4e8 CI also passed. Native read-only compatibility remains pending.

## Checkpoint 1b — explicit disposable qualification (implementation)

```sh
./ai-contained candidates
./ai-contained qualify SLOT_SHA256
./ai-contained qualify SLOT_SHA256 --apply
```

Select the exact slot from the verified candidate report. Preview is
nonmutating; apply requires a fresh interactive approval for the complete
sealed plan (ten-minute challenge, no saved or blanket approval). The
plan binds the current migration transaction, immutable candidate,
both retained receipt digests, exact reviewed package lock, container
policy and probe/controller source hashes. Recheck under the canonical
lock before creating the unique disposable container, before starting
it and after removal. Do not use a running agent to supply approval.

The fixed generic probe checks rootless runtime identity/capabilities,
read-only application paths, loopback-only networking and routing,
absence of known management/GPU paths, installed exact package metadata,
and Open Terminal health, authentication, disabled features and synthetic
IPC command execution. Python metadata is checked in the package venv;
APT checks exact installed metadata and the lock receipt plus dpkg audit.
No arbitrary operator or agent scripts, package import/functional test,
real user data, production credentials, host binds, image pull or service
mutation. A generic smoke cannot establish arbitrary package safety,
complete inventory equivalence, full runtime confinement or production
readiness. Package-specific functional tests and live deployment
validation remain separate gates.

The host creates a named container with an attempt label, records its
exact full ID, checks container identity, effective inspected policy
(including memory, swap, PID bounds, no published ports, read-only root,
SELinux label and allowed tmpfs mounts) before start, and runs the fixed
probe with a 180-second bound. No raw candidate output retained. Normal
completion is re-inspected and only the exact stopped container is
removed without force or volume deletion. Verify its absence and
recheck inputs before publishing terminal evidence. Failed completed
probes receive a failed receipt, not a pass. Timeout, signal, ambiguity,
unexpected policy, or failed cleanup retains the attempt and any
container for explicit inspection; do not retry or manually remove
resources to bypass an unresolved attempt. No automatic resume or
forced cleanup. A separate scoped abandoned-qualification recovery
workflow is still required.

Journal location: `$XDG_DATA_HOME/ai-contained/backups/qualifications-v1`
(default `~/.local/share/ai-contained/backups/qualifications-v1`), separate
from M3.5 cache and historical migration receipts. Durable exclusive
intent, container identity and terminal records; verified terminal
history and absence of recorded containers required before another
qualification. This local evidence is not independently signed or
protected against malicious same-UID host code. A passing terminal
receipt remains non-authorizing and does not set runtime_validated.
Candidate listing remains read-only and does not yet aggregate those
receipts into activation eligibility.

Native validation is required for actual Podman inspection fields,
container start/exit behavior, resource limits and both ecosystem
probes. Do not treat mock tests as native evidence. No maintenance
transaction, activation, update, repair, backup/restore, uninstall,
host changes or release performed by this checkpoint.

Implementation regression gate: 467/467 passed in 17.076 seconds at
33ae49aa66fe99ed084e8e92b5d0061c89b15b39 ([CI run 47407307266](https://github.com/bugrakoc/AI-contained/actions/runs/47407307266)).
Twelve new tests cover approval, drift, inspected policy, cleanup, interruption,
and terminal history. Native read-only candidate review and disposable Python/APT
qualification remain pending; no deployment authority granted.

### Native candidate review checkpoint (2026-12-04)

At de9afa5, native regression passed 467/467 in 10.939s, but the
candidates CLI failed with UnboundLocalError at line 368: redundant
execution_build import in the cache branch shadowed the module-level
binding. Fixed at 0373bec; added actual candidates and qualify dispatcher
regressions at cc6cb925faf8d9b665a177f6975ce88eef9fea3d.
Exact-revision CI run [47407877095](https://github.com/bugrakoc/AI-contained/actions/runs/47407877095)
passed. Native 469/469 in 10.356s at cc6cb92; candidates report verified
all five local candidates, zero blockers, two historical and three
published-journal builds, including two disposed-archive receipts.
Deployment stopped; transaction d3c3fae228764cf1aa2d82248531fd50,
plan 05204d189ec9965dfa9793a5bd4fa571095634aae6db6a62af83cfa1f247cfe8
unchanged. No activation or runtime qualification yet.
Next native gate: individually approved disposable smoke of the managed
Python slot 6c005d64d6a89d741f748053c6e240ea8ed5b531e04c6bd361388a5008c7b5f0
and APT slot a497fa0cd273ac9f9c3a160d3356302a7404023b34b8f2600283bd81a0cd2cb9.
Stop on any failure; retain attempt evidence. No live deployment startup.

### Native disposable qualification checkpoint (2026-12-04)

At de07697652841ceed2e52b9be80234174d3633ec, the maintainer reported
successful individually approved Python and APT smoke tests on Fedora
with the deployment stopped. Both used managed candidates with disposed
archive receipts, passed the fixed probe, and reported exact disposable
container removal.

| Candidate | Package | Attempt | Terminal receipt SHA-256 |
|---|---|---|---|
| 152c898693f35ff3f3b5f029e8e9dcd27f3676de36043854f457823f57a4b0ea | humanize 4.17.0 | 4e1d06677eff0c9a6a3683e6e61670df | 086175db5b0b904ae68afbcb92da7acae147f1509d508b107d120ae81e33c41a |
| 4fc6cab66baaa8448f89af6cb6c5b4d56daa886ea93c941358025a7d727d507e | tree 2.2.1-1 | 2d678aa7686bcf4599d6c894fc9d7af2 | 24ab0c906e1162e5526cb5b1254a8496edd798d76ff8381b13c6b60780b26f1b |

Both receipts report outcome passed, container_removed true,
activation_authorized false, runtime_validated false, and
independent_attestation false. This closes the native happy-path smoke
gate for the two selected candidates, not interrupted-operation recovery,
full runtime validation or activation. Evidence is from maintainer-provided
terminal output, not direct host access.
