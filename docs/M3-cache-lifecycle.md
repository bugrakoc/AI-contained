# M3.5 — Build cache and clean failure recovery (scoped acceptance closed 2026-12-04)

## Baseline and ownership boundary

M3.4 scoped acceptance was granted on 2026-12-03. Preserve the historically
reviewed Execution acquisition/build cache at the old
ai-contained-execution-m3 location, and both verified M3.4 derivative images,
archives and receipts under ai-contained/packages-v1. The old acquisition
records are required evidence, not disposable cache entries. A path or name
prefix alone never proves ownership; a complete hash-verified archive does not
authorize its deletion or installation. Existing model, UI, workspace,
credentials, migration reserves and other persistent data are out of scope.

Normal future cache location: $XDG_CACHE_HOME/ai-contained (fallback
~/.cache/ai-contained). Historical roots are not relocated or rewritten.
All mutations must use the existing ai-contained-build.lock, including
cleanup/recovery, and must not coordinate via a second independent lock.

## Implementation sequence

1. Read-only inventory and receipt verification (this checkpoint).
2. Versioned ownership/operation records before creation of disposable
   resources, strict relative paths, verified immutable container identities
   and explicit ownership labels; safely handle unpublished/partial records.
3. Bound acquisition storage and diagnostics, handle success/failure/signals,
   and recover abandoned resources only after proving no active operation or
   consumers. Never global prune, remove by prefix or touch unrelated data.
4. Reuse only a verified exact matching artifact bundle with current trust
   policy and separately approved build plan. Separate durable build evidence
   from disposable bytes; no silent migration of old receipts.
5. Enforce provisional retention defaults from ROADMAP: at most one failed
   bundle, seven days and 2 GiB; successful build deletes only newly owned
   disposable bundle unless explicitly retained. Keep at most three bounded
   sanitized logs, 30 days and 20 MiB total. Provide scoped cleanup preview and
   approval, flags/conflicts and failure recovery tests. Cleanup on relevant
   future lifecycle invocation, not a resident daemon.
6. Native disposable Fedora integration and regression review. Uninstall
   integration remains dependent on M3.6 lifecycle operations.

## Checkpoint 1: cache status

Run:

    ./ai-contained cache status

Local rootless host checks and canonical cooperative lock, no network,
package acquisition, image build, service start, deletion or cleanup.
The lock may create its private runtime lock file if absent. Read-only
inventory recognizes prior Python/APT acquisition slots, validates nested
plan digests, normalized exact locks, reviewed base identity, archive sizes
and hashes, and reconstructs the build plan using the original stored
acquisition plan, not today's source hashes. Validate matching local
build receipts separately. Completed APT resolution proposals are checked
against their receipt and request. Existing v1 items are always protected,
even if expired or invalid. Historical M3 cache is reported as protected
rather than reverified here; the full historical verifier is unchanged.
Unknown names are counted without traversal, and unverified stage names
are reported without inferring cleanup eligibility. Exit 1 on blockers
and retain everything. Archive byte totals are not total filesystem or
Podman storage usage; no image existence or runtime attestation claim.
Bounds: at most 1024 immediate entries, 2 GiB per archive bundle; no
recursive walk of unknown entries. New cleanup policy is reported as
provisional, not enforced on historical or current cache slots.

Source-hash compatibility: adding the CLI changes new acquisition plan
identities. Old receipts and archives remain intact; status deliberately
validates them using the original plan. Old bundles cannot automatically
be reused by a new plan. No old build source or runtime image modified.
The accepted M3.4 evidence remains protected. The new ownership and cleanup
protocol, cache reuse, limits, logs and overrides are not implemented yet.

### Native Fedora checkpoint 1 — passed (2026-12-03)

Exact implementation CI at 066bf17d4769843518ea06e9223182620e96d1a7: [377/377 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47196487307), 20.262s (370 baseline + 7 inventory tests). Operator fast-forwarded to 17f89b2f096da0e7d15b1444eed8df71dcfcabb6 and ran cache status. No blockers, unknown entries or unresolved stages; legacy build evidence protected; both v1 acquisition and build receipts verified; 193107 archive bytes total (Humanize 133715, tree 59392); one verified APT resolution record apt-resolve-i_susbn_, plan 73e84d5e40ccf0da30abf0e49e8268897af6e43ecd0ea3e82a8b72a66f4b3a3c. Both slots protected-v1, cleanup_eligible=false, cleanup_authorized=false. Python slot a0dbdb479698962e92090cd8c3c44b0b2d37f9e766e1c90666e06c3a43e13e12, image 2d7fd0f02357700be9fbdf07390f42cd7dd1e93266b358e01eb0b5de9d71981f; APT slot 8036f5dbae12fe03f3c939e5786fc3ff32c5d0c9b59c6797feac37be30f24532, image 23554cdf00fb649a5416700d0af6dee2dba3f7f0e85f6a026578fba09bb49c74. Native inventory gate passed; this is local archive/record validation, not an independent image attestation. No cleanup or new acquisition performed. Next implement ownership-bound operation records and scoped recovery; preserve all earlier evidence. M3.5 remains in development. User requested a new chat handover; no further code changes at this checkpoint.

## Checkpoint 2a — durable ownership journal (implementation, not acceptance)

New Python/APT acquisitions, APT metadata resolutions and Python/APT builds
create a private operations-v1 journal entry before making their unique
disposable stage. The existing canonical lock and approval recheck enclose
all mutations. Operation records are versioned, strictly parsed and sealed;
intent, stage filesystem identity, runner entry/return and publication are
atomically recorded with file and directory fsync. The seal detects damage,
not malicious rewriting by arbitrary trusted-host-user code. Each disposable
run receives a unique name, operation label and private cidfile outside
container mounts; builds receive the same operation label, verified before
publication with the immutable image ID. A missing cidfile is not evidence
that an interrupted container is absent.

Status reports operation phase, exact stage identity observation, and any
recorded container ID. Unknown entries, malformed records, identity changes,
and interrupted operations block cleanup; publication interrupted after
rename is distinguished from an abandoned acquisition. A runner that did
not return is never assumed quiescent merely because the lock is free.
No recovery deletion or image/container removal is implemented in this
checkpoint. Build contexts are retained, even on success, until the next
scoped recovery/retention implementation; no persistent user data or
historical evidence is moved or deleted. New source hashes change future
package plans; old receipt formats and verification stay unchanged.
Native validation and exact-revision CI are pending.

Checkpoint 2a exact implementation CI: [385/385 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47200565794), 23.278s, revision 41eb476fcefb5234da7d999d0756566177abcbf5. All 377 prior tests retained.

## Checkpoint 2b — scoped recovery (implementation, not acceptance)

    ./ai-contained cache recover-plan OPERATION_ID
    ./ai-contained cache recover OPERATION_ID

Preview is read-only and uses the canonical lifecycle lock. Recovery
requires a fresh interactive, expiring plan-digest and nonce approval,
rechecks host requirements and the exact plan under the same lock, and
supports only these narrowly scoped actions:

* Reconcile a returned operation's verified durable publication by updating
  its journal only, including a verified acquisition rename, completed APT
  proposal or build receipt with exact immutable candidate, labels and
  inherited configuration. Original receipts are never rewritten.
* Remove an exact stopped disposable run container only when its retained
  full cidfile ID, inspected name, label, stopped state and expected bind
  mounts all match the operation record. Never force removal, remove
  volumes, remove by name or prefix, or ignore a failed removal. Verify
  exact-ID absence afterwards. The stage and unresolved journal remain
  protected: removal alone does not establish old runner quiescence.

Running/unknown containers, missing CID files, partial/unverified stages,
unrelated mounts, identity changes and interrupted builders are retained.
No archive, stage or image cleanup yet; these require the later recovery
and retention gates. No native Podman recovery or acquisition/build
validation is claimed by the synthetic tests.

Checkpoint 2b exact implementation CI: [394/394 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47200972761), 25.529s, revision e19b66a84ec6f409a5cfec7e45bab3f5b9143b28.

### Checkpoint 2c — publication cross-check and native probe

