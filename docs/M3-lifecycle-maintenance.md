# M3.6 — Lifecycle maintenance and candidate activation (in development)

Maintainer authorized M3.6 on 2026-12-04 after scoped M3.5 acceptance.
Baseline: 750e062f2f6f76e89ee7cc82d619aeb861efa022 (M3.5 closeout;
444/444 exact implementation CI, last full native 442/442). Historical
acceptance is unchanged. M3.6 is not a release or permission to mutate the host.

## Current implementation direction — M3.6-S

Maintainer approved the principle: containers are disposable; user data is
not. Simplify the implemented routine workflows before continuing feature
development. Do not create a second general-purpose maintenance transaction
framework. Existing tested migration and cache receipts remain compatible
and protected; no broad rewrite of their on-disk formats.

1. **Finish simplification and validate as one batch.** Selected candidate
   qualification, local immutable base verification, narrow installer
   payload/recipe identity, concise confirmation, exact disposable cleanup.
   Keep the existing lock and fail closed on unknown ownership, unsafe
   mounts or changed approved plans.
2. **Finish functional lifecycle management.** Reuse the existing scoped
   Quadlet, volume, archive, health and guard adapters. Install, start,
   stop, repair, explicit update/activation and previous-known-good image
   rollback; retain one verified recovery backup before a data-risking
   change. Preserve active/pinned images, data and credentials; restore
   to fresh volumes before replacing any live mapping. Uninstall preserves
   data; purge is separate and explicit. Do not resume a failed disposable
   container or build. Do not discard post-update data silently.
3. **Consolidated native acceptance.** Test ordinary workflows, cancellation,
   failure and retry, unrelated-resource preservation, rollback and
   persistence. Batch native tests; prioritize actual isolation and
   data-safety checks over new generalized recovery protocols.

M3.7 hardware/resource/SELinux and M3.8 guided UX remain separate.
No automatic downloads/updates, root privileges, host package or SELinux
changes, new daemon, global prune, main merge or release.

## Checkpoint 1a (historical, before simplification) — read-only local candidate review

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

## Checkpoint 1b — explicit disposable qualification (historical implementation)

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

## M3.6-S — Simplified implementation (supersedes routine workflow above)

- Qualification creates a uniquely named/labeled disposable container and
  checks its exact image, identity and runtime isolation before start.
  It uses the shared expiring interactive approval and lifecycle lock.
  Normal and handled-failure paths remove only the exact verified disposable
  container, force-removing it if still running and isolated. Unknown or
  mismatched resources remain for manual inspection. No dedicated recovery
  journal, no resume, no terminal history prerequisite, no new durable
  qualification receipt. Existing qualification receipts are untouched.
- Qualification verifies only the selected retained package receipt and
  image, not the entire cache archive inventory or migration/deployment
  status. Unrelated unresolved ownership records do not prevent a new
  isolated smoke; invalid ownership evidence still blocks the review.
  No production data mounts, network, credentials, GPU or image pulls.
- Routine package operations and candidate review check the accepted local
  immutable Execution image (the existing accepted identity table),
  linux/amd64, component and build-plan labels, and runtime configuration.
  Historical Git reconstruction remains available for the existing
  migration/diagnostic paths, not required for routine package commands.
  This is local identity evidence, not independent build provenance or
  a portable fresh-install manifest.
- New Python/APT plans hash only their actual installer helper and recipe.
  Changing an unrelated CLI or cache implementation file no longer changes
  the recipe identity. Existing receipt files are not edited, and existing
  builds remain visible; new acquisition plan identities differ from
  pre-simplification plans, so old unbuilt slots are not silently reused.
- Package operations, cache cleanup and qualification now request the
  displayed action word rather than a copied digest and nonce. Full plan,
  expiry, interactive-only confirmation and locked plan recheck remain.
  Older migration and historical helper workflows keep their previous
  approval protocol; full guided UX remains M3.8.
- M3.5 cache ownership records still bind actual host staging directories,
  archive files and image IDs. Retain their tested formats and existing
  scoped cleanup checks for now; unlike a pure smoke container, these
  stages have host binds. Do not add further recovery state machines.
  Unknown resources stay untouched. No new journal schema or bulk
  migration of historical evidence is introduced.

Native test evidence before simplification: 469/469 and two successful
disposable qualification receipts (above). The simplified implementation
requires a consolidated native gate. It has not activated any candidate,
modified persistent volumes, or completed M3.6.

### M3.6-S — Consolidated native gate (2026-12-04)

