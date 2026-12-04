# M3.6 prebuilt image distribution (development)

Status: release preparation only. No GHCR package, release tag,
registry write permission, signing key, image push or public release
has been created. Existing local builds and installations remain
supported. No host changes are required for this batch.

## Distribution decision

Use public GHCR images for ordinary installs, retain offline source
builds for development and local package derivatives. Separate jobs
per component reduce peak runner storage. A complete release selects
exactly three linux/amd64 component manifest digests, not latest or
mutable version tags. Do not distribute persistent volumes, model
stores, credentials, user data, or user package derivatives. Upstream
bundled content (including any pretrained assets) must be reviewed
separately; not starting an upstream service does not remove its layer
contents or redistribution obligations.

## Preliminary licensing and security gates

Reviewed public upstream guidance (2026-12-05):
- Open WebUI: https://docs.openwebui.com/license/ and
  https://github.com/open-webui/open-webui/blob/main/LICENSE
  allow redistribution subject to notices, branding and other terms.
  Keep the original Open WebUI branding visible, do not suggest
  endorsement or apply the project's GPL label to the entire image.
- Open Terminal: https://github.com/open-webui/open-terminal/blob/main/LICENSE
  currently MIT; preserve notices. Do not confuse it with the distinct
  Terminals enterprise product.
- Both inference and webui inherit Open WebUI images. Inference
  retains the bundled runtime even though it does not start WebUI.
- Before publication establish the exact pinned upstream source
  revisions and their license texts, complete third-party software
  and model/asset inventory, notices, corresponding-source obligations
  (including Debian packages and AI-contained GPL code), and any
  NVIDIA runtime redistribution terms. Current main-branch licenses
  do not conclusively identify a digest-pinned image's contents.
- Review the six upgradable packages reported on the pinned Execution
  base in the first native install, along with the other components'
  vulnerability inventories. No silent base upgrade or lock refresh.

The preliminary review is not a legal clearance or vulnerability scan.
Keep publication disabled until the actual release inputs are reviewed.

## Implemented: hosted build rehearsal and manifest contract

`.github/workflows/release-build-preview.yml` is workflow_dispatch
only with confirmation REHEARSE, on hosted ubuntu-24.04, one component
per job. It has contents: read, no packages: write or OIDC permission,
no registry login or push. Checkout is pinned, credentials not retained.
Runner package setup, if needed, is limited to the disposable CI runner.
The helper reuses the pinned acquisition, plan generation, recheck,
offline build and image label/ID verification functions. It is a
separate CI-only entry point, not an automatic approval flag for the
interactive local CLI. The environment checks prevent accidental local
execution; they are not a sandbox against arbitrary same-UID code.
Each job emits the local build receipt, output identity and measured
image size; no image is exported from the runner.

Manual dispatch requires the workflow to exist on the default branch
of the repository. Do not merge or modify the default branch solely
to enable this workflow without maintainer approval. Build rehearsal
on the development branch is therefore staged, not yet dispatched.
Hosted Podman/pasta compatibility and disk capacity are not assumed.
If a runner fails, inspect the exact job; do not weaken the normal
runtime or silently use a paid runner.

`lifecycle/release_manifest.py` validates a bounded JSON manifest:
repository, version (vX.Y.Z or vX.Y.Z-rc.N), exact 40-hex source commit,
linux/amd64, and exactly inference, webui, execution. Every component
binds its fixed registry namespace and immutable digest reference to
a complete local build record. Duplicate keys, duplicate images,
wrong components, mutable tags, changed plan digests and unsupported
platforms fail closed. The validator reuses build-receipt metadata
checks rather than manufacturing local build evidence.

Read-only review of a future manifest:
```sh
python3 -B -m lifecycle.release_manifest release.json --sha256 TRUSTED_SHA256
```
The expected SHA must come from a separate trusted source. A matching
checksum and structurally valid build receipt are not publisher
authentication, runtime validation, or proof that a registry digest
has the recorded config ID. No pull or import is authorized.

## Remaining narrow implementation

1. Rehearse hosted builds, then review exact source/license notices and
   security inventories; address runner limitations without paid resources.
2. After explicit publication approval add a release-only job with
   narrowly scoped package write and provenance permissions. Build once,
   publish per-component immutable manifests, verify platform and image
   config ID against build receipts, assemble a complete versioned release
   manifest only after all jobs succeed. Release manifest and image
   provenance must be verifiable against the expected repository,
   release workflow and source revision. GitHub's public repository
   attestations are available:
   https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations
   Choose and test anonymous public verification (bundled attestation
   or another reviewed trust path); do not require an end user to
   supply a long-lived GitHub token.
3. Add explicit release acquisition preview/apply, verifying authenticated
   manifest, pulled registry digest, local platform/ID/build labels,
   then recording a distinct release provenance receipt. Do not
   relabel remote artifacts as locally built or silently accept tags.
   Reuse existing install/update/rollback and removal protection,
   retain source-build support. No automatic pull/update.
4. Test complete release installation on a separate clean environment,
   native component updates/rollback/removal, and previously outstanding
   model generation, cold reboot and lifecycle transcript. Existing VM
   remains intact; no M3.6 acceptance yet.