Published operation records must agree with the independently verified
acquisition/resolution/build receipts. Retained build iid files are
checked and synced before journal completion. A native opt-in probe
creates a uniquely named stopped disposable container using only the
existing reviewed image, no network, no pull, no build and no production
mount. It uses a separate private temporary cache and the canonical lock:

    python3 -B -m unittest discover -s tests -v
    ./ai-contained cache status
    python3 -B scripts/m3-cache-recovery-probe.py

The probe requires interactive confirmation before creation and prints
the isolated cache status, recovery preview and recovery commands with
the exact ID. Execute the recovery command only after checking the plan
and typing the fresh approval phrase. The isolated status may exit 1
because the interrupted journal remains unresolved by design even after
the exact container is removed. The stage and journal are retained for
inspection; do not prune or delete unrelated Podman resources. This is
a stopped-container recovery probe, not real package acquisition/build
validation. It never starts application services or modifies SELinux.
Native execution remains an operator gate.

Exact checkpoint 2c implementation CI: [396/396 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47201429395), 21.682s, revision 048732200093b674c0687bb29723004a6c24cb96. All 377 pre-checkpoint-2 tests retained, 19 new tests total. Native Fedora operator gate remains open. The branch diff from 918a347fcf886344508c9ff2eeac3b3385249c18 is limited to package/cache lifecycle code, CLI, tests, documentation and the isolated probe; historical core_build.py, execution_build.py, preview.py, migration evidence and old Execution inputs are unchanged. No claim of a complete M3.5 readiness review: verified reuse policy and overrides, bounded retention, disposable archive/stage cleanup, builder-resource recovery, diagnostics, real new package operations and full native regression remain outstanding. No deletion authority for existing M3.4 or unknown resources. No M3.6 changes.

## Revised checkpoint 2 / checkpoint 3a — abort, clean, retry

Operator accepted the simplified design after Fedora ran 396/396 tests in
10.042s at 15bf9562d735b6f164557a74cb388c407c25356a. Historical cache status
matched all expected fields (193107 archive bytes, no blockers, both slots
and APT resolution protected). The earlier probe was cancelled before
approval and did not create resources; no native recovery claim.

The preceding publication-reconciliation workflow is superseded. Do not
resume failed installations, migrations, acquisitions or builds. Clean
owned disposable resources and start a fresh approved attempt. Complete
verified archive reuse is a separate policy checkpoint. The only cache
commands are now status, clean --dry-run and clean. The clean command
requires fresh plan-bound approval; it shares the lifecycle lock.

Schema 2 ownership records add a boot identity and independent disposable
stage cleanup state. Record synchronous nonzero runner exits as failed;
uncertain interruptions remain running. Never change a failed operation
into a published operation. A cleanup intent is durable before removal;
an interrupted cleanup can finish cleanup only, never the original
operation. Schema 1 journals are retained conservatively. Stopped
containers require exact CID, name, ownership label, stopped state, no
restart policy and expected bind mounts; removal is unforced and uses
only the immutable ID. For stages, refuse same-boot uncertain runner
interruptions, links, special files, hardlinks, mount crossings, changed
filesystem identities, and overlapping local Podman bind consumers.
After reboot, an old runner cannot remain alive; still check consumers.
A returned or known failed synchronous runner is not assumed to own
unrelated resources. Scope is cooperative host-user operations and the
local Podman store, not arbitrary concurrent host-user filesystem writes.
An uninspectable external builder blocks stage cleanup.

Successful acquisition slots, completed resolution proposals, candidate
images, and original receipts remain protected. A completed build's
temporary context can be cleaned independently of its receipt. A stage
with a receipt or interrupted publication is retained, not reconciled.
Archive disposal, retry/reuse, failed-image/builder cleanup and retention
limits remain future M3.5 work, not M3.6. No global pruning or deletion
of historical evidence. Native opt-in probe:
python3 -B scripts/m3-cache-cleanup-probe.py
The probe uses a separate cache and existing reviewed image, no network
or pull, and prints exact isolated cleanup commands. No native execution
claimed until the operator runs it.