Maintainer terminal output at b3d44f98f2a0a4da904443e3edfd60f56f6ebef8:
471/471 tests twice (10.347s and 10.315s), all five existing candidates
verified, zero candidate-review blockers, deployment stopped. An incorrect
QUALIFT confirmation was rejected; fresh retry with QUALIFY passed.
Both managed candidates (humanize 4.17.0 and tree 2.2.1-1) returned
outcome passed and container_removed true, activation_authorized false.
No new qualification journal or recovery operation was needed. This
validates the simplified disposable happy path and approval rejection,
not native interruption cleanup or fresh package acquisition/build after
the plan identity change. Those package paths remain in the next
consolidated functional lifecycle gate. Implementation CI
[47415658327](https://github.com/bugrakoc/AI-contained/actions/runs/47415658327)
passed 471/471; tested documentation revision CI
[47415763273](https://github.com/bugrakoc/AI-contained/actions/runs/47415763273)
also passed. Evidence is operator-provided, not direct host observation.

Simplification implementation and planned native gate complete; recommend
ending this pass and proceeding to functional lifecycle management.
Existing historical evidence retained, no candidate activation or full
M3.6 acceptance. No further generalized recovery work required for
disposable qualification.

## M3.6 — Routine lifecycle implementation (first functional batch)

For the existing accepted local M3 deployment, the following commands
preview by default and request the displayed short action word with
`--apply`:

```sh
./ai-contained start --apply
./ai-contained stop --apply
./ai-contained repair --apply
./ai-contained activate SLOT_SHA256 --apply
./ai-contained rollback-image --apply
./ai-contained backup --apply
```

Start, stop, repair and image changes use the existing lifecycle lock,
verified migration configuration, guard, quiescence, generated-unit
comparison and runtime validation adapters. Repair restarts the complete
stack with the current images; it does not download missing images.
A candidate is smoke-tested in a disposable container under the same
explicit activation approval, before the existing deployment is stopped.
Only the Execution Quadlet Image directive and a single previous-image
comment change, atomically, preserving all other source bytes and modes.
No independent maintenance journal, image deletion or data restoration.
An activation failure attempts scoped shutdown and exact source reversal
if stopped; it never starts a fallback automatically. An interrupted
operation may require a fresh stop/start or rollback-image; unknown
source or loaded policy blocks operation. Existing historical migration
rollback remains separate and must not overwrite a modified image
selection: `activate base --apply` explicitly restores the original
Execution source. Image rollback consumes the previous selection;
the accepted base is the fallback if no previous selection remains.

The active derivative and build base are separate: package plans continue
to build complete requested locks against the accepted base, not
cumulative modifications of the active derivative. Candidate listing
and package planning can recognize a verified active derivative.
Select the complete intended package set when replacing an image.
The status report identifies the selected and previous image.

Backup stops the current stack, creates one private uniquely named
manual-backup directory under the existing backup root, and reuses
the verified archive worker for four mapped writable volumes. It
publishes backup.json only after archive verification. No duplicate
restore reserve is created, and no prior backup is deleted. The
existing capacity check conservatively reserves restore space as well.
The model volume and secret contents are not archived; this is a local
writable-data backup, not full disaster recovery. A partial backup is
retained and must not be restored. Backup leaves the stack stopped.
Restore to fresh volumes, portable installation, explicit upstream
update, image retention and data-preserving uninstall remain to be
implemented. Native compatibility and live data-preservation tests
are pending; no production mutation performed by CI.

### First functional batch — native validation (2026-12-04)

Maintainer-provided Fedora terminal output at
175e19ae8909fd2c56b9dba41e91abc9edb27354 reports 490/490 regression
tests (10.820s), a verified writable-volume backup from a cold stopped
and fenced deployment, successful disposable qualification and removal,
activation of Python humanize 4.17.0 (functional import printed 12,345),
repair, previous-image rollback, stop and start. Every applied operation
reported passed. Final status: three healthy M3 components, legacy
inactive, original Execution source selected, previous image null,
rootless Podman, SELinux Enforcing, verified guard/transaction integrity,
no observation errors. All reported volume mappings were unchanged.
The original configuration digest was restored after image rollback.
Runtime validation reported authenticated WebUI-to-Execution access,
mount, network/security, NVIDIA health and model inventory checks passed;
actual model generation was not tested. Backup verification does not
establish restoration success or independently compare application data
before and after all operations.

The reboot exposed two inherited migration prerequisites inappropriate
for routine maintenance: GPU readiness for offline backup/stop and an
active retained network service while stopped. Both were corrected;
migration defaults remain strict. The operator explicitly restored the
temporary container_use_xserver_devices boolean for NVIDIA startup;
container_use_devices remained off. No permanent SELinux change.

Retain manual-backup-0yjqci2a for the restore test. Fresh package
acquisition/build under simplified plan identities, APT production
activation, restore, portable install, upstream update, image retention
and data-preserving uninstall remain unvalidated or unimplemented.
CI [47419507173](https://github.com/bugrakoc/AI-contained/actions/runs/47419507173)
passed. This is a successful first functional batch, not full M3.6
acceptance. No additional native rerun of these happy paths is needed
before implementing the remaining functionality.

## M3.6 — Local restore and reversible application removal

Implemented on the accepted migrated installation (not a portable fresh
installer). A verified local backup is restored into a newly named and
labeled set of four writable volumes. The model volume and existing
secret names are reused, not restored from archives. Archive size/digest,
member safety, namespace, empty targets, ownership and restored inventory
are checked. Restore does not stop or remap the current deployment.
A failed restore retains only any newly created partial volumes for
inspection; no successful selection receipt is published and a fresh
attempt is possible without replaying the failed operation.

```sh
./ai-contained restore manual-backup-0yjqci2a --apply
# Use the restore_token or select_command printed on success:
./ai-contained select-restore RESTORE_TOKEN --apply
./ai-contained select-restore original --apply
```

Selection is explicit, stops/fences both roles, verifies the local
complete volume set and ownership, changes only the exact writable
volume directives, and validates the restarted runtime. The original
volumes are preserved. Previously selected data can contain newer
writes, so selection does not re-extract its backup or require it to
remain byte-identical to the initial archive. A handled startup failure
attempts exact source reversal without automatically starting a
fallback. Power loss during multi-file source replacement can leave a
mixed configuration that fails closed; no generalized recovery journal
or automatic repair is introduced. Backups use the currently selected
mapping; the historical migration registry is unchanged. Historical
migration rollback requires returning to its original mapping and
Execution selection first.

```sh
./ai-contained uninstall --apply
./ai-contained reinstall --apply
./ai-contained start --apply
```

Local uninstall is deliberately reversible: stop and fence the
deployment, preserve a single private snapshot of its reviewed sources,
remove only the six M3 application source files, and reload the user
manager. Retain the legacy configuration, bridge, startup fences,
persistent volumes, secrets, local images, installer cache, and backups.
Reinstall publishes only absent reviewed files, refuses foreign bytes,
verifies effective policy, permits the new role, and leaves it stopped.
This is not a complete historical footprint removal or a data purge.
Status reports the detached installation and directs the operator to
reinstall; historical migrate/rollback is blocked while the snapshot
exists. No deletion of data, credentials, or images is implemented.

Source regression CI: 499/499 at 021fa05618a6d18e4c3ef749ea1c8ac9afb5176e
([run 47421836372](https://github.com/bugrakoc/AI-contained/actions/runs/47421836372),
16.371s). New native restore, selection, uninstall and reinstall checks
remain pending. Portable fresh installation, upstream update and image
retention remain open, as do the final native APT activation and fresh
package acquisition/build gates. No release or milestone acceptance.

### Second functional batch — native validation

Maintainer-provided Fedora output at bdd1d7113c9e0a3507d67c6c9112b7863bfb9862:
499/499 source tests (10.437s), verified restore of the existing
manual-backup-0yjqci2a into four fresh writable volumes, successful
explicit selection of restore token 21e282e8ef56c9af29165986, successful
switch back to the original mapping, reversible local uninstall,
reinstall, and start. All applied commands reported passed. Final status
reports the original Execution image and original live volume mapping,
three healthy new-role services, inactive legacy services, rootless
Podman, SELinux Enforcing, verified guards and transaction, no
observation errors. The original configuration digest was restored.
The model volume was reused; no data deletion was requested. The fresh
restore set remains retained. Runtime health, mount, authenticated
execution, network/security and NVIDIA probes passed; the transcript
does not establish manual application-level inspection of restored
conversations or workspace files, or actual model generation.
Keep these distinctions in the final validation record. No additional
happy-path repetition is required before continuing implementation.
Portable fresh installation, upstream update and image retention
remain open, along with remaining native package and application gates.

## M3.6 — Clean-host installation and explicit local image maintenance

The fresh-install path no longer requires M1/M2 data or historical Git
reconstruction. It uses one private local installation.json and local
offline-build receipts. The existing migrated deployment keeps its
previously validated path. This is a clean-host experimental path, not
a portable release bundle or independently attested supply chain.

On a separate clean Fedora host or disposable Fedora VM, as the normal
unprivileged deployment owner, with rootless Podman, Quadlet and SELinux
Enforcing already available:

```sh
./ai-contained pull-bases
./ai-contained pull-bases --apply
./ai-contained build-core
./ai-contained build-execution --portable --acquire
./ai-contained build-execution --portable --build-cached
./ai-contained artifacts
./ai-contained install --mode cpu --inference-image INFERENCE_ID \
  --webui-image WEBUI_ID --execution-image EXECUTION_ID
# Repeat install with --apply after reviewing, enter INSTALL and credentials.
./ai-contained start --apply
./ai-contained status
```

Base pulls use the currently reviewed pinned references and a separate
approval. Build commands retain their existing approved acquisition
and offline build semantics; successful new local builds save receipts
automatically. Existing historical build records are not rewritten.
The optional portable Execution cache slot is keyed by the current
acquisition plan rather than the historical single slot. Builds require
the pinned bases already present; install and runtime never download.
Administrator credentials go directly to the local Podman secret store
via stdin, signing and execution keys are generated, and no credentials
are printed. Installation initializes an empty read-only model store,
creates standard private local resources and reviewed Quadlets, verifies
the generated units, and leaves the deployment stopped. Startup reuses
the existing runtime security and authenticated WebUI/Execution checks;
an empty model inventory is permitted on a clean installation. No real
inference is tested by these checks.

The fresh manifest supports status, start, stop, repair and writable
volume backup, and explicit image selection:

```sh
./ai-contained update COMPONENT NEW_IMAGE_ID --apply
./ai-contained rollback-image --component COMPONENT --apply
./ai-contained remove-image OBSOLETE_IMAGE_ID --apply
```

An update is an explicit switch to a newly built local artifact, not a
network lookup, unattended update or change to the upstream version
pins. A future reviewed pin/lock revision must be acquired and built
before selection. Each switch backs up writable data, stops the stack,
changes only one image directive, validates startup and retains one
previous image per component. An image rollback is not a database
rollback. Failure attempts to stop and reverse the source without
automatically starting a fallback. No live data is overwritten by
the installer. Interrupted publication may leave a source/manifest
mismatch that fails closed and requires inspection; no recovery journal
is introduced. Obsolete image removal is opt-in, only for one exact
local recorded build with its expected sole tag and no container
consumers; current, previous and backup-associated images are protected.
No forced removal, global prune or historical artifact deletion.

Limitations: native clean-host testing is required before acceptance.
Fresh-install restore/volume selection, package management, uninstall
and reinstall are not yet connected to the portable manifest. The
existing migrated deployment retains those validated local workflows,
but general Core image switching and retirement are not exposed for it.
Do not run a fresh install on the existing migrated host. Updates do
not yet upgrade templates or lockfile versions automatically. A failed
fresh installation may retain partial newly created resources and
requires inspection; it does not delete existing data to retry. The
retirement command does not impose automatic retention quotas. Backups
protect writable data but exclude model content and secrets. No host
package installation, policy modification, release or acceptance.

## M3.6 — Unified portable lifecycle integration

The previous portable-path limitations regarding restore, reversible
uninstall/reinstall and packages are superseded by this implementation.
The portable manifest records the active volume mapping and, at most,
the package slot references for current and previous Execution images.
One private start.permit file is required by the reviewed application
units; remove it before stopping or changing sources. This cooperative
fence is not a boundary against arbitrary same-UID host code.

The existing archive worker restores a verified portable backup to four
fresh writable volumes. It never overwrites the current data or model
volume; the portable restore receipt is bound to the installation ID and
backup digest. Selection changes only the reviewed volume directives and
validates the restarted runtime. Return to the standard volume names
with select-restore original. Backup uses the currently selected mapping.
Uninstall removes only the six reviewed application source files, keeping
the network source, manifest, volumes, secrets, images and backups.
Reinstall restores absent exact source files, verifies effective policy
and leaves the startup permit absent until explicit start. Status
distinguishes installed, detached and partially detached configurations.
No separate uninstall journal or data copy is introduced.

The same Python and APT package commands now work against the verified
portable Execution artifact. A portable package plan names its actual
installation identity and immutable build base, not a fabricated migration
transaction. Cache inventory validates the recorded base binding; runtime
candidate verification also checks the local base artifact and the exact
candidate receipt, labels and inherited image configuration. Candidates
from another base/installation are not selectable. Activation runs the
existing fixed disposable qualification before stopping the stack, and
records the selected slot in the manifest. Package sets are complete
requested additions against the base, not cumulative changes to a running
container. Rollback preserves original data. Image retirement also
protects bases referenced by retained portable package receipts.

The existing migrated path remains supported; its historical base and
record formats are unchanged. Portable and migrated installations must
not coexist in the same rootless store/configuration namespace. No
automatic image deletion, data purge, model download, host policy
change or upstream version upgrade is introduced. A power loss during
multi-file source publication can require manual inspection; mixed
unreviewed source bytes fail closed. Fresh host native testing is still
required; source regression tests do not establish actual Podman,
Quadlet, SELinux or application compatibility on a new host.

### Clean-host validation sequence

Use a clean Fedora VM with rootless Podman, the user systemd manager
and SELinux Enforcing. Start with CPU mode. From the repository on
m3-lifecycle, run the regression suite and the pinned acquisition,
offline builds and install commands in the preceding section. Choose
exact local artifact IDs listed by artifacts; do not reuse development
machine IDs. On a successfully installed stack, test start/status,
repair, backup and restore using the printed backup name and restore
token, select-restore original, uninstall/reinstall/start. Test actual
Python and APT package acquisition, offline builds, candidate
qualification, activation and rollback in that fresh deployment.
Confirm ordinary WebUI data and workspace persistence. Actual generation
requires separately provisioned model content; the empty-inventory
startup probe is not model generation evidence. Do not run install on
the already migrated development machine. Native Core update and image
retirement require an additional distinct reviewed build artifact.

### Portable backup and restore — native scoped pass (2026-12-05)

On portable CPU Fedora VM at 3bdede7120d17f45f14423eacbbd2312e8317771,
BACKUP plan cf19eb54d2751c9f89532fc634197a12d9800724375b7bc3b32fc8cddf53258f
passed, portable-backup-23enyrmb retained, deployment left stopped.
RESTORE plan 089367278df1a81bfeee7751796c0326447c28f9bbba6ed5867464fdd8a0aaf3
passed, backup digest 9b47fb3adbe36319cdacee63a2219e4d555047c39e8914ebb12cb09437be5de5,
restore token 7c318998ebc4063f137594ab. Four fresh writable volumes
created; original mapping and configuration unchanged, no containers
running, startup fenced. Archive sizes cache 10240, Ollama state 10240,
UI 279848960, workspace 194560 bytes. Existing model volume reused.
SELECT-RESTORE plan 16159e15f58437b5b2a8832241194498b72ebb3e5f8728bc67d4a281f00b7c3c
passed and started the restored deployment. Configuration
94e63001365d8fdc21e927bdfce0a9e9bb43dfa7b542dc8f41ded51f2712a3ea.
Redundant START correctly refused already active deployment. Maintainer
confirmed existing WebUI login, old conversations, model availability
and a normal answer to a simple question (manual generation smoke).
SELECT-RESTORE original plan 841550f44757f29631721cc3a8377572ec637975f74945166e2e09ff29e13fb8
passed, exact original configuration
7413cd994229728ca7e016a24e7eefe68de94988d5a33a6f8a2ca9e629b0e825
restored. Workspace proof digest
0926a28f9a40c136dd63127d3548e16e38567955b5ac3916fe06e4083a8ad4c7
unchanged on both mappings. Both switches retained exact selected
images, all three healthy, authenticated Execution connectivity, mount,
model inventory and security/network checks passed; SELinux Enforcing.
Original five volumes, two four-volume restore sets and separate test
model volume all retained. No cleanup applied. Original WebUI chat
access after return not yet explicitly confirmed. Automated runtime
probe did not perform model generation; manual generation confirmed
on restored mapping only. No NVIDIA test in this CPU gate. Backup,
restore and reversible selection native scoped pass; uninstall/reinstall
and retirement remain pending. M3.6 remains open.

### Portable reversible uninstall/reinstall — native scoped pass (2026-12-05)

Maintainer-provided CPU Fedora VM output: UNINSTALL plan
8a61f01d536e63888b6f4beb4598c79b8433af07a48bd82e886f633d8ba95483
passed, detached/stopped, startup fenced, network and manifest retained.
No containers remaining; all 14 named volumes and existing local images
retained. REINSTALL plan
5a327c7bebf6178d0a80bf5f69b0120929bf54f730c15077d4f3a2039618e5ca
passed without downloads, installed/stopped, startup still fenced.
Explicit START b406e5b115f871660dfe18d6a8432ae12439409e44c794cc1ab6aaf74c0376e7
passed; exact configuration
7413cd994229728ca7e016a24e7eefe68de94988d5a33a6f8a2ca9e629b0e825
and original image/volume selections unchanged. All 14 volumes retained,
workspace proof digest
0926a28f9a40c136dd63127d3548e16e38567955b5ac3916fe06e4083a8ad4c7
unchanged, both current-base Python/APT candidates verified, zero blockers.
All three containers healthy, authenticated Execution, mounts, model
inventory and security/network checks passed; SELinux Enforcing.
Maintainer reports Open WebUI works perfectly after sequence; no specific
new generation transcript or separate post-return chat inventory supplied.
Automated probe did not test model generation or NVIDIA. Portable
backup/restore and reversible uninstall/reinstall scoped qualification
passed. No purge or cleanup applied. Image retirement and remaining
M3.6 distribution and migrated-host gates still open.

### Image retirement receipt dependency follow-up

Portable retirement previously invoked strict cleanup-oriented package
inventory. Following the observed Btrfs device-number changes, this
would block unrelated image-retirement review despite valid completed
package receipts. Use the existing receipt-only inventory for protection
of package-referenced bases; continue refusing invalid receipts and
unresolved operations. Current, previous, backup and package base image
protections, exact local build receipt, tag, image ID, container consumer
checks, explicit approval and no-force/no-prune removal are unchanged.
No cache cleanup or journal rewrite is authorized. Native review and
eligible artifact removal remain pending; never delete backups to make
an artifact eligible for the test.

### Native image retirement negative gate — passed (2026-12-05)

At 76f9b82f02267c86a953e1baf60e21d2ef2adea4, native regression ran
561 tests in 10.207s, OK (559 passed, two skipped); hosted push
regression 47567067850 passed. Artifact listing verified six local
Core build records. Read-only remove-image reviews of active Execution
2186ede82f705a7343100efaa95b78404adbb6d41d44176863b97c3903e73358
and previous Inference
c75e56949e9bf0e8ec7ddee7b63c147f69dbc0eeb23636c64485565a9fb4f902
both refused with "Image protected by current, previous, package or
backup configuration", rather than failing on historical device identity.
No image removed. Other four artifact protection reviews and an eligible
positive removal remain unverified. Do not remove protected backups,
package evidence or rollback images to manufacture eligibility.

Follow-up native previews of the remaining four recorded Core images
(older Execution b90444b00822959f88ce08a73b1e8c2ffbc3dad736ed6bca130df7a8c10e24fd,
previous WebUI ea60616d2321ac43e1bc1f04ca36805c96e8c55dc0e0fbc41bb4f1494a5ed1d1,
active WebUI 2d919b48e9d30a542870e281938cff1b2116bcca67e126bb8010caf287a40313,
active Inference 3db2f8e6fed1cd8ba901e11c3097cd881d55f3db8d050d6502945ac93ba6f1ad)
all refused with the expected protected-image message. All six recorded
Core artifacts are protected; no eligible positive test target. Native
negative safety gate complete, actual removal remains pending. Recommend
using a genuinely eligible future artifact instead of building a throwaway
image or removing backup/package protections. No deletion applied.

### Migrated Core maintenance — first implementation checkpoint

Reuse the accepted migration manifest, exact source publication, startup
guards, storage checks, runtime validation and routine maintenance lock.
Inference and WebUI can now be individually updated to an exact local
recorded Core build and rolled back; verify original accepted immutable
image or exact artifact receipt as applicable. Retain previous image
selection in a single component-specific comment using the existing
Execution selection pattern. No new manifest, migration transaction or
journal. An explicit update to the original migration image clears the
previous selection and restores exact original source bytes; historical
migration rollback continues to require original mappings and sources.
Core switches back up writable data before switching and verify the
effective configuration before and after; any handled failure fences,
stops and reverses only exact changed sources, without automatic
fallback startup. Ordinary start/stop/repair, backup, restore selection
and status account for selected Core images. No automatic host policy
change, download, deletion or migration re-execution.

This checkpoint intentionally covers Inference and WebUI only. Migrated
Execution Core refresh requires separate package-base binding work;
existing historical Execution package operations are unchanged.
Migrated image removal remains unsupported. Native review and CI are
pending. Do not apply an update on the migrated NVIDIA deployment until
the exact local artifact and native preview have been reviewed.

### Migrated NVIDIA pre-switch baseline — passed (2026-12-06)

At 512404b6d2b659799216c2146afaceccf7579f52 hosted regression
47633290308 passed; physical Fedora native 563/563 tests in 11.138s.
After reboot both device booleans were off; operator explicitly restored
only temporary container_use_xserver_devices=on (no -P), broad devices
permission remained off, SELinux Enforcing. Original migration transaction
d3c3fae228764cf1aa2d82248531fd50 remained verified and completed.
Explicit START plan 8727e66eb3d6477896458f3458d27f8b2bdf174c80c139d73e829ccb61b32bc5
passed with configuration
c95808d02bdf314e2c8d0be0c574a4dfb06043081e6e5e04a4f1d050981db474,
original Execution aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397,
Inference 4bc38fa3344375e047879e5c7d8c38b67762cc54c2c2b41db061c7722b1b6265,
WebUI 7351d0b1e9a03c9a7efea5ea5670acb0a05eb1c1fe2fa7514f379409ac28cc0a.
All previous selections null, original five volume mappings preserved
(models ai-contained-m1-models, writable restore set 5deff6eb4e79409d484dd143
is the accepted migration mapping, not a subsequent manual data switch).
All three new-role containers healthy, legacy inactive, no observation
errors; NVIDIA, authenticated Execution, mounts, inventory, security/network
probes passed. Four existing Ornith entries listed, ollama ps empty.
Replacement local Inference artifact
3550f84f2bb408ca3146ba31b202d4e891d8aff9c4108b280c7a5ee16af01ee6
with build plan caf1125551975afbc79b40b79db0ce8626e78a8c020dda6802172d1bb8f40ce4
listed. No image switch performed; manual WebUI and actual model generation
not explicitly reported in this baseline transcript. Native update preview
and approval remain separate. No historical migration replay or cleanup.

### Migrated NVIDIA Inference switch — native scoped pass (2026-12-06)

Reviewed and applied UPDATE plan
c407f5c8745c95fd9de6cfa3b326910a9336e66c771475718bc7b14206dfca92
from baseline configuration c95808d02bdf314e2c8d0be0c574a4dfb06043081e6e5e04a4f1d050981db474.
Verified pre-switch backup manual-backup-xbn35a62 retained. Inference
3550f84f2bb408ca3146ba31b202d4e891d8aff9c4108b280c7a5ee16af01ee6
selected, previous 4bc38fa3344375e047879e5c7d8c38b67762cc54c2c2b41db061c7722b1b6265
retained; Execution and WebUI IDs and all five volume mappings unchanged.
All three components healthy, authenticated Execution, mounts, model
inventory, NVIDIA probe and security/network verification passed.
Migration transaction and guards verified; legacy inactive, no observation
errors; status directs component-specific rollback. Ollama 0.40.21,
all four existing Ornith model IDs unchanged; no loaded model at observation.
SELinux Enforcing, broad devices off, temporary xserver devices on,
no host policy change. Idle GPU usage 770 MiB of 12282 MiB, available
RAM 23 GiB, swap unused. No actual generation or manual WebUI chat
inspection reported in this transcript; those and explicit Inference
rollback remain pending. Singular image fields continue to describe
Execution for backward compatibility; full component maps are authoritative,
clarify during guided UX work. No deletion or historical rollback applied.

Follow-up application smoke (2026-12-06): operator reports normal WebUI
model response on updated migrated Inference. Ollama ps shows
ornith-q6-goose:latest (e5233a59129a), 10 GB, reported 3%/97% CPU/GPU,
32768 context, llamacpp runner. NVIDIA-SMI confirms llama-server using
10400 MiB, total VRAM 11176/12282 MiB; available RAM 24 GiB, swap used
2.4/8 GiB. Actual GPU-assisted generation passed; no controlled throughput
comparison, long-context stress test or explicit previous-chat inventory
confirmation. Native Inference rollback and reactivation remain pending.

### Migrated NVIDIA Inference rollback — native scoped pass (2026-12-06)

Operator unloaded ornith-q6-goose:latest; ollama ps empty.
ROLLBACK-IMAGE plan 4af2d332981d8346894fbe2cae0fae96a3a32ca158a64d5cb8c6cb6602e2b47d
passed from updated configuration
 d08c13a696669007569feabfbe36ac8fa07fea82966a6c5a783f209115231fae.
Verified pre-rollback backup manual-backup-u0el345m retained.
Original Inference 4bc38fa3344375e047879e5c7d8c38b67762cc54c2c2b41db061c7722b1b6265
selected; all previous-image pointers null and all original-source
selection flags true. Execution and WebUI IDs and all five accepted
volume mappings unchanged. All three healthy, legacy inactive,
transaction and guard integrity verified, zero observation errors.
Authenticated Execution, mounts, model inventory, NVIDIA and network/
security probes passed. Ollama 0.40.18, four existing model IDs unchanged,
SELinux Enforcing, idle VRAM 771/12282 MiB, no runner listed in NVIDIA-SMI.
No host policy change, data deletion or historical migration rollback.
Exact post-rollback configuration digest and manual generation/chat
persistence on rolled-back image not explicitly observed in this
transcript. Reactivation of the refreshed Inference image remains pending.

### Migrated NVIDIA Inference reactivation — scoped qualification complete (2026-12-06)

Read-only update preview after rollback confirmed exact original configuration
c95808d02bdf314e2c8d0be0c574a4dfb06043081e6e5e04a4f1d050981db474
and identical reviewed UPDATE plan
c407f5c8745c95fd9de6cfa3b326910a9336e66c771475718bc7b14206dfca92.
Explicit UPDATE passed, pre-switch backup manual-backup-d7zf7txe retained.
Refreshed Inference 3550f84f2bb408ca3146ba31b202d4e891d8aff9c4108b280c7a5ee16af01ee6
active, original 4bc38fa3344375e047879e5c7d8c38b67762cc54c2c2b41db061c7722b1b6265
retained as previous. Original Execution and WebUI and all five accepted
volume mappings unchanged. All three components healthy; authenticated
Execution, mounts, model inventory, NVIDIA and security/network checks
passed, no host policy change. Guard and historical transaction verified,
legacy inactive, no observation errors. Ollama 0.40.21 and all four
original model IDs confirmed; SELinux Enforcing. Maintainer explicitly
confirmed existing Open WebUI conversations remain accessible after
reactivation. Actual GPU-assisted generation demonstrated during first
activation, not repeated after rollback or reactivation. Migrated
Inference update/rollback/reactivation scoped native qualification
complete. WebUI switch, Execution Core/package-base integration and
migrated retirement remain pending. No publication or M3.6 acceptance.

### Migrated NVIDIA WebUI build — passed (2026-12-06)

Native pull-bases preview required no pulls. Separate ACQUIRE and BUILD
approvals used digest fbc0c42c6039467c3ffa77478d2f55b943c78667f97f8342611deb4d257e12c5;
verified security archives, offline network none and pull never.
Local WebUI build plan eddfb2be7734ae3523a03f950714116f3e1eb788df0487f21110f1aecb447779
produced f9394902394aaf9c385d1a26dd497db2ce97fcb5034d391995a7cda269a0a05e,
tag localhost/ai-contained-webui:m3-ecd35ed046c95447027a4306.
Receipt listed by artifacts; runtime_validated, independent_attestation
and deployment_authorized false. Four Debian replacements and twelve
Python wheels (ten replacements, two additions) in reviewed plan.
Build plan differs from earlier CPU VM plan; CLI source is included in
hashed inputs. No assertion of bit-identical image or independent
attestation. Existing migrated deployment remained healthy with refreshed
Inference and original WebUI/Execution, all five accepted volume mappings
unchanged, guards and transaction verified, no observation errors,
SELinux Enforcing. No deployment switch; native WebUI update preview,
application checks and rollback/reactivation remain pending.

### Migrated NVIDIA WebUI activation — shutdown checkpoint (2026-12-06)

Reviewed UPDATE plan f5c342dcf78293121635591a49daf607ea0e9ac48d92943de5e1b3bafd79567d
from configuration d08c13a696669007569feabfbe36ac8fa07fea82966a6c5a783f209115231fae
passed with backup manual-backup-8abovdcd. WebUI
f9394902394aaf9c385d1a26dd497db2ce97fcb5034d391995a7cda269a0a05e
active; previous 7351d0b1e9a03c9a7efea5ea5670acb0a05eb1c1fe2fa7514f379409ac28cc0a
retained. Refreshed Inference 3550f84f2bb408ca3146ba31b202d4e891d8aff9c4108b280c7a5ee16af01ee6
and its previous pointer 4bc38fa3344375e047879e5c7d8c38b67762cc54c2c2b41db061c7722b1b6265
unchanged; original Execution unchanged. All five accepted volume mappings
preserved, all three healthy, legacy inactive, guards and migration
transaction verified, no observation errors. Authenticated Execution,
mounts, model inventory, NVIDIA and security/network probes passed.
Ollama 0.40.21 and all four existing Ornith model IDs confirmed.
SELinux Enforcing, broad devices off, temporary xserver devices on;
no host policy change. Operator needs to shut down before manual checks.
Resume after reboot by checking status and GPU, restoring the explicitly
approved temporary xserver devices boolean if off, then reviewing and
starting the selected deployment if stopped. Manual WebUI login/chat
persistence, generation, new conversation refresh, PDF extraction and
model-driven Execution checks pending; WebUI rollback and reactivation
also pending. Automated model_generation_tested=false. No further
changes or cleanup authorized at this checkpoint.

### Migrated NVIDIA dual-Core post-reboot startup — passed (2026-12-08)

Operator fast-forwarded to bb37cdb; both refreshed Core selections and
previous-image pointers persisted across shutdown, all services initially
inactive, guard and transaction integrity verified. Explicit temporary
container_use_xserver_devices=on restored, broad devices remained off.
START plan ed06b7465a4d0190661998409a639f4008103ff8e6331a25774978641485c93a
from configuration 7e06954eea45dff3471eb2aba20c20711f05d7483cb357cb51df420f2986310b
passed with Inference 3550f84f2bb408ca3146ba31b202d4e891d8aff9c4108b280c7a5ee16af01ee6,
WebUI f9394902394aaf9c385d1a26dd497db2ce97fcb5034d391995a7cda269a0a05e,
original Execution aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397,
both previous-image pointers and all five accepted volume mappings unchanged.
All three healthy, legacy inactive, no observation errors; authenticated
Execution, mounts, model inventory, NVIDIA and security/network probes
passed. SELinux Enforcing, no host policy change by startup, no deletion
or additional backup. Manual WebUI application checks, component-specific
WebUI rollback and reactivation remain pending; automated generation not tested.

### Migrated NVIDIA WebUI application checks — partial pass (2026-12-08)

Maintainer reports PASS for existing conversations, model generation,
conversation persistence after refresh, and PDF comprehension on the
refreshed WebUI after reboot. Native function calling NOT TESTED.
These are operator-reported application checks; no PDF extraction trace,
function-calling mode or generation timing supplied in this report.
Authenticated WebUI–Execution connectivity already passed automated
runtime probes, but model-driven Execution remains unverified.
Native function-calling smoke, WebUI rollback and reactivation pending.

### Migrated NVIDIA WebUI native function calling — passed (2026-12-08)

Maintainer supplied actual chat trace from ornith-q6-goose:latest:
Ran 1 command, python3 -c "import hashlib; print(hashlib.sha256(b'AI-contained-M36').hexdigest())",
reported exit code 0 and output
64703d339d45ecab9ee7e98f39bf0ea4b34c3483bf28304300bdd02479a07673.
Expected digest independently recomputed and matched exactly. Operator
reported native function calling test with configured Execution machine;
no independent raw backend trace supplied. Together with prior four
operator-reported application checks, all five scoped manual WebUI
acceptance checks passed. This establishes model-driven Execution smoke,
not exhaustive tool/security qualification. WebUI rollback and reactivation
remain pending. No executable changes.

### Migrated NVIDIA WebUI rollback — scoped native pass (2026-12-08)

Operator unloaded Ornith; ollama ps empty. Explicit ROLLBACK-IMAGE
plan 305ad474e9414e2ce310f2ec10fbc517711cf90424dcfb47f3c9e5546849511b
from configuration 7e06954eea45dff3471eb2aba20c20711f05d7483cb357cb51df420f2986310b
passed; pre-rollback backup manual-backup-7pzyuu1y retained.
Original WebUI 7351d0b1e9a03c9a7efea5ea5670acb0a05eb1c1fe2fa7514f379409ac28cc0a
restored and WebUI previous pointer cleared. Refreshed Inference
3550f84f2bb408ca3146ba31b202d4e891d8aff9c4108b280c7a5ee16af01ee6
and its previous pointer 4bc38fa3344375e047879e5c7d8c38b67762cc54c2c2b41db061c7722b1b6265
unchanged; original Execution and all five accepted volume mappings unchanged.
All three containers healthy, legacy inactive, guard and historical migration
transaction verified, no observation errors. Authenticated Execution, mounts,
model inventory, NVIDIA and security/network probes passed. Ollama 0.40.21,
SELinux Enforcing; no host policy change or data deletion. Exact post-rollback
configuration digest and manual conversation persistence remain to be checked.
Reactivation pending; no claim of full M3.6 acceptance.

### Migrated NVIDIA WebUI reactivation — scoped qualification complete (2026-12-08)

After WebUI rollback, read-only update preview confirmed exact original
pre-WebUI-update configuration d08c13a696669007569feabfbe36ac8fa07fea82966a6c5a783f209115231fae
and identical UPDATE plan f5c342dcf78293121635591a49daf607ea0e9ac48d92943de5e1b3bafd79567d.
Explicit UPDATE passed; verified pre-switch backup manual-backup-m07ly4fm retained.
WebUI f9394902394aaf9c385d1a26dd497db2ce97fcb5034d391995a7cda269a0a05e
active with previous 7351d0b1e9a03c9a7efea5ea5670acb0a05eb1c1fe2fa7514f379409ac28cc0a.
Inference and its previous pointer, original Execution and all five accepted
volume mappings unchanged. All three healthy, legacy inactive, no observation
errors; guard and historical migration transaction integrity verified.
Authenticated Execution, mounts, inventory, NVIDIA and security/network
probes passed; SELinux Enforcing, no host policy change. Maintainer confirmed
all previous conversations accessible after reactivation. All five scoped
manual WebUI application checks had passed before rollback, including actual
model-driven native Execution smoke; generation and PDF/tool tests were not
repeated after reactivation. Scoped migrated Inference and WebUI maintenance
qualification complete. Migrated Execution Core/package-base integration,
retirement and remaining distribution/security gates are not closed.
No executable changes, deletion, registry publication or M3.6 acceptance.

### Migrated Execution Core and package-base integration — implementation pending qualification

An optional exact final Execution source comment records the selected refreshed
Core base. Original migration sources, record schema and original-base package
receipts remain unchanged. Refreshed-base packages reuse the existing base-bound
receipt format, with the accepted migration identity as the installation identity.
No portable installation manifest is created. Package plan, build, review,
qualification and activation bind to the selected Core base; refreshed derivatives
must also have a published ownership record and exact candidate receipt. Core
switches require the plain selected base (reset derivatives with activate base),
explicit approval and verified pre-switch backup. Rollback between Core bases
retains the original migration fallback. Package activation uses the existing
one-step previous-image pointer, so resetting to base consumes that pointer;
explicit update to a retained approved Core base remains available. No automatic
package rebuild, carry-over, cleanup, rebind, data deletion or historical migration
replay. Historical-base candidates are not eligible on the refreshed base.
Qualification now requires a healthy or fully stopped accepted deployment.
Native and hosted verification pending; do not activate until regression passes.

### Migrated NVIDIA Execution Core build — passed (2026-12-08)

At ed7153834cb16e3f71e7efc9cf00f650849e1808 hosted regression
48097337565 passed and native regression passed 570/570 in 10.684s.
Original Execution base identified correctly; five historical package
candidates verified, zero review blockers. Approved portable-cache ACQUIRE
fcae515ee42e639893e2667158211520d8a3ba57024a49cf191e94b371f56d4d
completed 348 archives (336 Debian, 12 wheels), 386499059 bytes.
Approved offline BUILD bc4e344c6529ebbce20dbfb291ba18236935dfdd2924e85e46abdf2576ffab20
produced fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34,
tag localhost/ai-contained-execution:m3-8e59caab59fe6bac7b2dee4b.
Network none, pull never, exact plan matched published local artifact receipt.
Runtime validated, independent attestation and deployment authorized flags
remain false. Original Execution aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397
still selected; refreshed Inference and WebUI and their previous pointers,
all five volume mappings and migration transaction unchanged. All three
healthy, legacy inactive, guard and transaction verified, SELinux Enforcing,
no observation errors. Core switch and refreshed-base package qualification
pending. No executable changes or release authorization.

### Migrated NVIDIA Execution Core activation and stale-base rejection — passed (2026-12-08)

Explicit UPDATE plan 658752c1b92c6244d7f135b9e9b1606250a934092d3ca994dabe21de4db65192
from configuration 7e06954eea45dff3471eb2aba20c20711f05d7483cb357cb51df420f2986310b
passed; pre-switch backup manual-backup-m6yccz80 retained. Execution
base and active image fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34,
previous aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397.
Refreshed Inference/WebUI and their previous pointers, all five volume
mappings and migration transaction unchanged. All three healthy, legacy
inactive, guards and migration transaction verified, no observation errors.
Authenticated Execution, mounts, inventory, NVIDIA and security/network
probes passed, SELinux Enforcing; no host policy change. Actual FFmpeg
7.1.6-0+deb13u1 and OpenSSL 3.5.10 verified. Candidate review returned
zero eligible candidates and zero blockers, bound to migration identity
d3c3fae228764cf1aa2d82248531fd50 and refreshed base build plan
bc4e344c6529ebbce20dbfb291ba18236935dfdd2924e85e46abdf2576ffab20.
Read-only activation previews of historical Python slot
6c005d64d6a89d741f748053c6e240ea8ed5b531e04c6bd361388a5008c7b5f0
and APT slot a497fa0cd273ac9f9c3a160d3356302a7404023b34b8f2600283bd81a0cd2cb9
both refused with "Candidate belongs to a different installation or Execution base".
No deletion, acquisition or attempted stale activation. Direct application
smoke, Core rollback/reactivation and refreshed-base derivatives remain
pending; automated model generation not tested.

### Migrated NVIDIA Execution functional smoke (2026-12-08)

Operator reported successful numpy, pandas, scipy, matplotlib, openpyxl
and docx imports, LibreOffice 26.8.3.1, Tesseract eng/osd/tur language
inventory and Pandoc 3.1.11.1 on refreshed Execution
fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34.
Ornith native function calling reported one command and exact expected
SHA-256 64703d339d45ecab9ee7e98f39bf0ea4b34c3483bf28304300bdd02479a07673.
This is operator-reported model-driven smoke, not raw backend attestation.
CPU VM workspace marker m36-execution-8zsz_43v/proof.txt absent on native
host; no native baseline for that path exists, so not evidence of data loss.
Establish a native marker before rollback. Short targeted smoke complements
prior CPU VM functional qualification; document conversion, OCR and media
processing not repeated here. Rollback/reactivation and package derivatives
remain pending. No executable changes.

### Migrated NVIDIA Execution Core rollback — passed (2026-12-08)

Native workspace marker /home/user/workspace/m36-native-eHe1AM/proof.txt
SHA-256 50b698eca4296e50fd28fd6071ad85411987da81a98038ea19dae5fd7a0f19e5
created before rollback; identical checksum after rollback. Ornith unloaded.
Explicit ROLLBACK-IMAGE plan be765061c7a572362b8ab97c73c78582537d15c7f97c1315afdcbcc22c24bb4b
from configuration 3a93db288fcd007bc9b74a69f0d8550167a23289b988b166dc15662242b832a4
passed; backup manual-backup-0a_gfra6 retained. Original Execution base and
active image aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397
restored with previous pointer null. Inference and WebUI and their previous
pointers, all five volume mappings and migration reference unchanged.
All three healthy, legacy inactive, guard and transaction verified, no
observation errors. Authenticated Execution, mounts, model inventory,
NVIDIA and security/network checks passed. SELinux Enforcing, no host
policy change. FFmpeg 7.1.5 and OpenSSL 3.5.9 verified. All five historical
package candidates visible and locally verified again with zero blockers;
no candidate activation attempted on restored original base. No deletion.
Exact configuration reversal and reactivation still to be verified by
matching the original update preview. Refreshed-base Python and APT
qualification pending; automated model generation not tested by rollback.

### Migrated NVIDIA Execution Core reactivation — scoped Core cycle passed (2026-12-08)

Read-only update preview after rollback matched original configuration
7e06954eea45dff3471eb2aba20c20711f05d7483cb357cb51df420f2986310b
and original UPDATE plan 658752c1b92c6244d7f135b9e9b1606250a934092d3ca994dabe21de4db65192.
Explicit UPDATE passed with backup manual-backup-jmdhmt3j retained.
Execution base and active image fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34,
previous aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397.
Inference/WebUI selections and previous pointers, all five volumes and
migration transaction unchanged. All three healthy, legacy inactive,
guard and transaction verified, no observation errors, SELinux Enforcing.
Authenticated Execution, mounts, inventory, NVIDIA and security/network
checks passed. Workspace marker checksum unchanged
50b698eca4296e50fd28fd6071ad85411987da81a98038ea19dae5fd7a0f19e5.
FFmpeg 7.1.6 and OpenSSL 3.5.10 verified. Candidate review returned zero
eligible candidates and zero blockers, bound to refreshed base and
accepted migration identity. Core update/rollback/reactivation cycle
passed; refreshed-base Python/APT lifecycle and final integration remain
pending. Automated model generation not tested during reactivation.
No executable changes, data deletion or publication authorization.

### Migrated refreshed-base Python acquisition/build — passed; cleanup retained (2026-12-08)

Humanize 4.17.0 exact reviewed wheel SHA-256
02d0899527760efe18011944f882df4970943b4cdff7b5a0ba7fed43a576ef98,
133715 bytes. Refreshed Execution base fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34,
Core build plan bc4e344c6529ebbce20dbfb291ba18236935dfdd2924e85e46abdf2576ffab20,
migration identity d3c3fae228764cf1aa2d82248531fd50.
ACQUIRE-PACKAGES slot 04268a2825e035364b844d5a905b88fadd595c8548a2762d374b6656405d8904
passed, acquisition operation d6b0a13d5979a93f38e6277389eb164d cleanup complete.
BUILD-PACKAGES offline plan d53574475383b256cad1e5b8ba98d67a155ce3540cff43d7e1a6a0d5bdc98209
passed, network none, pull never, candidate
localhost/ai-contained-execution:pkg-v1-d2ee63ac62ed0bfe4c484716,
immutable image f91adfa95071d3d3b21bd9db822db7a9021645733d7f5bf238fa12e79f874e73.
Build operation 818ff9c10a3c6dde1fb8b03df203cd0d automatic cleanup incomplete:
retained stage because Container bind consumer overlaps disposable stage;
no actions, no blockers, no deletion. Cause not established; preserve
resources, do not bypass retention checks. Candidate review returned exactly
one eligible candidate, published journal and verified bundle, zero blockers.
Existing Core selections, previous pointers, all five mappings and migration
unchanged, three healthy components, legacy inactive, SELinux Enforcing,
guards and transaction verified, no observation errors. Disposable runtime
qualification and activation pending. No executable changes.

### Migrated refreshed-base Python disposable qualification — passed (2026-12-08)

Explicit QUALIFY plan 24bb3fc69fb3044a4134b9c516196f2c11ba20a8d3b17710340c3d3da7bbb934
passed for candidate f91adfa95071d3d3b21bd9db822db7a9021645733d7f5bf238fa12e79f874e73,
build plan d53574475383b256cad1e5b8ba98d67a155ce3540cff43d7e1a6a0d5bdc98209.
Installed lock metadata, confinement and synthetic authenticated IPC smoke
passed; disposable container 7238c4eecef4d0986136b737759ffc9424a58f5e34a566d09f97e7ad1872f74f
removed. First approval attempt used incorrect phrase QUALIFY-CANDIDATE
and was correctly refused; exact QUALIFY succeeded. No deployment changes,
independent attestation or full runtime validation. All three Core images,
previous pointers, volume mappings and transaction unchanged; healthy,
legacy inactive, SELinux Enforcing, zero observation errors. Container
inventory shows only three running project containers and unrelated stopped
containers, no visible disposable project container. Earlier retained
build stage cause not established; do not remove unrelated containers.
Activation and actual package invocation pending.

### Migrated refreshed-base Python activation — passed (2026-12-08)

Explicit ACTIVATE plan 20deb52bb8d2dbaa431ac45dc18a957d4766e12c7c30fcb8e08fd3e8a6468419
from configuration 3a93db288fcd007bc9b74a69f0d8550167a23289b988b166dc15662242b832a4
passed. Repeated disposable smoke passed and container
12ff7d52dce13347bd5c345d5571ce94e154825ac9d172d6c4bf0ad2a72d0e57 removed.
Active Execution f91adfa95071d3d3b21bd9db822db7a9021645733d7f5bf238fa12e79f874e73,
base and previous image both fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34.
No pre-switch backup by package activation design. Inference/WebUI and their
previous pointers, five volume mappings and migration reference unchanged.
Three healthy components, legacy inactive, guards and transaction verified,
zero observation errors, SELinux Enforcing. Authenticated Execution, mounts,
model inventory, NVIDIA and security/network probes passed; host policy
unchanged. Dedicated package interpreter returned Humanize 4.17.0 and
12,345; default python3 find_spec returned None. Native workspace marker
SHA-256 50b698eca4296e50fd28fd6071ad85411987da81a98038ea19dae5fd7a0f19e5
unchanged. Automated generation not tested. Rollback to refreshed Core base
pending; earlier retained build stage remains unresolved, non-blocking for
activation. No executable changes.

### Migrated refreshed-base Python rollback — scoped lifecycle passed (2026-12-08)

Explicit ROLLBACK-IMAGE plan 571b2b14c73576c54259dd8cc24ccd6000085d10c96587b9e5db50b70f1b822c
from configuration afd23ec9f328aa84dc5975b6e7799f69cede1fff30838957a15259304ada67b5
passed, no pre-switch backup by derivative rollback design. Active image
and selected base restored to fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34,
previous Execution pointer null. Inference/WebUI selections and previous
pointers, five volumes and migration reference unchanged. All three healthy,
legacy inactive, guard and transaction verified, no observation errors.
Authenticated Execution, mounts, inventory, NVIDIA and security/network
probes passed; SELinux Enforcing, no host policy change. Candidate review
returned one eligible Python candidate, verified bundle and published
journal, zero blockers. Dedicated package interpreter absent. Native
workspace marker SHA-256
50b698eca4296e50fd28fd6071ad85411987da81a98038ea19dae5fd7a0f19e5
unchanged; FFmpeg 7.1.6 and OpenSSL 3.5.10 retained. Scoped Python lifecycle
passed; earlier build-stage retention unresolved, no forced cleanup.
Automated model generation not tested during rollback. APT lifecycle and
final integration pending. No executable changes.

### Migrated refreshed-base APT resolution/acquisition/build — passed; cleanup retained (2026-12-08)

Explicit RESOLVE-APT plan 7aa5b74ad9eb59be71f981e4d007e10686980014302860e895815c0bfea6d5c7
resolved only tree 2.2.1-1, SHA-256
123f5e15790fee551c52f56bb930e3eadd77f74af0819c8bec243e26521e98f5.
Resolution operation 9069147452d91dac2fa56b2aee576e63 cleanup complete.
ACQUIRE-APT slot caa09d73ffd8044b31af7bab5aca8fd1ae8e17270b4113892f646975cdc9e936
passed, one archive tree_2.2.1-1_amd64.deb, 59392 bytes, exact SHA-256.
Acquisition operation c52649010ee6140716d59aedca433210 cleanup complete.
BUILD-APT offline plan c4fabc715d39bdb6c09693c5fce847d10ee695e85253c3d48bed596d219a3d08
passed, network none, pull never, candidate
localhost/ai-contained-execution:apt-v1-cde3fe94505c1392a42ea922,
immutable image be021649f7ce5967ca232ad2ad8a4c11e7c19c0bd8882973687a52e418700019.
Build operation 6071f5d68a21fb26af8fb585a7db52c0 cleanup incomplete:
retained because Container bind consumer overlaps disposable stage, no
cleanup actions or blockers. Same refusal as Python build on native host;
cause unverified. Preserve stages and archives; no forced cleanup or new
cleanup workaround recommended at this checkpoint. Candidate review returned
exactly two current-base candidates (Python and APT), both verified bundle
and published journal, zero blockers. Execution base and active image
fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34,
previous null. Inference/WebUI and previous pointers, five mappings and
migration identity d3c3fae228764cf1aa2d82248531fd50 unchanged. All three
healthy, legacy inactive, SELinux Enforcing, guard and transaction verified,
zero observation errors. APT disposable runtime qualification, activation,
functional verification and rollback pending. No independent attestation,
executable changes or publication authorization.

### Migrated refreshed-base APT qualification and activation — passed (2026-12-08)

Explicit QUALIFY smoke plan d9834bf0af3d41a924a43ec0ee3c70adcad870133c76a8987d4fd916ef7f60e3
passed for APT candidate be021649f7ce5967ca232ad2ad8a4c11e7c19c0bd8882973687a52e418700019;
disposable container b49c194fe49d024863ff2dda8eed89e45bc2beb4a1c4f43f91a14ed023120c10 removed.
Explicit ACTIVATE plan 9dff8ab926d0cecac66ce93f8f6220e902795d3a90887f07dfb4e61cc44dc373
from configuration b9227cce94e038662491e580330c8fb58caf0488c13b001b1a704bdaacc9d9b9
passed. Repeated smoke passed, container c80c9172679c03016a6d8407824d937fc8bfe935603c9bff418d1f7a511a7976
removed. Active Execution candidate exact; base and previous image both
fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34.
No pre-switch backup by package activation design. Inference/WebUI selections
and previous pointers, five live mappings and migration reference unchanged.
All three healthy, legacy inactive, rootless, SELinux Enforcing, guard and
transaction verified, zero observation errors. Authenticated Execution,
mounts, inventory, NVIDIA and security/network probes passed; host policy
unchanged. Actual tree --version returned 2.2.1; dpkg-query -W tree returned
2.2.1-1; tree listed proof.txt in the native workspace test directory.
Workspace marker SHA-256 50b698eca4296e50fd28fd6071ad85411987da81a98038ea19dae5fd7a0f19e5
unchanged. Automated model generation not tested, no independent attestation.
Rollback to refreshed base pending. Earlier conservative build-stage retention
remains unresolved; no forced cleanup or executable changes.

### Migrated refreshed-base APT rollback — scoped lifecycle passed (2026-12-08)

Explicit ROLLBACK-IMAGE plan 975ea5622f31506a0a311d1e37323c04fd8d4e696575df9cf49ceb9095fbcdbb
from configuration d8a62f598332231002eb6850b2deb0604b7362e5134c6222a1da8694ed7aa582
passed. No pre-switch backup by derivative rollback design. Active Execution
and selected base restored to fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34,
previous pointer null. Inference/WebUI selections and previous pointers,
five volume mappings and migration reference unchanged. All three healthy,
legacy inactive, guard and transaction verified, zero observation errors,
rootless and SELinux Enforcing. Authenticated Execution, mounts, inventory,
NVIDIA and security/network probes passed; no host policy change.
Candidate review returned two current-base candidates with verified bundles,
published journals and zero blockers. tree absent; native workspace marker
SHA-256 50b698eca4296e50fd28fd6071ad85411987da81a98038ea19dae5fd7a0f19e5
unchanged; FFmpeg 7.1.6 and OpenSSL 3.5.10 retained. Scoped refreshed-base
Python and APT lifecycles both passed on native NVIDIA deployment. Build-stage
retention remains unresolved; no forced cleanup. Automated generation not
repeated during rollback; candidate review is not independent attestation.
Final integrated verification and maintainer scope review remain pending.
No executable changes or distribution authorization.

## Final integrated native verification checkpoint (2026-12-08)

Operator fast-forwarded main from ed71538 to exact revision
1deb99fee2b5d1634b6c618405df51788150386e (documentation-only changes)
and ran python3 -B -m unittest discover -s tests: 570/570 passed in
10.670 seconds. Native status: one healthy new deployment, all three
components active/healthy, legacy inactive, rootless true, SELinux
Enforcing, startup fences present, guard/transaction integrity verified,
no observation errors, migration reference d3c3fae228764cf1aa2d82248531fd50.
Active refreshed Core IDs: Inference
3550f84f2bb408ca3146ba31b202d4e891d8aff9c4108b280c7a5ee16af01ee6;
Execution fae12d3e1a4ccabc74436c46ce1956b5fc460d0a7c7f063cb51e4e1e4c35fd34
(selected base identical, previous null); WebUI
f9394902394aaf9c385d1a26dd497db2ce97fcb5034d391995a7cda269a0a05e.
Inference/WebUI previous pointers and all five live volume mappings unchanged.
Candidate review returned two verified current-base candidates (Humanize
and tree), published journals, zero blockers. Review is not attestation or
activation authorization. Podman running inventory showed three project
containers only; WebUI bound to 127.0.0.1:18080. NVIDIA RTX 4070 Ti driver
620.73.04, CUDA UMD 13.5, 747/12282 MiB GPU memory, 38 C, 12 W; system
RAM 30 GiB, 5.4 GiB used, 24 GiB available; swap 1.7/8 GiB used. This is
a pre-generation snapshot, not an inference benchmark.
Operator reported final WebUI model response with correct SHA-256 of
AI-contained-M36 without newline:
64703d339d45ecab9ee7e98f39bf0ea4b34c3483bf28304300bdd02479a07673,
and confirmed all previous conversations accessible. Model claimed Python
hashlib execution; no raw invocation trace supplied for this final check,
so command execution is not independently established by the response.
Prior native tool-call evidence remains separate. Integrated native
functional checkpoint passed at tested scope. Repeated conservative build
stage retention remains unresolved; no forced cleanup. Positive Core image
retirement, migrated retirement, optional flattened WebUI native qualification,
distribution licensing/provenance, residual vulnerability review and verified
registry acquisition remain open or require explicit scope decisions. No
publication or release authorization. Recommend maintainer review of remaining
M3.6 scope before further implementation, in light of simple-and-secure
principles. M3.6 not marked accepted; no executable changes.
