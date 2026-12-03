# M3.5 — Build cache and clean failure recovery (in development)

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