The first revised cleanup implementation passed [396/396 CI tests](https://github.com/bugrakoc/AI-contained/actions/runs/47203821084) at 536e0260f1f208b29ead12cf806cc1a45cecf3bd (16.488s).
Follow-up hardening: cross-check the published build's durable receipt before
removing its context, reject premature CID evidence, resolve mount aliases
inside the rootless storage namespace, and check named volume bind devices.
Explicit cleanup returns nonzero if unresolved resources remain, even when
some independent cleanup actions succeeded. A dry-run is an observation,
not deletion authorization. Earlier reconciliation-only tests have been
replaced with abort-and-clean tests; pre-checkpoint-2 coverage remains.

Exact revised cleanup implementation CI: [399/399 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47204255199), 16.638s, revision 2ab7358f52200054d28087fce2d00633a87c7b5c. All 377 pre-checkpoint-2 tests remain; 8 ownership and 14 revised cleanup tests pass. Native gate: run the regression suite, production cache status, production cleanup dry-run (expect no actions with protected historical cache), then the opt-in isolated cleanup probe. The probe's clean dry-run should propose exact stopped-container removal followed by its owned disposable stage removal. Approved cleanup should return cleanup_complete=true, leaving the journal only; repeat isolated dry-run to verify no remaining actions. Do not run destructive cleanup against the real cache for this gate. Real Podman inspection and deletion behavior still requires the operator test. Verified archive reuse, bounded retention, automatic normal-operation stage disposal, failed candidate and builder cleanup remain open within M3.5.

### Native compatibility: explicitly approved stopped external consumers

Native Fedora revision 3f7290e: 399/399 tests in 10.101s; production
cache status unchanged (193107 bytes protected), production dry-run
proposed no deletion. The isolated stopped-container probe ran and the
dry-run verified its exact disposable container. Stage removal was
correctly blocked by DaVinciBox, which binds both /tmp and / (the latter
at /run/host). Operator observation: exited, PID 0, not running, paused
or restarting, restart policy no. No external container was changed.

`cache clean [--dry-run] --allow-stopped-container FULL_ID` supports
repeatable full immutable IDs, never names or prefixes. No exception is
persisted. Only actual overlapping external consumers are exempted; project
names and project ownership/component labels are excluded. All mount,
stage identity, tree, receipt and ownership checks still apply. The
approval digest includes the requested IDs and per-stage matching names,
states and overlapping paths; reobserve under the lifecycle lock after
approval and immediately before removing the stage. The external
container is never removed, stopped, restarted, or reconfigured.
Unknown, changed, active or unapproved overlapping consumers remain
blocking. The operator must keep explicitly approved external containers
stopped throughout cleanup: the lifecycle lock does not prevent unrelated
Podman clients or systemd from starting them between observation and
deletion. This is a bounded operator-approved exception, not an atomic
external-container fence. No migration implementation changes.

### Native scoped cleanup checkpoint — passed (2026-12-03)

Exact implementation revision 0828d2ea003c21167bce2e6916e5505e47dbb4b3:
[405/405 CI tests](https://github.com/bugrakoc/AI-contained/actions/runs/47206114997)
in 17.898s and operator Fedora regression 405/405 in 10.576s.
The isolated probe operation 7e7e2543aff0f4573b080bd0e27df928 was
explicitly cleaned under reviewed plan
5486f0a4fd13c9510df988a92538c5a47d99701be5a4f1170fe28bd7ad9f02ef.
Dry-run and approved plan matched, with exactly two actions:
remove-stopped-container and remove-stage. DaVinciBox's full ID was
approved solely as a stopped overlapping consumer of / and /tmp.
Post-clean result cleanup_complete=true, remaining actions, retained,
and blockers all empty. Isolated status reports stage-cleaned,
stage_cleanup=done, phase=failed, container_id=null, no unknown entries
or unverified stages. Failed operation was not resumed or published.
DaVinciBox still exists, exited, restart policy no. Real production
cache unchanged: both historical Python/APT slots and build receipts
verified protected-v1, original APT resolution verified, historical
Execution cache protected, 193107 total archive bytes, no blockers,
no operations, no unknown entries or unresolved stages.
Native operator evidence is not independent direct access to host files.
Scoped manual cleanup and stopped external compatibility gate passed.
No probe repetition required. Automatic stage disposal, failed image
and builder cleanup, verified cache reuse, retention limits, sanitized
diagnostics and final M3.5 acceptance remain open. M3.6 not started.

### Checkpoint 3b / 4a — operation-scoped disposal and exact cache hits

New package CLI operations include a digest-bound approval envelope for
cleanup of only resources created by that invocation. The original
acquisition and build plan/receipt schema is unchanged. Synchronous
success and failure invoke the same manual cleanup safety machinery
inside the existing lock; uncertain interruptions remain protected.
No previous operation, archive, image, persistent data or historical
evidence is deleted automatically by this checkpoint. Cleanup refusal
does not turn a successful build into a failure or mask an original
package error; the separate cleanup result reports incomplete cleanup.
The operator can explicitly specify stopped external full IDs on the
mutating package command, with the same stopped-state and mount checks.

An exact existing, complete, uniquely ownership-bound acquisition can
be a read-only cache hit on `packages acquire` (no download or new
approval token). CLI build/build-plan require exact current acquisition
plan, strict receipt JSON, complete archive byte/hash/lock verification,
current host review and unique published ownership. Build still needs
fresh approval; its envelope binds the verified cache report, rechecked
under lock. Prior unresolved build resources for that slot block retry.
A completed build receipt, expired/future-dated acquisition (local
receipt mtime, seven days), mismatch, interrupted publication, unknown
ownership or corruption refuses reuse and never overwrites an existing
slot. No cross-plan/source-hash fallback. Retention count/expiry
deletion, archive/receipt separation, cache overrides, failed image
and external builder removal remain open; this is not final M3.5.

Exact checkpoint 3b/4a implementation CI: [414/414 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47207734478), 21.753s at 772b3b99093166fa720f4d136ceb262d6095102b. All 405 previous regressions retained; 9 new tests cover both ecosystems' exact hits, corrupt/expired/unknown ownership refusal, source/transaction mismatch, known failure cleanup isolated from older stages, uncertain interruption preservation, fresh build approval and context cleanup, and preservation of original failure when cleanup is unavailable. Native gate: regression, historical status, a separately approved new exact Humanize acquisition, repeat acquire (read-only verified cache hit, no network/download approval), build-plan, fresh explicitly approved offline build, automatic context cleanup result, final inventory. Existing validated M3.4 slots are not reused across the new source hash. Use the normal cache root to keep historical reviewed base evidence accessible. If a broad external bind consumer is present, explicitly provide its full stopped ID on the mutating package commands and keep it stopped. Do not activate the candidate. APT equivalent native test and retention/receipt separation remain subsequent gates. No actual acquisition or build by repository author; operator approval required.

### Native checkpoint 3b/4a — Python exact cache hit and automatic cleanup passed (2026-12-04)

Operator fast-forwarded to dcc2cd1a657e153ebc3649f43473c974d3aa9a74
(implementation 772b3b99093166fa720f4d136ceb262d6095102b).
All 414 Fedora regression tests passed in 10.222s; pre-test inventory
had no operations, blockers, unknown entries or unverified stages and
193107 historical archive bytes. Historical Execution evidence, both
M3.4 package slots and APT resolution remained protected.

Humanize 4.17.0 was acquired with explicit operator approval while
the reviewed M3 deployment was stopped. Exact review plan
b53559a6ea8dcf677aa4ad67fa4a3cbb41e9a188a162cfbcdc962121593e44c4;
acquisition plan and slot
efd5728dcaa86f8d9f6ad2d708b865eeb6429f22f9baea9bd24971391060e853;
approval envelope
7d51ac93bfdcd0b64e7fe7d7694de4550c08e3f8bc30f50a66c2f951d8051f9c.
Wheel humanize-4.17.0-py3-none-any.whl, 133715 bytes, SHA-256
02d0899527760efe18011944f882df4970943b4cdff7b5a0ba7fed43a576ef98.
Acquisition operation 922701f07c5c99770a5d98873ce27713 published;
automatic cleanup complete, no disposable actions remained. The
repeated identical acquire returned cache_hit=true, download_required=false,
build_authorized=false, without another prompt or download.
Acquisition record SHA-256
69e87f0addfc398453771fdd463443b6f6f6f0d129bc94ee44af0cf897518ff3.

Build preview and explicitly approved offline build matched plan
49d4298c56c9678cc76699dc1a0264c99e8c1cc334cc8999be354c51dc4997ff;
approval envelope
9bf24d8b977c60baf5dc3a572d4512bbd7e43c368c67f8dcb8733530d8cec68d.
Cache report matched repeated acquisition, network=none, pull=never.
Candidate localhost/ai-contained-execution:pkg-v1-dd194f872119b9a8b42d0f15,
immutable image f6591eaeb44bb6755622df97c3ab3a7ad90b8219cd1de95f9f4bfd9dbf270a6c.
Build operation c687f0e3367c917c54a23ac86591d7df published; automatic
remove-stage completed with stage_cleanup=done, observation=stage-cleaned,
remaining actions, blockers and retained empty. Both operation approvals
specified the same previously reviewed stopped DaVinciBox full ID.
No separate DaVinciBox post-state inspection supplied in this batch.
Final inventory: three verified slots and build records, original APT
resolution verified, legacy evidence protected, 326822 archive bytes,
zero unknown entries, unresolved stages or blockers. Final ordinary
cleanup dry-run without stopped-ID exceptions: no actions, no retained
resources, no blockers, cleanup_complete=true. Review/acquisition/build
and approval envelope digests independently recalculated from operator
JSON and matched. Native evidence is operator-supplied output, not direct
independent access to filesystem or image bytes. New image receipt
runtime_validated=false, independent_attestation=false, activation_authorized=false;
no candidate runtime smoke or activation in this batch.
Python native happy-path gate passed. Actual failed-build retry and
APT equivalent native path not yet tested; synthetic CI tests passed.
Successful archive retention currently intentional pending next checkpoint.
Keep all historical artifacts and this new evidence. No repeat Python
acquisition/build needed at this revision. M3.5 remains open.

### Checkpoint 5a — successful archive disposal, durable evidence and keep policy

New CLI acquisition plans carry archive_lifecycle=managed-v1. Older plans
(including the native 2026-12-04 Python validation) stay protected; no
retroactive adoption. New managed build receipts carry the archive policy
from the explicit build approval. Default success removes only the
verified bundle directory after the owned build context is cleaned,
with the same consumer and filesystem checks, preserving acquisition
and build receipts and journals. Intent and completion receipts bind
their exact hashes and operation IDs; incomplete disposal is reported
and retained, not silently reconciled. Inventory explicitly distinguishes
disposed-verified-receipt from byte-verified archives. No image removal.
`packages build --keep-cache` retains successful archives within age
(default 7 days; optional --cache-max-age DAYS, 1–365) and size
(default 2 GiB; optional --cache-max-size BYTES, 1–2147483648) limits.
Limits without keep-cache, or on another command, are refused.
Explicit cache clean previews eligible successful managed archive removal;
a subsequent approved clean is needed when a keep limit expires.
Failure retention/count, fresh reacquisition after expiry, --no-cache,
aggregate cache limits, diagnostics and failed candidate/builder cleanup
remain open. These limits are not filesystem quotas. No legacy receipts
or historical source inputs changed.

Checkpoint 5a exact CI: [423/423 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47388118961), 15.824s at 5ef18e5f1df698692f967747b0346dba2470947f. All 414 prior tests retained; nine new successful archive disposal and keep-policy tests pass, including both ecosystems, expiry, size cap, legacy protection, approval drift, tampering, and interrupted disposal.

### Checkpoint 5b — unbuilt archive retirement and no-cache attempts

`cache clean --dry-run` previews retirement of verified, uniquely owned
managed unbuilt archives older than seven days, or older resolved failed
build bundles beyond the newest one. The 2 GiB per-bundle verification
cap remains in force. Only unbuilt acquisitions whose related build
stages are all disposed and whose failed candidate tags are absent
qualify. Use `cache clean --discard-slot FULL_PLAN_SHA256` (preview first)
to explicitly retire an otherwise eligible unbuilt managed bundle.
The ordinary clean command needs fresh approval for deletion. Historical,
corrupt, incomplete and unresolved resources are not adopted or deleted.
Successful build archive disposal uses its distinct intent/completion
receipts. Unbuilt retirement preserves the original acquisition receipt,
journal and separate retirement intent/completion records. An interrupted
retirement is retained, never automatically reconciled. A new CLI plan
after verified retirement incorporates its predecessor receipt digest;
this is a fresh acquisition, not resumption. Chain length capped at 32
to fail closed rather than overwrite evidence.

`packages acquire REVIEW --no-cache` selects a distinct fresh acquisition
identity without reusing a normal cached bundle. Repeat --no-cache on
packages plan/build-plan/build for that acquisition. If that no-cache
acquisition already exists awaiting build, a duplicate acquire refuses
reuse and requires explicit cache clean --discard-slot before another
download. On known build failure the same approved invocation attempts
to retire its own verified bundle after its disposable stage is cleaned;
if blocked, manual cleanup remains available. Success disposes archives
by default. No-cache cannot be combined with keep-cache or age/size
overrides. Completed build receipts are not overwritten, and no-cache
does not grant permission to create duplicate candidates or bypass fresh
acquisition/build approval. New plans are source-hash-bound; all earlier
unmarked plans remain protected.

Exact checkpoint 5b CI: [430/430 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47388709113), 16.227s at e478345e4708268171b006a3cd6454081b6f099d. All 423 prior tests retained; seven new retirement tests passed (expired-to-fresh generation, newest failed-bundle retention, no-cache failure cleanup, APT explicit discard, legacy and unresolved protection, tamper and flag conflict). No native validation yet. Native gate: 430 tests and protected 326822-byte inventory; new APT tree acquisition, repeat exact cache hit, separately approved offline build with keep-cache size limit deliberately below the archive size to exercise disposal, and a new Python Humanize no-cache acquisition and offline build with matching flags. Successful build receipts must remain verified with bundle_integrity=disposed-verified-receipt and archive_bytes=0; final present verified archive bytes should return to 326822. Keep DaVinciBox stopped during mutating commands and specify its approved full ID, no activation. Actual failed-build retry, explicit retirement, and runtime smoke on real Podman remain separate gates.

Limitations: currently retention of earlier eligible bundles is enforced on
explicit approved cache clean, not an automatic cross-operation sweep.
The one-failed-bundle policy covers safely disposable managed failed
bundles; unresolved or unverified resources stay protected even if limits
are exceeded. No global aggregate quota across all protected, pending or
explicitly kept bundles; size limits are per verified bundle, not peak
download disk quotas. Managed archive age uses local receipt mtime;
successful keep policy age overrides 1–365 days and size up to 2 GiB.
Diagnostic logs, automatic subsequent-invocation retention integration,
safe failed candidate and builder cleanup, final native validation and
M3.5 readiness remain open. No M3.6 changes.

### Native checkpoint 5a/5b — APT default archive disposal passed (2026-12-04)

Operator regression: 430/430 in 10.525s; initial inventory had 326822
verified archive bytes across three protected historical slots, no
blockers, unknown entries or unverified stages. The supplied excerpt
does not include the git revision command; test count corresponds to
checkpoint 5b CI e478345e, and the acquisition plan records source hashes.
Approved tree 2.2.1-1 acquisition plan/slot
a497fa0cd273ac9f9c3a160d3356302a7404023b34b8f2600283bd81a0cd2cb9;
review plan
415e1db2d33f291e79ae74818acb8c7908390082429dc351b0462a8f6c9db327;
approval envelope
8e7ddf5b397e4bc5afac68c3b4b822703c4930c92c0d8af91201446dd3cf77cb.
Archive tree_2.2.1-1_amd64.deb, 59392 bytes, expected SHA-256
123f5e15790fee551c52f56bb930e3eadd77f74af0819c8bec243e26521e98f5.
Acquisition f02b58c990947fe7253dc8e860bd7e45 published; automatic
cleanup complete. Build approval includes cache_hit=true,
download_required=false, verified exact archive bytes, separate
build approval. No repeated standalone acquire output was supplied:
native cached-bundle consumption passed, standalone cache-hit gate
not independently demonstrated for APT in this run.
Build plan
1a0249c74c1c6caf5cf595803ccad486427ef9571b22d5378eac601a1e85cbb7;
approval envelope
eeafe33e0a40796cac3779b76c12c153ff4d3a0ad1fa734e98a4eb1d112234a2;
candidate localhost/ai-contained-execution:apt-v1-6b85fec401b0ad399bb518dc,
immutable image 4fc6cab66baaa8448f89af6cb6c5b4d56daa886ea93c941358025a7d727d507e.
The operator chose the default keep=false policy, seven days, 2 GiB
(not the custom keep-cache size-limit test described above).
Build operation 1ac9550fd47848771a6037896375c8c8 published;
automatic remove-stage and remove-archive-bundle completed.
Both mutating commands included the previously reviewed stopped
DaVinciBox full ID; no separate post-state observation supplied.
Final inventory: all four build receipts verified, new managed APT
slot disposed-verified-receipt, archive_bytes=0, archive_count=0;
three historical slots unchanged with total present archive bytes
326822. Original APT resolution and legacy evidence protected.
Zero blockers, unknown entries and unverified stages. Final ordinary
cleanup dry-run no actions or retained resources, cleanup_complete=true.
Review/acquisition/build and both approval envelope digests independently
recalculated from supplied JSON and match. Evidence is operator output,
not direct host or image inspection. runtime_validated=false,
independent_attestation=false, activation_authorized=false. No
activation or new runtime smoke evidenced. APT default success disposal
gate passed; no repetition needed. Native Python managed disposal,
standalone APT hit, actual failed retry and explicit retirement,
keep/no-cache overrides, diagnostics and failed candidate/builder
cleanup remain open. M3.6 not started.

### Checkpoint 5c — failed candidate and structured diagnostics

Manual cache clean may propose removing a failed build candidate only
when the private stage's exact iidfile, sole candidate tag, immutable
image inspection, operation/plan/component labels and stage snapshot
agree; no completed receipt, reviewed base, published journal or
retained slot may refer to that image. All local containers including
external builders must be inspectable and none may use the candidate.
The plan binds the candidate identity and container image inventory;
recheck immediately before nonforced image rm --no-prune by immutable
ID and verify absence. Separate approval is required, then a fresh
cleanup plan for its stage. No automatic candidate deletion. A missing
iidfile, multiple tags, unknown builder, changed image or active
consumer blocks removal. Arbitrary intermediate builder identities
are not durably recorded by Podman build; retain them rather than
infer ownership or prune. Existing --rm/--force-rm build flags handle
ordinary intermediate disposal. Direct external Podman actions are
outside the cooperative lock.

New CLI operation approval permits rotation of three structured private
diagnostic records (30-day expiry checked on next approved operation;
20 MiB ceiling, individual records capped at 4 KiB). Allowlisted fields
only: operation ID, kind, phase, plan digest, cleanup completion;
no raw stdout/stderr, argv, environment, paths, package output or
secrets. Never rotate journals/receipts, unknown entries, future-dated
or unsafe diagnostic files. Status reads records without mutation.
Diagnostic failure does not replace the original operation outcome.
No claim of full builder cleanup or aggregate archive quota.

Checkpoint 5c exact CI: [438/438 tests](https://github.com/bugrakoc/AI-contained/actions/runs/47393086270), 16.855s at ae1001f846090ccd20a57a69a7a8f40ad66422f0.
Eight new tests cover explicit exact candidate removal followed by
separate stage approval, consumer/unknown builder/tag/label drift,
automatic image removal refusal, missing iidfile, untagged image
preservation, diagnostic count/expiry, journal preservation and
unknown/linked diagnostic files. First implementation CI at 6fbf5a9
failed due to a malformed source-hash string literal; fixed at ae1001f8.
Subsequent mutating package invocations report eligible prior unbuilt
retirement candidates, not an implicit deletion authorization. Diagnostic
rotation happens only after a newly approved operation; no raw package
output is retained. Diagnostic expiry is not a background timer.
Native gates: full regression, protected and disposed receipt status,
fresh Python no-cache acquisition/build, explicit retirement and fresh
generation, keep policy, native exact candidate deletion. New opt-in
`scripts/m3-failed-candidate-probe.py` creates one unique offline
FROM-only image using the reviewed local base and an isolated cache,
then leaves the synthetic returned journal unpublished. No RUN,
production bind, image pull, activation, or deletion. Preview exact
candidate removal, approve it, then preview/approve stage cleanup
separately, specifying the full stopped DaVinciBox ID for stage cleanup
if needed. Nonforced image rm --no-prune must refuse image dependencies
(https://docs.podman.io/en/latest/markdown/podman-rmi.1.html).
The probe is a native validation helper, not proof of real package
failure recovery. Unidentified intermediate builders, candidate
without exact iidfile, renamed images and interrupted publications
remain protected. No aggregate quota, no automatic cross-operation
deletion, no M3.6 changes. Native validation remains pending.

### Native checkpoint 5c — Python default managed disposal and diagnostic recording (2026-12-04)

Operator fast-forwarded to 3bb751163020ee2b26490bff16cc151829754a44
(implementation ae1001f846090ccd20a57a69a7a8f40ad66422f0).
Native regression: 438/438 in 10.443s. Initial inventory: four
verified build receipts, 326822 present historical archive bytes, no
blockers, unknown entries or unverified stages. The operator used
default cache options, not --no-cache. Fresh approved Humanize
4.17.0 acquisition review
837c3dea28e12d29e6aff891f6f00195f9cfaad5b9d755e61f63c9192dbaf4b9,
acquisition plan/slot
6c005d64d6a89d741f748053c6e240ea8ed5b531e04c6bd361388a5008c7b5f0,
approval envelope
86bc1f383af04c7e71cfcbe32f955b5746c8fe8997493c8be95e1e2f12b050a2.
Wheel 133715 bytes, SHA-256
02d0899527760efe18011944f882df4970943b4cdff7b5a0ba7fed43a576ef98.
Acquisition e0379b1fbb08d85c91b77e714a18e294 published, complete
cleanup. Repeated standalone acquire reported cache_hit=true,
download_required=false, build_authorized=false.
Build plan
4504a5327831f025af956c5a1c709253bc2666703273063113f5399cd70877ba,
approval envelope
f4051e8457a845c467527d3f187f019b0f6b0791ba5bc83293395a841ca46c23;
candidate localhost/ai-contained-execution:pkg-v1-ef843514098abae4255aac61,
immutable image 152c898693f35ff3f3b5f029e8e9dcd27f3676de36043854f457823f57a4b0ea.
Build 671c565971aad9bb711246a5e28516cd published. Offline build with
default keep=false, 7 days, 2 GiB; automatic remove-stage and
remove-archive-bundle completed. Both approvals specified previously
reviewed stopped DaVinciBox ID; no independent post-state inspection.
Both operations recorded structured diagnostic entries, total 646
bytes, count 2, expired_count=0, raw_output_retained=false, each
phase=published and cleanup_complete=true. Recording passed; native
rotation/expiry not exercised. Five build receipts verified, two
managed slots disposed-verified-receipt with zero archive bytes,
three historical slots preserved with total 326822 bytes. Original
APT resolution and legacy evidence protected. Final ordinary cleanup
dry-run empty, no blockers or retained actions, cleanup_complete=true.
Review/acquisition/build and both approval envelope digests independently
recalculated from operator JSON and matched. No direct host access,
candidate runtime smoke or activation; runtime_validated=false.
Native default Python and APT managed disposal now demonstrated.
No-cache, keep override, native diagnostic rotation, isolated failed
candidate probe, explicit retirement/fresh generation and real
failed-build retry remain open. No repeat default build needed.

### Native failed-candidate probe: template compatibility correction

The isolated FROM-only probe created unpublished candidate
localhost/ai-contained-execution:pkg-v1-f10a9823e09bb3805f613071,
image 23ceabe71b887480c9c08317f5dabe13c326f51c0702b687f6c9632c2ceb0888,
operation ec9271961b635f3e716283e79d6b9f99, phase returned.
Native read-only cleanup preview refused removal; direct read-only
verification identified Podman exit 125 evaluating the Go-template
field .Id inside json. Native .ID is the documented template field
(ordinary JSON uses Id). Correct only the template and require exact
inspection arguments in the mock, including a dedicated regression.
No changes to ownership, image consumer, immutable identity or removal
approval checks. Existing probe can be reused; no new image necessary.
Native removal is not yet validated.

### Native local repository digest correction

439/439 native tests passed (10.418s) at 21d7bc220a442da21af1efe1ce86f68b083d654e; corresponding CI run 47395246256 succeeded. The template now works, but the native read-only preview still refused the candidate because Podman reported the synthesized local manifest reference localhost/ai-contained-execution@sha256:505ffb0101a56feffa8db370e12e25b395cbace90bc7dbd96bb8388612b5c58f. The inspected image ID, sole candidate tag, operation ID, plan digest and component label exactly matched the isolated probe. Accept an absent/empty digest list or exactly one well-formed SHA-256 manifest reference in the sole candidate's repository. Foreign, malformed, duplicate and multiple digest references remain protected. The complete metadata is still hashed into the reviewed action; changed digests invalidate approval. Manifest digest is not image identity or provenance. All iidfile, receipt, ownership, sole-tag, consumer and nonforced --no-prune removal requirements remain in effect. No native deletion has yet occurred. Reuse the existing probe.

### Native failed-candidate cleanup gate passed (2026-12-04)

Exact implementation 8fc8764ae1eab1b60db9c52d7e3651cf2bcdffa0:
442/442 Fedora tests in 10.316s; 442/442 CI tests in 16.719s
(run 47398459920, job 145270154040). Both native Podman inspection
compatibility corrections validated using the original isolated
FROM-only probe, without rebuilding. Probe operation
ec9271961b635f3e716283e79d6b9f99, phase returned, candidate
localhost/ai-contained-execution:pkg-v1-f10a9823e09bb3805f613071,
image 23ceabe71b887480c9c08317f5dabe13c326f51c0702b687f6c9632c2ceb0888.
Image cleanup preview and approved plan matched
0c1d73683a0d1196820ddc506c1bd94c013c8230e0d1175c171a76c23a425706;
exact remove-failed-candidate completed and absence checked by CLI.
No stage deletion under that approval: overlapping external bind
consumer correctly blocked it. Separate stage preview and approval
92d7623e009f3bc6edb668636c0fd74732de34c1beb5e14f20365adef8bcd450
matched; digest independently recalculated from supplied JSON.
Four-entry stage snapshot
4c1c7be7180794bf6c0212ff89708508fca3cc82061a653403ab023bd617be2c,
identity [53,20108], unchanged. Explicit stopped DaVinciBox full ID
482a77d23a9065ac5fe70c782fd83a7f6e24810fe6d2c967565a9848739ca76c
verified exited, PID 0, no restart, overlapping / and /tmp.
Exact remove-stage completed; cleanup_complete=true, remaining
actions/retained/blockers empty. Final isolated inventory:
stage-cleaned, stage_cleanup=done, phase returned (no publication
or resumed operation), journal digest
88b729e72d18dd21675bcb9cf75849eb626828e756e6acabf7516fa75ef0e77c,
zero slots, zero archive bytes, no unknown entries or unverified
stages, final ordinary dry-run cleanup_complete=true.
Independent operator post-check confirmed davincibox Status=exited
RestartPolicy=no. Normal cache inventory still has five verified
build receipts, two disposed managed slots, three historical bundles
totalling 326822 bytes, protected resolution/legacy evidence, two
diagnostics totalling 646 bytes, zero blockers, unknown entries
or unverified stages. No persistent or archive deletion authorized
during either probe cleanup; no activation. Native gate for exact
unpublished candidate removal and separate stage removal passed.
Evidence from operator logs, not direct host inspection. Synthetic
post-build abort does not demonstrate actual package build failure
retry; no-cache, keep override, retirement/fresh generation and
diagnostic rotation native gates remain. Unknown intermediate
builders remain protected. M3.6 not started.

### Final native batch helper

`scripts/m3-final-cache-validation.py [full stopped external container ID]`
uses a newly created private XDG_CACHE_HOME but leaves the real deployment
registry unchanged. It executes the ordinary CLI with interactive approvals
for each acquisition, build and cleanup. No production package inputs,
runner overrides or deployment changes. Negative fixture cowsay 6.1 is
pinned to the PyPI wheel SHA-256
274b1e6fc1b966d53976333eb90ac94cb07a450a700b455af9fbdf882244b30a
(https://pypi.org/project/cowsay/6.1/); it has a console entry point
(https://github.com/VaasuDevanS/cowsay-python/blob/main/pyproject.toml),
outside the v1 wheel policy. The helper checks the actual wheel metadata
without importing it. Expect a real failed offline build, fresh approval
and second failed build using verified cached bytes, explicit retirement,
fresh acquisition, no-cache duplicate refusal and failed-build retirement.
The persistent rejection is not evidence of successful retry following
a transient build failure; that distinction remains documented.
APT tree tests standalone cache hit and keep-cache (1 day, 65536 bytes).
An independently acknowledged time fixture ages only the isolated kept
acquisition receipt and one existing diagnostic timestamp; bytes and
inode must remain unchanged. Scoped cache clean disposes the expired
kept archive. Humanize no-cache success tests removal plus diagnostic
age/count rotation. The normal cache inventory and presence of all prior
candidate image IDs are compared before and after. No global prune,
manual image deletion, production timestamp changes or activation.
Two successful test candidates and isolated evidence remain for review.
This helper is opt-in, not part of ordinary installation; native execution
pending. Failed-bundle count across multiple independent failed slots
remains regression-tested rather than a separate native fault fixture.

Native final helper first attempt stopped before acquisition: isolated
XDG_CACHE_HOME also changes historical Execution build evidence lookup,
so an empty isolated cache cannot satisfy ordinary package planning.
The initial helper hid stderr of read-only CLI commands. Corrected the
helper to expose CLI errors and, under the existing lifecycle lock,
verify and copy only required historical receipt/lock/manifest/archive
bytes into a fresh isolated namespace. Copies are bounded, private,
exclusive, no-follow regular files; archive hashes and source evidence
are checked, logs excluded. The ordinary CLI independently verifies
the copied historical evidence and compares the reviewed base and
transaction with the normal-cache plan. No production implementation
or historical evidence modification, no symlink or verification bypass.
First attempt created only isolated setup files; no acquisition or
build was reached. Native rerun remains pending.

### Native final batch: negative phases passed; continuation required

Operator log from isolated /tmp/ai-contained-m35-final-sp6nzux8:
normal cowsay slot 7f7316263546926e2c2f0ebf60196c313ee91bd094e6c2b4e05ada598dc5d813
verified wheel 25560 bytes, exact repeated acquisition cache_hit=true,
download_required=false. Separate fresh build approvals produced known
failed runner operations eaaca387fc825a778b992b96b52793c9 and
3727a5f69cc65263bb915a1ea1a0fcb7; both automatic stage cleanups complete.
Explicit retirement plan d173b198d65f10af94a2a38834443fd2f0406d2aea63e91df974c72e18cc47ad
completed, fresh acquisition 89e706627a372988899a55d593793d1f75a32d543b9c48abae2e8369fd33ca63
has archive_predecessor, then explicitly retired under plan
9bec09d8e0a94185943e49695d272172aec391cade0ec05c745f4cf5b784d862.
No-cache acquisition aeffb59f13fb1c350632b41edb30accb5c37264a5d9c957a0fe0ebdbb7d4133a
completed; repeat rejected without mutation; failed build
3c174d18d80b45018d6fc4645a5b1645 automatically removed stage and retired
bundle, cleanup complete. Native known failure/retry, explicit retirement,
fresh generation, and no-cache failure gates passed; actual underlying
runner failure reason is not retained (metadata fixture has console
entry point, but sanitized logs do not independently prove why runner
failed). APT planning stopped before acquisition due to helper's
65-character typo in tree checksum. Correct Debian official checksum
123f5e15790fee551c52f56bb930e3eadd77f74af0819c8bec243e26521e98f5
(https://packages.debian.org/trixie/amd64/tree/download), 59392 bytes.
Validate all fixture locks before any mutation. Continuation validates
the three retired slots, six journals, three cleaned failed builds,
absence of their candidate tags, and diagnostics; creates a new
corrected review file without overwriting original. No replay of failed
operations. Retain exact approvals but echo the phrase beside the prompt
in the test helper using a stdout PTY, never write child input.
M3.8 guided approval UX added to roadmap as mandatory release gate.
Remaining native APT keep/expiry, successful no-cache and diagnostic
rotation/expiry. Normal-cache equality compares before/after continuation;
historical inventory baseline also checked against previously observed
five receipts, 326822 bytes and two diagnostics. No production code changed.

Native continuation revalidated the complete negative checkpoint and
corrected APT plan (slot 764af5e0e999e5a9f3551986d47f26b6fcbe8c8f6f22d45810921195e2540057).
No APT approval was given; prompt appeared amid JSON, and operator
cancelled/expired it after 600s. The helper forwarded stdout through
a PTY but stderr directly; Python input/readline emitted the prompt
on stderr, so the display-only phrase duplication never triggered.
Merge both child output streams into the same PTY, keep actual
interactive stdin unchanged, never write approval input. Add real
subprocess regression for split-stream prompt and a fixture reuse
regression. Existing tree-reviewed.json may be reused only after strict
identity verification; no overwrite, even following declined approval.
No acquisition, build or deployment changes authorized in failed
continuation. Negative test evidence remains valid; retry only remaining
independent phases.

### Native APT keep-cache checkpoint passed

Native run at 54e64b90c2c44cf12d4b4a6bacb764ec292715fd restored
the negative checkpoint; prompt relay displayed both exact approval
phrases after complete JSON and operator approved them. APT tree
2.2.1-1 acquired with verified 59392-byte archive, SHA-256
123f5e15790fee551c52f56bb930e3eadd77f74af0819c8bec243e26521e98f5.
Acquisition slot 764af5e0e999e5a9f3551986d47f26b6fcbe8c8f6f22d45810921195e2540057,
operation b8e6a96d7541d7f469f3046303ca340c, record
1e8bcd06ff32105dea1f7e29a2714f96905e3008405ef540912facad4b0ac037.
Standalone repeat cache_hit=true, download_required=false, unchanged
inventory. Offline build plan
2d520fd22ada82c67687ebdb3e1d9d4fca98c839351c984797ad652ea07af0ee,
operation 58600736da75bf0653cfcfc31b208793, candidate
localhost/ai-contained-execution:apt-v1-b3a4fb50f5bc3ab6e02d0697,
image 49c8b49d621c0c7ad38ad726d48f6a0f13eeafaa64afdaa07e549abda672fc3e.
Approval digests cbf91509f0926f60c7beb4eff1dbe3aba7e730f9581d83ae7df9dcc27da6c1f8
and 9fd7dd133e4107a8acf26f6e49421e7d0357d229e584e2b0a21c12c19b51a6b2
independently recalculated and match. Policy keep=true, max_age_days=1,
max_archive_bytes=65536 bound in approval and receipt. Automatic
remove-stage completed, archive retained verified, candidate present,
no activation or runtime attestation. Timestamp fixture was not
approved; helper stopped before timestamp mutation. Extend continuation
to verify kept APT receipt and published ownership journals and skip
already-completed APT acquisition/build, recheck current plan.
CI run 47403437338: 443/444 passed, one helper test assertion failed
because the command echo contained the prompt literal before actual
output; correct to match actual last prompt occurrence. Real native
prompt display already passed. No production code changes. Expiry
and successful no-cache Python build remain open.

### Native expiry and rotation checkpoint passed

At dcb0152229a339c7ad4cf93f8d03070179bbc739, CI run 47404035621,
job 145289714608: 444/444 tests in 16.454s. Native continuation
verified both preceding checkpoints. Explicit timestamp simulation
approved; only isolated APT acquisition receipt aged 172800s and
diagnostic for operation 3c174d18d80b45018d6fc4645a5b1645 aged
2678400s, with byte digest and inode checks. Helper verified exactly
one expired diagnostic. Scoped archive cleanup plan
1363b06644b8339830086b221f06017172794ace54e75aa0b4275b0abeb11c57
approved and completed: exact 59392-byte APT archive removed, verified
build/acquisition evidence retained, no image/persistent deletion.
Helper checked clean dry-run and disposed-verified-receipt.
Fresh no-cache Humanize 4.17.0 acquisition
eac7bdebb9e0e23f6b8134d5041b26032c8331161ac795da773ec74de07d70ee,
operation 4af95e32032d97a84b73e6921016b6f9, journal digest
49fd912d1287ed2216b43d91987b48b12ad492543d682e4630cd67f9e4df1c4c,
verified 133715-byte wheel, cleanup complete. Before proceeding to
build helper checked diagnostic count=3, expired_count=0 and aged
record absent, demonstrating expiry and bounded rotation.
Build plan 43073594b22ec9f3a4ca6846ba92e4cea0c4551640a28b083da7e98f263e9f64
for localhost/ai-contained-execution:pkg-v1-b08f94e29c0bc3065a05f95c
reached approval prompt, but approval not authorized/expired. Phrase
duplication did not appear at this prompt; exact cause unconfirmed.
No build reached. Recalculated all three approval envelope digests
from operator output and matched. Finish only the pending build via
ordinary CLI with fresh exact approval, no helper replay; then compare
final isolated/normal inventories and candidate presence. No production
implementation changes or activation. Native successful no-cache build
and final inventory verification remain pending.

## Final native validation and readiness review (2026-12-04)

Operator completed the last pending build directly through the ordinary
CLI at the dcb0152229a339c7ad4cf93f8d03070179bbc739 implementation
(source unchanged by documentation commit e7323fd). Exact CI run
47404035621, job 145289714608: 444/444 in 16.454s. Last complete
native unit suite before helper-only changes: 442/442 in 10.316s at
8fc8764; the later two helper regressions were validated in CI, not
a new full Fedora unit-suite run.

Final Humanize 4.17.0 no-cache build:
- Acquisition slot eac7bdebb9e0e23f6b8134d5041b26032c8331161ac795da773ec74de07d70ee;
  verified wheel 133715 bytes, exact SHA-256 as earlier checkpoint.
- Build plan 43073594b22ec9f3a4ca6846ba92e4cea0c4551640a28b083da7e98f263e9f64;
  approval envelope fade3c9c70f8ef8d8430af20145fdda6f5daf554e043e820fb39384cafd54866
  independently recalculated from supplied JSON, matches.
- Candidate localhost/ai-contained-execution:pkg-v1-b08f94e29c0bc3065a05f95c,
  immutable output ID 979541d12d6ec8a9cb5b60729f5df164cb9bae06d75a80d6b8b1580bce035adf,
  operation 989b39460d8bf15e71bca2d64d2f9a8c, published journal
  14b33ddf684edbf69bb966ded68ba1619fe8ef9b85acaec4a991f5fa910a6eb4.
- Automatic remove-stage and remove-archive-bundle completed;
  cleanup_complete=true. No activation or independent runtime attestation.

Final isolated inventory at /tmp/ai-contained-m35-final-sp6nzux8/cache:
five managed slots, three retired verified receipts, two disposed
verified build receipts (APT and Python), ten ownership journals
(five published acquisitions, two published builds, three failed
builds), all five build stages cleaned. Zero package archive bytes,
blockers, unknown entries, unverified stages. Three diagnostics,
965 bytes, no expired records, raw_output_retained=false. APT build,
Humanize acquisition and Humanize build diagnostics remain; aged
failed-build diagnostic absent. All journals retained. Ordinary
dry-run plan 9819927e4a0bda2729a24f7b25a285a573d83256efd6fbbbc49853e713a5d7d3:
no actions, blockers or retained entries, cleanup_complete=true.
Normal inventory: same five verified build receipt identities,
two disposed managed slots, three protected historical bundles
totalling 326822 bytes; six operation journals, two diagnostics
646 bytes with unchanged record digests, protected APT resolution and
legacy evidence; no blockers, unknown entries or unverified stages.
Final inventories are operator-supplied local evidence, not a direct
host inspection. Final independent image-existence and DaVinciBox
state postchecks were not part of the ordinary CLI continuation;
image identity was verified at build publication, earlier probe
confirmed stopped external consumer unchanged, and no final build
image deletion was authorized.

Readiness verdict: recommended scoped M3.5 acceptance for the tested
existing Fedora rootless Podman deployment. Native gates passed for
inventory, ownership-bound cleanup, stopped-container coexistence,
failed-candidate image removal, automatic stage and successful bundle
disposal, verified Python/APT cache hits, real failed runner retry,
explicit retirement and new acquisition generation, no-cache
duplicate rejection and failure/success disposition, keep/age/size
policy binding and retention, simulated expiry, diagnostic count and
age rotation. Failure cause is sanitized, so the specific policy
rejection cannot independently be proved from the native log;
successful recovery from a transient failure is not claimed.
Multiple failed-bundle eviction, size-limit exceedance, unsafe
metadata and interruption branches remain regression-tested rather
than separately demonstrated native fault scenarios. Age/size policy
is per bundle; no hard global cache quota. Older eligible bundles
are surfaced for explicit scoped cleanup, not silently removed under
a later unrelated package approval. Unknown intermediate builders,
unverified resources and incomplete archive disposal/retirement
are deliberately protected; no publication resumption. Cooperative
locking is not fencing arbitrary external Podman actors. Historical
cache remains protected. Successful derivative images and isolated
test evidence retained; zero package archive bytes is not zero disk
usage. Optional native validation helper's intermittent approval
display remains unresolved; ordinary CLI completed the test, and
guided approval/progress usability is a mandatory M3.8 release gate.
Uninstall integration, active/rollback image retention, activation,
runtime validation of new candidates, portable provenance, fresh
install and broader release gates remain open. No M3.6 changes, no
main merge, no production release acceptance. Stop at maintainer
review; await explicit direction before starting M3.6.

## Maintainer acceptance (2026-12-04)

The maintainer explicitly accepted M3.5 within the scope of the final
readiness review (e47837bffe11c9ed52358d4c8df82b7dd808903b).
The milestone is closed; the historical checkpoint and readiness
records above are retained unchanged as evidence. The exact-revision
444/444 CI result and last full native 442/442 regression are distinct;
no fresh native run is claimed by this documentation-only finalization.
All review limitations remain in force. No new production implementation,
test execution, deletion, activation, host changes, main merge or
release is authorized by this closeout. Preserve existing local and
isolated evidence. M3.6 is not started; await explicit maintainer
instructions. M3.8 guided operator experience remains a mandatory
release gate.

## M3.6-S — Scoped ownership verification (2026-12-05)

Maintainer approved simplifying ownership/cache coupling after a portable
Humanize 4.17.0 acquisition on refreshed Execution completed but build
preview refused two unrelated-or-unclassified historical operation/resource
records. Acquisition bb5173f9d87bad9225298f90c98acf516c0551f10e7f7b5259b8bce05a61c82a,
operation b3e40c9f0fb3ae6ccacddeab68253a60, wheel 133715 bytes, expected
SHA-256 verified. Rejected records 8355a6415bc0fac6af58c120cc313ce1 and
ecd24fbf8c230ef637be27c232d23506; precise rejection cause not established.
No historical evidence removed or rewritten.

First bounded simplification: split full inventory from slot and exact
operation observation. Only validated sealed headers establish scope;
unrelated resource observations are not build/qualification prerequisites.
Same-slot and candidate/image alias checks remain, as do strict receipt,
archive, base, configuration, lock, approval and no-overwrite checks.
Unclassifiable headers still fail closed for slot scans because their
relation cannot be established. Exact newly owned cleanup uses only its
record and existing resource safety/consumer checks; archive deletion
still requires relevant acquisition/build ownership. Completed disposal
verification reads its two exact bound records. Explicit cache inventory
continues to report all damaged or abandoned resources; no new cleanup
authority or journal recovery path. Existing schemas retained for
compatibility; do not add recovery mechanisms. Further journal removal
is a separate design decision after native evidence, not a claim that
this pass eliminates the entire ownership subsystem.

Regression additions cover Python/APT unrelated missing stages, related
missing stages, unclassifiable records, exact cleanup and retention of
damaged evidence. CI and native retry pending. Keep the acquired slot;
no reacquisition or host cleanup required if scoped verification passes.

### Native scoped verification and reboot defect — follow-up (2026-12-05)

At 052e20c native 556 tests ran, 554 passed and two skipped; hosted
regression 47561365610 passed. Existing Humanize wheel reused; offline
build d9ccfcf3d91d1bf4b03eee2a9deee1e8f0c68614c61231dea86eefee2cf60b66,
image be539dfbb711ff98b707fa82de310f60237a3f9fc6afb92a23b905218b937bd6.
Both disposable context and archive disposal passed, receipt retained;
unrelated historical records continued to be reported. Disposable
qualification and activation-time qualification passed, containers
removed, activation and repair passed on portable CPU VM. Humanize
4.17.0 returned 12,345; workspace SHA-256 unchanged, all five volume
mappings unchanged, all three components healthy, SELinux Enforcing.
Before reboot, maintainer inspected the two older acquisition records:
both sealed headers validated, directories existed, inode numbers
277357 and 242038 unchanged, device numbers 52 recorded versus 54
observed. /home is Btrfs /dev/vda3[/home], subvolid 256. New acquisition
recorded [54,431628]. After reboot with derivative selected, status
and candidates both failed "Invalid ownership evidence for disposed
archive". No rollback or rebuild attempted. This confirms live device
identity is an inappropriate dependency for durable receipt evidence.

Follow-up separates completed metadata observation from live cleanup:
published records in receipt-only mode validate their sealed metadata,
without observing ephemeral stage identities or cidfiles; caller must
validate exact receipt layout, digest, archive bytes (when present),
current reviewed base and candidate identity/config/labels as applicable.
Unfinished operations still receive strict resource checks. Reuse of a
verified complete archive no longer requires its original device/inode
identity; completed disposal/retirement receipt verification and candidate
review/qualification use receipt-only observation. Explicit cache
inventory and every deletion path retain strict live resource checks;
old identity mismatches can still prevent cleanup and are reported.
No rewriting, rebinding, reconciliation, data deletion, or new journal
format. It is acceptable to retain an old bundle rather than infer
deletion authority. New regressions simulate device-number drift for
completed disposal/candidate review, retained archive, APT retirement,
and exact cache reuse with tamper rejection. Native reboot recovery
and subsequent rollback remain required; this is not yet M3.6 acceptance.

### Native post-reboot recovery — passed (2026-12-05)

At 927aaa23be85f7e431ae96b4ce2d5827121d336e, maintainer ran 560
native tests in 10.149s, OK (558 passed, two skipped). Status on the
already rebooted portable CPU VM succeeded, deployment stopped,
configuration afe879084ade58e13707a6e08ee8235a4f65437013a89c84eefbdd35ff7eb5fc
unchanged. Candidate review zero blockers, completed disposal receipt
verified, local candidate identity/config and published journal verified.
Explicit START passed with existing derivative be539dfbb711ff98b707fa82de310f60237a3f9fc6afb92a23b905218b937bd6,
no reacquisition, rebuild, reinstall or receipt rewrite. Humanize 4.17.0
returned 12,345; workspace SHA-256
0926a28f9a40c136dd63127d3548e16e38567955b5ac3916fe06e4083a8ad4c7
unchanged. All five volume mappings and all image selections preserved;
all three containers healthy, authenticated WebUI Execution, mounts,
model inventory, security/network passed, SELinux Enforcing. No actual
model generation or NVIDIA test in this CPU gate. Explicit startup after
reboot, not automatic boot service enablement. Strict cleanup behavior
on this rebooted host not yet rechecked. Scoped durable receipt recovery
passed; portable Python rollback and APT lifecycle remain pending.

### Portable Python rollback and strict cleanup preview — passed (2026-12-05)

Maintainer-provided native CPU VM output: ROLLBACK-IMAGE plan
9a0931ed32647a52955a2129f37d5a0975b69d910eb0b84258b6f58de4a02694
passed, backup portable-backup-ybdewmdh, refreshed standard Execution
2186ede82f705a7343100efaa95b78404adbb6d41d44176863b97c3903e73358
selected, previous Execution selection consumed (null). Configuration
7413cd994229728ca7e016a24e7eefe68de94988d5a33a6f8a2ca9e629b0e825
reflects consumed previous selection, not byte-identical to preactivation
configuration. Normal Python cannot find humanize; workspace proof hash
0926a28f9a40c136dd63127d3548e16e38567955b5ac3916fe06e4083a8ad4c7
unchanged. All five mappings unchanged; all three components healthy,
authenticated Execution, mounts, model inventory and security/network
passed; SELinux Enforcing. No actual model generation in this test.
Strict cache clean dry-run 94a6d5f1c74d0b482636de76124ff67756cf558b504803cc1661ce1794e273a0
reported no actions and three invalid historical resource observations
(8355a6415bc0fac6af58c120cc313ce1, b3e40c9f0fb3ae6ccacddeab68253a60,
ecd24fbf8c230ef637be27c232d23506); no archive, image or persistent-data
deletion authorized. Cleanup not complete, intentionally retained; no
cleanup applied. Durable receipt verification and operational recovery
are independent of historical transient device identity. Scoped portable
Python lifecycle and reboot correction passed; retain historical journals
and derivative, avoid automatic reconciliation. Further general journal
redesign not claimed complete. Next portable APT qualification; M3.6 open.

### Portable APT lifecycle — native scoped pass (2026-12-05)

At c4d20bec385565f784d64f7f3c3114598eba028a on portable CPU Fedora VM,
resolved signed Debian metadata (plan 810ec9aaab67c09fb16395baf3b6b05e72d64a9a9277f77c203c3500d82c8fa7),
tree 2.2.1-1 only, SHA-256 123f5e15790fee551c52f56bb930e3eadd77f74af0819c8bec243e26521e98f5,
59392-byte archive. Acquisition cfb9d72e3962e8760729a3ab8178fcc1c071929be0846f209859abce232e7646,
verified cache hit, offline build 33fe9ddd61cf877cc186db4869df7e26436e75e8a2751501d71ed6581b8b339b,
image dee7b5d5db74e421bcce64855e103d6fd32f770631078123964903a45bcdfa77.
Automatic build stage and archive disposal passed (operation
7ac1e3465e3a8af3622422a7148f7f1b); candidate review zero blockers.
Standalone and activation-time disposable qualification passed, both
containers removed. Activation 5039a585067ce96fd0380a6507ef50899eee123abb8839819ad60dd67e3070f4
passed, exact package version and tree directory listing verified.
After reboot status succeeded with configuration
ac12c5fe9746f82f5d255dab3b617fa2035cc604055cebe24a996df50d1a6217
unchanged, candidates zero blockers, explicit START passed without any
intervening code changes or rebuild. tree 2.2.1-1 and listing passed again.
ROLLBACK-IMAGE a147cca3c11dea1e830554f5311575ae1ccea3b4587422bd83a188f4e48940a8
passed with backup portable-backup-dw0mkaid. Refreshed base
2186ede82f705a7343100efaa95b78404adbb6d41d44176863b97c3903e73358
restored, tree absent, exact preactivation configuration
7413cd994229728ca7e016a24e7eefe68de94988d5a33a6f8a2ca9e629b0e825
restored. Both Python and APT candidates remain verified and retained;
zero candidate blockers. Workspace proof SHA-256
0926a28f9a40c136dd63127d3548e16e38567955b5ac3916fe06e4083a8ad4c7
unchanged throughout. All five volume mappings preserved, all three
healthy, authenticated WebUI Execution, mount, model inventory,
security/network checks passed, SELinux Enforcing. No actual model
generation or NVIDIA testing in this gate; explicit startup, not automatic
boot enablement. Portable Python/APT lifecycle native scoped qualification
complete. Historical cleanup uncertainty remains protected; no cleanup
applied. M3.6 remains open for remaining portable maintenance, distribution
and migrated-host gates.
