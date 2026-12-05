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

## Hosted build rehearsal: passed

Maintainer dispatched the no-publication workflow on main, commit
eb10776b05fc573da6ed3ee6a23b67ed7d47baa3, run 47446271014.
All three hosted jobs completed successfully on 2026-12-04 UTC
(2026-12-05 local time). Each ran all 524 regression tests and
verified its actual offline image build record.

| Component | Local image bytes | Free disk before / after (df -h) | Job |
| --- | ---: | --- | --- |
| Inference | 7328900002 | 85G / 78G | 145436419817 |
| WebUI | 4653085574 | 88G / 84G | 145436419748 |
| Execution | 1837567805 | 88G / 87G | 145436419350 |

Output image IDs:
- inference: 587343f9f8c294da83229ca8fa42894c1e96cea98e6edbfe17c224d972fd1f03
- webui: e045987e8674c6b5be44361aafcc7996254f2e641208061f8d30384f91acba47
- execution: 68b0d2ce0008afbc59cf76892b690c622a0d598e37f536f85c8c39a313539759

Build plan digests:
- inference: 20242554e02562cf3239cdb87106bbc741a4ce4b1ef6db8c7bd6540cbd0b0cc0
- webui: 1b947305909f3dbe738b590396f8e4587a5985949518ec838afbd07b180c1497
- execution: e5b91dcff20790473e30a036636a5211d71d17cae1aae1e672e9d14c9b753ead

Execution acquired 330 exact Debian packages and 12 locked Python
wheels, 380177575 archive bytes. Its plan digest matches the clean
Fedora VM's original Execution build, but its output image ID differs:
the plan is a record of reviewed inputs, not a bit-reproducibility
guarantee. Core plans differ from earlier VM build plans because
source implementation hashes have changed. Combined local image size
is 13819553381 bytes, not compressed registry download size or unique
layer storage. Actual hosted disk headroom was sufficient in this run;
no paid runners or host installation were needed. No image exported or
published; these ephemeral output IDs are not available for installation.
No runtime generation or redistribution/vulnerability clearance
established. Next gate: exact image inventory, license/source obligations
and vulnerability review, then authorized authenticated publication.

## Same-job software and vulnerability assessment

The existing manual REHEARSE workflow now includes an audit on each
successful build. It saves the verified build record, exports only the
selected immutable local image to an ephemeral OCI archive, checks its
manifest/config metadata digests and linux/amd64 identity, and scans
that archive without running the image. The archive and scanner working
directory stay on the ephemeral runner and are not uploaded.

Syft 1.57.2 and Grype 0.122.0 are version-pinned from upstream GitHub
release assets. The runner checks each binary archive against the exact
filename's upstream checksum, extracts only the scanner executable,
and records archive/binary SHA-256. The checksum is obtained over HTTPS
from the same publisher, not an independent signature verification or
a repository-pinned binary hash. This is a review-only scanner bootstrap,
not a new trusted release signing dependency. Grype explicitly obtains
its vulnerability database, records database status and retains age
validation. Failed download, scan, empty inventory or changed image
identity fails the job; findings themselves are not suppressed or
mistaken for a clean bill of health.

Both squashed (effective runtime contents) and all-layers (including
otherwise hidden inherited packages) scopes produce native Syft and
Grype JSON. The summary distinguishes package counts, packages without
detected licenses, severity-match counts, matches with known fixes and
most frequent high/critical package matches. Counts are matches, not
unique exploitable CVEs; the two scope counts must not be added.
Selected OCI source/revision/license/version labels and build receipt
are retained. Findings may include false positives and backported fixes.
Absence of a match does not establish security.

The only uploaded artifacts are JSON evidence from the dedicated audit
directory, retained for seven days, no container archive or user data.
Artifacts and log summaries in this public repository are reviewable
metadata, not release assets. The workflow still has contents: read
and no registry-write or signing permissions. No new dependency on the
user's Fedora host or deployment.

Next: manually dispatch REHEARSE on main again. Inspect actual reports
for each component, prioritize fixable relevant high/critical findings,
confirm the outstanding Execution base upgrades and identify exact
upstream revision/source obligations. SBOM license metadata is not a
complete legal inventory; separately check bundled models/assets,
notices, corresponding source and NVIDIA terms before publication.
The scanner workflow is implemented, not yet exercised on actual hosted
images. No license or security clearance and no image publication.

## First hosted image audit: completed, release clearance pending

Run 47500742379 on main at a96dd86add86ef8e9908094c743a2bed3ebbc312
completed all three jobs successfully on 2026-12-05. Each passed 528
regression tests. Downloaded all three audit ZIPs and verified their
SHA-256 against the GitHub artifact metadata and every file checksum
recorded inside the bundles. Reports use Syft 1.57.2 and Grype 0.122.0
with valid database schema v6.1.10, built 2026-12-05T06:20:24Z.

| Squashed runtime scope | Inference | WebUI | Execution |
| --- | ---: | ---: | ---: |
| Packages | 791 | 733 | 525 |
| Critical matches | 66 | 66 | 58 |
| High matches | 1045 | 1044 | 844 |
| Medium matches | 1769 | 1767 | 1463 |
| Low matches | 153 | 154 | 139 |
| Negligible matches | 809 | 809 | 327 |
| Unknown matches | 45 | 44 | 43 |
| Distinct high/critical advisory IDs | 227 | 226 | 170 |
| Fixable critical matches | 11 | 11 | 0 |
| Fixable high matches | 133 | 132 | 27 |
| Distinct fixable high/critical advisory IDs | 89 | 88 | 9 |
| Fixable high/critical package-version pairs | 21 | 20 | 3 |
| Packages without detected licenses | 88 | 32 | 7 |
| Scanner-default ignored matches | 1323 | 1323 | 0 |

Distinct advisory IDs are not alias-normalized unique CVEs or proven
exploitable vulnerabilities. FFmpeg source advisories repeat across
binary packages; both Core images also have FFmpeg 7.1 and 8.0.1
binary detections. The report records Grype's built-in indirect
kernel-header ignore rules: all 1323 ignored matches in each Core
image relate to linux-libc-dev. No project suppression was added.
All-layers inventory counts 792, 733, 526 respectively; severity
counts are unchanged. Do not sum scopes or treat ignored findings
as project-approved exceptions.

| Component | Audit image ID | OCI archive bytes | Artifact ID |
| --- | --- | ---: | ---: |
| inference | e659f537b3385d2afba8830fb77dc58baae95d9172e70edc3bb0e63784fa02cb | 3750857216 | 15925085568 |
| webui | 56126d1d0bb4a4aa4b2a46823ad086dd18cd8a59196b1764e3c58df8921f5696 | 1721876992 | 15924058876 |
| execution | 52a8b5ff62fb6376cafe79851b35313157912e762d1f6345513bde68f1c9d80a | 644926464 | 15924428548 |

Archive total 6117660672 bytes (rough compressed-size proxy, not
measured GHCR download or unique-layer total). ZIP artifacts expire
2026-12-12; run URL:
https://github.com/bugrakoc/AI-contained/actions/runs/47500742379

## Findings and proposed bounded remediation

- Execution's 27 fixable high matches are nine advisory IDs repeated
  across openssl, libssl3t64, openssl-provider-legacy. The scanner
  reports 3.5.10-1~deb13u1 as the fix for installed 3.5.9-1~deb13u1.
  This corroborates the previously observed base security upgrades.
  Review signed Debian metadata for those and the other three base
  upgrades (libzstd1, login.defs, passwd). Preserve existing package
  and offline-build policy; prefer a reviewed updated upstream base,
  otherwise an explicit exact security update layer. No blanket upgrade.
- Both Core images inherit Open WebUI 0.13.5 (inference variant
  0.13.5-ollama). Fixable findings include extra FFmpeg binaries,
  Node 24.15.0, OpenSSL, PyJWT, Authlib, sentence-transformers,
  unstructured, pypdf, cryptography and other dependencies.
  Review newer upstream stable images and their exact digests before
  custom patching dependencies. Test API/IPC compatibility.
- Consider a dedicated minimal Ollama + existing Python supervisor
  base for inference instead of carrying an entire unused WebUI stack.
  This is a proposal, not an approved architecture change.
  Preserve GPU and CPU support, model store, API filter and isolation.
  Evaluate WebUI slim only if required offline features remain intact.
  Do not remove Execution's intended document/media capabilities
  merely to improve a scanner count.
- High/critical findings without a known fix need evidence-based
  triage by upstream/distro advisory, actual code reachability,
  accepted residual risk and confinement; not arbitrary suppression
  or a requirement to reach zero raw matches. Particularly review
  files handled by Execution and exposed WebUI authentication.
- OpenSSL fixes should be re-scanned in the final runtime scope;
  old layers may still carry original vulnerable files.

## Exact upstream licensing evidence

OCI source labels identify Open WebUI 0.13.5 at
926f826eaef6179c092a936eede6c7363e425975 and Open Terminal 0.18.8
(SBOM) at 4f4733762706e94232e9cb8124f48e01cee83d16. Retrieved
LICENSE at both exact revisions. Open WebUI permits redistribution
with copyright/license/disclaimer reproduction and branding
restrictions; retain original branding and historic license notices.
Open Terminal MIT requires its notice. These findings do not clear
all image contents.

Both Core SBOMs identify two unlicensed-by-scanner safetensors
artifacts in /app/backend/data/cache/embedding/models/blobs,
with path hashes beginning 789fdf16 and 8f7f133a. The pinned Open
WebUI Dockerfile defaults to sentence-transformers/all-MiniLM-L6-v2
and TaylorAI/bge-micro-v2 and also downloads Whisper base for the
non-slim CPU build. The two files' exact upstream revisions and
terms remain to be established; absence of Whisper in the model
catalog does not prove it is absent from the image. Review asset
licenses, bundled notices and corresponding source obligations.
Exact CUDA/NVIDIA file inventory remains open; the package catalog
alone is insufficient. No publication authorization or clearance.

Next: a bounded security/base refresh and re-audit, then release
provenance and installer integration. No changes to image pins,
runtime code, host configuration or active deployments were made
in this audit-review batch.

## Bounded remediation batch (maintainer approved)

Execution keeps its existing Open Terminal 0.18.8 pinned base and
all 330 previous APT additions, plus six explicitly reviewed upgrades:
openssl, libssl3t64, openssl-provider-legacy to 3.5.10-1~deb13u1;
libzstd1 to 1.5.7+dfsg-1+deb13u1; login.defs and passwd to
1:4.17.4-2+deb13u1. The exact six old versions are required in the
offline inventory difference; no other installed package may be
removed or replaced. The acquisition and offline APT simulations
understand Inst rows with an existing version. Total archive lock
336 Debian packages and 12 Python wheels. Signed APT metadata and
exact acquisition/offline installation are retained. Repository drift
still stops the build rather than silently changing the lock.
Re-audit the new runtime and inherited layers before release; the
fixes have not yet been installed or scanned on a hosted runner.

Upstream review on 2026-12-05:
- https://github.com/open-webui/open-webui/releases/latest identifies
  v0.13.5 as the latest stable release. 0.13.6 CI builds exist but
  are not a qualified stable release. Keep the reviewed WebUI pin.
  Do not silently switch to a slim or dev build; offline document,
  embedding and authenticated Execution compatibility are relevant.
- https://github.com/open-webui/open-terminal/releases/latest identifies
  v0.18.9 (2026-11-29), including agent and command cleanup changes.
  Its compatibility and updated pinned standard image have not
  been qualified. Use the narrowly scoped known Debian security
  fixes first, without changing the reviewed Open Terminal API.
- Official Ollama 0.40.18 (same version expected by GPU discovery)
  https://hub.docker.com/layers/ollama/ollama/0.40.18/images/sha256-84d68bb7ca1328fdd8b60f03504bd0d87b31e230f9bd248dd520100e385429ed
  identifies index 1cabd20e1762a7a8444bf4a7110b346d923cd77ab6c97c984434140638c913ec,
  with /usr/bin/ollama and /usr/lib/ollama in the upstream layer.
  Python 3.12.16 slim-trixie index
  5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
  from https://hub.docker.com/layers/library/python/3.12-slim .
  Both are selected as linux/amd64 and checked by immutable ID.
  These are experiment inputs, not promoted installer pins.

The manual REHEARSE workflow offers lean_inference (default true).
When selected, the Inference job instead builds an experimental
candidate from pinned official Python and the Ollama binary/library
tree copied from its separately pinned upstream image. The existing
supervisor, API allowlist, health script, CUDA policy and environment
remain unchanged; no APT or pip installation or network access during
the build. Both upstream image identities and source hashes are in
the experimental plan. No WebUI dependencies or model weights are
intentionally copied. This does not prove that the copied runtime
has all system libraries it needs or that NVIDIA licensing is cleared.
The hosted loopback-only CPU smoke verifies startup, exact Ollama
version, empty model inventory and blocked mutation requests in a
disposable read-only container; no host mounts, model pulls or GPU.
The same audit helper then scans the candidate and retains its
metadata. A release manifest explicitly rejects experimental plans;
normal source-build pins and existing deployments are unchanged.
Uncheck lean_inference to rebuild the original Inference baseline.

This is an evaluation, not a production Inference switch. Compare
actual compressed size, packages, advisories and model asset inventory
with the first hosted audit. If viable, integrate it into the normal
builder with both digest-pinned inputs, then native CPU and NVIDIA
generation, GPU discovery, model volume and rollback tests before
promotion. No GPU or model-generation test has occurred in this batch.
The WebUI high/critical findings and exact distribution obligations
remain open; no general CVE suppression, broad upgrade, paid runner,
registry publication or host changes. Dispatch another REHEARSE run
on main with lean_inference selected to test the remediation batch.

## Remediation rehearsal: partial success, scanner transport retry

Run 47516225859 at ea16399b5ae04bffe2f9e788dbe8976f92c12442
passed 532 regression tests on each runner. Execution and WebUI
build and audit jobs succeeded; Inference built and passed its
isolated CPU startup, exact Ollama 0.40.18, empty inventory and
proxy mutation-rejection smoke, but failed during Syft cataloging.

Lean Inference output a15334c2257f23852d27c5e43d38f6ebca47155c474f4ce0093528dd14100519,
4803492873 local bytes versus 7328900002 in the original hosted
build (34.46% smaller). No generation or NVIDIA validation.
Syft failed visiting an outer OCI archive blob with its 2 GiB
decompression-bomb read limit; this does not establish malicious
content or successful inventory. The retry uses Podman's compressed
oci-dir format and Syft's supported oci-dir source for experimental
images only. No scanner protection is disabled. The helper verifies
manifest, config and every referenced layer size and SHA-256 using
streaming reads, with bounded per-blob (8 GiB), aggregate layer
(16 GiB), and metadata sizes. The OCI directory is ephemeral.
This change is regression-tested, not yet exercised on a hosted
lean image. If the scanner still fails, inspect rather than bypass
its protections or claim a complete audit.

Execution audited output e65ed69d9e1410a2d768169ea7f4ee7925c71e8547da78ad1eb7d7c822e6a800.
All six planned exact security replacements built successfully.
Squashed scope: 525 packages, 58 critical, 817 high (previously 844),
1452 medium (previously 1463), 138 low, 327 negligible, 40 unknown.
Zero critical or high matches have known fixes in this scan
(previously 27 fixable high). All-layers scope also has 58 critical,
817 high; 532 packages. No claim of complete vulnerability clearance.
WebUI findings unchanged from previous audit (733 packages,
66 critical, 1044 high, 11 fixable critical, 132 fixable high).

The deprecation warning was specifically actions/upload-artifact
v4.6.2, forced from Node 20 to Node 24 by hosted runners. Updated
to v7.0.2 commit cf430e030ddbb5b0abf93d22962f4752f3646cd9 after
checking its upstream action.yml declares node24. Also updated the
regression workflow checkout to the already exercised v6.0.2
commit de0fac2e4500dabe0009e67214ff5f5447ce83dd, declaring node24.
Keep immutable pins, no warning suppression. No effect on runtime
container Node dependencies.

The dispatch now accepts component=all/inference/webui/execution.
Retry only inference on main with REHEARSE and lean_inference=true;
re-running a failed job on the original run would use the old
workflow and scanner path. Existing successful evidence remains
valid for its original inputs. No publication or host changes.

## Scoped lean audit retry: export-option correction

Run 47517112290 on 68f2a336ea3f3d70c16f82414828e4608b0d8200
passed all 534 regressions and repeated the lean CPU startup,
exact Ollama version, empty inventory and proxy mutation checks.
Output image 58834b6c77b5a711617f4ca3753a13ccc16343398ea566895b2b582de6f19c0b,
4803492868 local bytes. The audit stopped before scanner execution:
Podman rejects --compress with --format oci-dir. Its current save
documentation limits that option to docker-dir:
https://docs.podman.io/en/stable/markdown/podman-save.1.html
Removed only the incompatible flag; retain the verified OCI directory,
both scan scopes and existing scanner/budget protections. The
directory export and scanner have not yet passed together on a real
lean image. Retry the single Inference component on the new main
revision, not the old run. The updated Node 24 checkout and
upload-artifact actions completed successfully without the previous
Node 20 deprecation warning. No runtime, GPU, model generation,
publication or host configuration change.

## Lean Inference hosted evaluation: passed

Run 47517678790 at 29eba848fe822ba299842d84f4199e0befe5b844
completed the scoped Inference job on 2026-12-05. 535 regression
tests passed; exact Ollama 0.40.18, CPU startup, empty model inventory
and mutation filter smoke passed. Both Syft/Grype scopes succeeded
using verified OCI directory export without overriding scanner
protections. No Node 20 warning. Output:
97f44a9608f4a6129b6438a2fbaf3197469ef76ab912d8739bb6ff7b95947c23.
OCI manifest sha256:27290c8ff79fbbcfa79d6286098b92c8b402260bf470e7ee48a9fcafbce5dd05.
Local image bytes 4803492873; compressed layer bytes 3420520982.
Six layers. The latter byte count excludes archive overhead and is
not a measured GHCR transfer.

| Squashed scope | Original | Lean |
| --- | ---: | ---: |
| Packages | 791 | 152 |
| Critical matches | 66 | 0 |
| High matches | 1045 | 83 |
| Medium matches | 1769 | 88 |
| Fixable critical matches | 11 | 0 |
| Fixable high matches | 133 | 28 |
| Packages without detected licenses | 88 | 63 |
| Detected Python packages | 329 | 1 |
| Detected model artifacts | 2 | 0 |

All-layers counts equal squashed counts for the lean image; no
ignored matches. Downloaded artifact 15931434875; ZIP digest
fbc8d39dcd43fb76b01c1bd758a9a266fbd353d90631061f6dd53cf01337a71f
matches GitHub metadata and every internal report checksum passes.
Grype DB built 2026-12-05T06:20:24Z, schema v6.1.10, valid.
The 28 fixable high matches are nine OpenSSL advisory IDs repeated
over three Debian packages (3.5.9-1~deb13u1 to 3.5.10-1~deb13u1)
and GO-2026-6860 in golang.org/x/net v0.61.0 (fix 0.62.0).
Do not assume Go dependency reachability; review upstream Ollama
fixes instead of modifying a compiled dependency independently.

Recommended next step: integrate the lean two-pin build into the
normal approval-bound builder, with exact reviewed base security
updates, compatible receipt handling and existing runtime policy.
Validate CPU and NVIDIA actual generation, persistence and rollback
natively before replacing the production candidate. Current image
is experimental, not installable by the normal release flow.
No scanner or license clearance, no proof of GPU functionality,
no registry publication, no host change. Remaining WebUI security
and redistribution reviews continue to block release.

## Standard lean builder integration — implementation checkpoint

The normal local build-core and hosted rehearsal now select the lean
Python/Ollama pair for new Inference candidates. Both immutable source
references and local IDs enter the approval-bound plan, are rechecked
before and after offline build, and appear in the verified receipt.
pull-bases reviews both references separately; audit records both
upstream sources and uses the verified OCI-directory scanner path.
The normal hosted Inference job also performs the same isolated CPU
startup smoke. Historical core_build.py, upstream.lock, original
recipes and migration evidence remain unchanged. Existing images are
not replaced, and historical receipts remain readable. The experimental
rehearsal remains opt-in, with no local receipt publication authority.

This is a source implementation checkpoint, not a security clearance
or promotion of a tested native runtime. The Python base OpenSSL
updates and upstream Ollama Go finding remain open. Run regression CI,
then the normal Inference-only rehearsal (REHEARSE, component=inference,
lean_inference=false) before native CPU/NVIDIA model generation and
rollback. No publication or host changes.

## Standard lean Inference hosted gate — passed (2026-12-05)

Run 47519649554 at 254c8073bfd9807f72cb91bd29333c244eb7936a
completed all steps successfully on the normal (non-experimental)
builder path. 539/539 regressions in 16.804 seconds; exact Ollama
0.40.18, CPU startup, empty inventory and mutation filter passed.
Both Syft/Grype scopes completed, OCI directory with six layers,
no Node 20 deprecation warning observed in job log. Build plan
73823a60461bd86d8cb200b5e6fe14dc184a0263b40fc85e20d07dd5462e3c96;
output 391db0465b57ee21a4f79a6a519ac2a132e9e0fb7b550de62277be10af788668;
manifest sha256:33b32103f61a7298960d774bd5fad854136c8a6ec7845acfdcf113abc40feaf5.
Local size 4803492772 bytes, compressed layer bytes 3420520969.
Both scopes: 152 packages, zero critical, 83 high, 88 medium,
28 fixable high, 63 packages without detected licenses, no ignored
matches. Same profile as the experimental candidate. Audit ZIP
15932880729 (1187461 bytes, GitHub-reported sha256
10565ffc3c865fc0c71b23f2d76a380e34ffb8da62e24f3eca64a11f5a90c931);
retained until 2026-12-12. Evidence from exact job log and artifact
metadata; ZIP contents were not independently downloaded/rehashed in
this checkpoint.
https://github.com/bugrakoc/AI-contained/actions/runs/47519649554

Upstream follow-up, checked 2026-12-05:
- Ollama stable v0.40.21 released Dec 4; its exact-tag go.mod
  declares golang.org/x/net v0.63.0, above the v0.62.0 fix threshold
  for GO-2026-6860 (CVE-2026-78661, html parser). Official Docker Hub
  index sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd,
  linux/amd64 manifest sha256:0d86bde2e2f8bb0fd4798d233811601dead1f662d72164283f77e73ba1530fae.
  https://github.com/ollama/ollama/releases/tag/v0.40.21
  https://github.com/ollama/ollama/blob/v0.40.21/go.mod
  https://pkg.go.dev/vuln/GO-2026-6860
  https://hub.docker.com/layers/ollama/ollama/0.40.21/images/sha256-0d86bde2e2f8bb0fd4798d233811601dead1f662d72164283f77e73ba1530fae
  Candidate pin only; verify compiled dependency, GPU log discovery
  contract and actual native generation before adopting.
- Official Python 3.12.16 slim-trixie linux/amd64 detail still shows
  the currently reviewed index 5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016;
  no verified replacement fixed Python base identified. Debian
  security tracker confirms OpenSSL 3.5.10-1~deb13u1 is available
  as the fixed security version. Prefer reviewed upstream refresh;
  otherwise narrowly acquire the three exact signed Debian package
  updates and apply offline, with exact inventory differences and
  no blanket upgrades.
  https://security-tracker.debian.org/tracker/DSA-6531-1

Recommend combining the two security remediations in the next
rehearsal rather than repeating the unchanged build. No pins or host
configuration changed in this evidence-only checkpoint; no image
published, no native GPU/model generation validation or full release
clearance. M3.6 remains open.

## Bounded Inference security refresh — implementation

The standard lean builder now selects Ollama 0.40.21 by the reviewed
index digest. The historical experimental 0.40.18 recipe and migration
evidence remain unchanged. The three Debian OpenSSL archives are
version- and SHA-256-locked to the amd64 security packages listed at
https://packages.debian.org/trixie/amd64/libssl3t64/download ,
https://packages.debian.org/trixie/amd64/openssl/download and
https://packages.debian.org/trixie/amd64/openssl-provider-legacy/download
(reviewed 2026-12-05). The new Core plan binds these hashes, exact
package versions, acquisition and install scripts, and both base IDs.
The first displayed ACQUIRE confirmation authorizes only the
disposable network-enabled download container with a private bundle;
APT uses signed metadata and the archives must match the reviewed
checksums. A separate BUILD confirmation authorizes only the offline
build. The bundle is read-only in the build and discarded on normal
or handled exit; no shared cache or production data is mounted.
Offline APT must propose exactly the three replacements, and the
installed inventory must differ only by those exact old/new versions.
The hosted CPU smoke checks both Ollama and all three installed
OpenSSL package versions. No runtime policy, GPU discovery acceptance
criteria or existing image selection changed. This is not a native
GPU or model generation test, compiled Go dependency verification,
security clearance or publication. Regression CI and normal
Inference-only REHEARSE remain required.

## Bounded Inference security refresh — hosted gate passed (2026-12-05)

Exact corrected revision cbdcc0ca150aa1ba177d64ddce3fad46b3fb9e15:
regression run 47521435018 passed; normal Inference-only rehearsal
47521607488 passed all 542 tests (17.257s). Job log explicitly confirms
signed-metadata acquisition and archive hashes, exact three-package
offline replacement, installed OpenSSL versions, Ollama 0.40.21 CPU
startup, empty model inventory and mutation filter.
Build plan caf1125551975afbc79b40b79db0ce8626e78a8c020dda6802172d1bb8f40ce4;
output 3c7179a397d1d5654c8fdc7fdc19811f21422f89ca684a8fbe10c1bc7f89a644;
manifest sha256:860d29040c7ba235a948cee147223d6b8d2e622c027210b213f7b1e185e50f76.
Local image 4854479899 bytes, compressed layers 3461601684 bytes, six
layers. Both scanner scopes completed without ignored matches.

| Squashed scope | Original | Lean before refresh | Lean after refresh |
| --- | ---: | ---: | ---: |
| Packages | 791 | 152 | 152 |
| Critical matches | 66 | 0 | 0 |
| High matches | 1045 | 83 | 55 |
| Medium matches | 1769 | 88 | 77 |
| Fixable high matches | 133 | 28 | 0 |
| Fixable critical matches | 11 | 0 | 0 |

All-layers scope: 155 packages, 55 high, 83 medium, no fixable
critical/high; squashed scope still has 17 fixable medium, 4 low
and 2 negligible matches. Raw matches are not proven exploitable
vulnerabilities. No scanner or licensing clearance. Audit ZIP
15933371950, 1154585 bytes, GitHub-reported SHA-256
ef12ae126dcffc187e4dfa6ed9fc5ae0c793f2419404b5b53ad7381f2eae5bcb,
expires 2026-12-12. Evidence is exact job log and artifact metadata,
not independently rehashed ZIP contents.
https://github.com/bugrakoc/AI-contained/actions/runs/47521607488

Stop iterative high/critical-fixable Inference pin chasing at this
tested checkpoint; remaining findings still need release risk review.
Next native gate: on the existing disposable portable CPU Fedora VM,
review and acquire current base images, build only Inference with
separate ACQUIRE and BUILD approvals, review the exact local artifact,
then exercise portable Inference update/rollback and actual inference
with an independently provisioned model. Verify persistent workspace,
conversation and model data. Do not use portable update on the
historically migrated NVIDIA host; qualify the new image separately
before changing its deployment. GPU discovery and generation are not
proved by the hosted smoke. WebUI remediation, licensing, trusted
GHCR acquisition and M3.6 acceptance remain open. No publication or
host configuration changes in this evidence-only checkpoint.

## Native portable CPU Inference qualification — passed (2026-12-05)

Operator transcript from Fedora VM at 1fa69088a6f64489307117d9fee4e22e720929cb:
542 tests, 2 skipped, zero failures. Single-branch clone was still on
m3-lifecycle; explicitly adding main to the remote refspec and switching
resolved the stale builder collision without removing any image.
Both base pulls and separate ACQUIRE/BUILD confirmations passed.
Native build plan caf1125551975afbc79b40b79db0ce8626e78a8c020dda6802172d1bb8f40ce4
matches the hosted plan; native image ID
3db2f8e6fed1cd8ba901e11c3097cd881d55f3db8d050d6502945ac93ba6f1ad
differs from hosted image. Existing image
c75e56949e9bf0e8ec7ddee7b63c147f69dbc0eeb23636c64485565a9fb4f902
retained. Native update passed with backup portable-backup-x0uu3tfr;
all three services healthy, authenticated WebUI Execution, mount and
security/network checks passed, exact OpenSSL versions and Ollama
0.40.21 confirmed. All five volume mappings unchanged.

Separately approved disposable model acquisition downloaded
qwen2.5:0.5b-instruct-q4_K_M (397 MB, displayed ID a8b0c5157701)
into ai-contained-m36-test-models. Two temporary importer attempts
failed before writes: v2 manifest symlink and optional metadata directory.
Corrected offline import stopped the deployment, selected only blobs,
manifests and manifests-v2, verified six content-addressed blobs, copied
and rehashed seven regular files, preserved one validated canonical
relative manifest symlink to a verified blob. Metadata cache excluded;
upstream extracts GGUF metadata on demand, failed cache writes are
best effort. See Ollama v0.40.21 manifest/manifest.go and
server/gguf_metadata.go. Retain staging and legacy manifests; future
supported provisioning must explicitly handle these layouts, validate
manifest references and account for interrupted import. This manual
test procedure is not production model provisioning.

Native CLI generation answered 2+2 correctly, ollama ps reported
100% CPU, 611 MB loaded model, 16384 context, llamacpp runner.
Rollback passed with backup portable-backup-8w9n3m1f, original config
digest restored exactly, Ollama 0.40.18 recognized the same model ID
and answered 3+3 correctly. Operator confirmed WebUI conversation
persistence. Reactivation evidenced by post-reboot status selecting
new image and retaining previous original image. After reboot SELinux
Enforcing, deployment stopped as intended (no automatic startup);
explicit START passed with all three services healthy, unchanged
volumes, authenticated execution and security/network checks.
Ollama 0.40.21 retained model ID and answered 4+4 correctly; operator
reported WebUI working perfectly. Exact post-reboot saved-conversation
content and continuation not separately stated; do not overclaim.
Generation evidence is separate from lifecycle report's
model_generation_tested=false. No NVIDIA, sustained load, production
model provisioning, full license/security clearance or publication
claim. Workspace content, remaining portable lifecycle gates and
release qualification remain separate. Next NVIDIA qualification
must not change migrated deployment or grant additional privileges
without operator review.

## Native NVIDIA Inference qualification — passed (2026-12-05)

Operator-tested on the migrated Fedora host at revision
eb0a1baaab585b8f3d899ca26f5acaa3e3bf1d2d. All 542 regression tests
passed, no skips. Reviewed base acquisition, separate ACQUIRE and
BUILD approvals and exact security bundle verification passed.
Native build plan caf1125551975afbc79b40b79db0ce8626e78a8c020dda6802172d1bb8f40ce4
matches both hosted and portable CPU plans, with distinct native image
3550f84f2bb408ca3146ba31b202d4e891d8aff9c4108b280c7a5ee16af01ee6.
No migrated image selection or source configuration changes.

Disposable ai-contained-m36-nvidia-test used that immutable image,
network none, read-only root and existing ai-contained-m1-models
volume read-only, temporary writable Ollama state, capabilities dropped,
no-new-privileges, NVIDIA CDI, 24 GiB memory / 28 GiB total memory+swap
limits, 384 PIDs, actual supervisor with NVIDIA mode and loopback
proxy binding. Host RTX 4070 Ti, driver 620.73.04, CUDA UMD 13.5;
SELinux Enforcing with container_use_devices off and
container_use_xserver_devices on (pre-existing operator setting).
CUDA discovery identified cuda_v13, compute 8.9, 11.6 GiB total
and 10.6 GiB available VRAM. NVIDIA startup gate and readiness passed,
Ollama 0.40.21 listed four existing Ornith entries. No model was loaded
in original deployment before test. Host available RAM 23 GiB.

Actual /api/generate request against the disposable loopback Ollama
for hf.co/ornith-ai/Ornith-1.5-35B-A3B-GGUF:Q6_K (displayed ID
a375c6970468, 30 GB), 4096 context, 128 maximum output tokens,
temperature 0, returned HTTP 200, done=true, done_reason=stop and
correct answer 96 to 12*8. CUDA model buffer 8510.41 MiB; CUDA KV,
recurrent and compute allocations and CUDA vision encoder initialization
observed. Flash attention and q8_0 KV confirmed. This is actual
GPU-assisted text inference, not proof of full GPU offload, vision
inference or long-context performance. Runner startup 44.83 s,
prompt evaluation 23 tokens at 0.71 tokens/s, generation 15 tokens
at 8.75 tokens/s (runner logs). Request approximately 70 s overall.
Response included stray closing thinking tag; unusually slow cold
prompt processing requires later controlled comparison with original
image. Neither is attributed to the lean build without comparison.
Podman reported 5.04 GB memory / 25.77 GB limit and zero network I/O;
memory-mapped pages/cache mean this is not total host memory cost.

Explicit model unload succeeded, ollama ps empty, graceful container
stop exit 0, only disposable container removed. Original three container
IDs unchanged and all healthy; single healthy deployment, migration
guard and transaction integrity verified, no observation errors,
same five selected volume mappings, original execution selection
retained. SELinux and both booleans unchanged. GPU returned to desktop
baseline (879 MiB used), host available RAM 24 GiB, swap used 3.4 GiB.
No host-wide cleanup or image/volume deletion performed; new local
artifact retained.

Scoped lean Inference qualification complete: hosted security refresh,
native CPU update/rollback/generation/reboot and native disposable
NVIDIA startup/generation/cleanup passed. Not M3.6 acceptance or
distribution authorization. Residual scanner findings, licensing and
provenance, WebUI dependency remediation, other portable lifecycle
gates and supported migrated Core update path remain separate.
Sustained workloads, performance parity, maximum context, vision
and tool-call behavior not established by this test. No GHCR publish.

## WebUI dependency remediation — bounded experimental gate (2026-12-05)

Re-downloaded audit artifact 15924058876 from run 47500742379.
ZIP SHA-256 2be4d26004c6f505c2150faa2edb107befc6879114da12eb7c1969458d1aded1
matches GitHub metadata; all listed internal report checksums passed.
Squashed report has 143 fixable high/critical matches (132 high, 11
critical), allocated as follows:

| Group | Fixable critical | Fixable high |
| --- | ---: | ---: |
| FFmpeg 7.1 in PyAV wheel and 8.0.1 in OpenCV wheel | 6 | 54 |
| Playwright embedded Node 24.15.0 | 1 | 15 |
| Four Debian OpenSSL packages | 0 | 36 |
| Python dependencies | 4 | 27 |

FFmpeg fixes need compatible upstream wheels, not replacing arbitrary
shared libraries or system FFmpeg. Playwright embedded Node needs a
compatible upstream Playwright release; the GitHub Actions Node runtime
is unrelated. Python findings include PyJWT 2.13.0 (7 matches),
pypdf 6.21.2 (7), Authlib 1.7.2 (4), cryptography 48.0.1 (4),
sentence-transformers and unstructured (one critical each), and other
single high matches. Review wheel availability, transitive dependency
constraints and upstream hash locks before changes; no blanket pip
upgrade. Grype's 1323 ignored matches were existing built-in indirect
kernel-header rules, not a project exception.

Latest stable remains v0.13.5; GHSA-vmv4-587g-282m published Dec 1
affects older releases and was fixed in 0.12.0. No dev switch.
https://github.com/open-webui/open-webui/security/advisories/GHSA-vmv4-587g-282m
Upstream slim docs describe the significant size reduction but require
external embeddings, pgvector, document extraction and speech services
for corresponding functionality. Preserve standard offline capabilities
for M3.6; slim is a separate architecture evaluation, not an assumed
drop-in replacement.
https://docs.openwebui.com/getting-started/quick-start/
https://github.com/open-webui/docs/blob/main/docs/getting-started/quick-start/tab-docker/ManualDocker.md

First bounded experiment: same exact Open WebUI base, upgrade only
libssl-dev, libssl3t64, openssl and openssl-provider-legacy from
3.5.9-1~deb13u1 to 3.5.10-1~deb13u1. libssl-dev depends on the exact
libssl3t64 version and must be updated together.
https://packages.debian.org/trixie/amd64/libssl-dev/download
New four-archive lock retains the three previous reviewed hashes and
adds Debian's exact libssl-dev amd64 archive hash. Signed APT metadata
and SHA-256 verification, separate disposable acquisition, no network
during image build, exact four-version inventory delta, no removals
or substitutions. Existing Core entrypoint and relay unchanged.

Hosted-only opt-in REHEARSE: component=webui, webui_security=true.
Experimental receipt is not publishable through normal artifact
registration; normal installer and qualified Inference inputs are
unchanged. Hosted build checks exact Debian packages and relay imports
then runs the existing two-scope audit. It does not establish actual
WebUI startup, login, offline document handling, execution integration,
conversation preservation or rollback. Before promotion qualify those
on the disposable portable Fedora VM. Expected reduction of 36
fixable high matches is a hypothesis, not measured until rescanned.
No image publication, host changes or M3.6 acceptance.

## WebUI OpenSSL experimental hosted gate — passed (2026-12-05)

Revision dad4d517064c4943290aeb8ca51a340fd7780454; lifecycle regression
47532361800 passed; WebUI-only experimental rehearsal 47533371684
(job 145715317351) passed 544 tests, signed metadata/archive verification,
exact four-package offline replacement, installed version checks and
relay imports. Python ssl reported OpenSSL 3.5.10 (1 Dec 2026).
Image 9ba9f396b3864a7b3385babcba0e34033be29ade3f4e567fadd46566ac9cd94d,
4680775375 bytes, OCI archive 1730211328 bytes, 21 layers, manifest
sha256:f9390f10a5c2605e847968a2f793418c48b98b8159155321a7b84d00a05c27aa.

| Squashed scope | Original | OpenSSL experiment |
| --- | ---: | ---: |
| Packages | 733 | 733 |
| Critical matches | 66 | 66 |
| High matches | 1044 | 1008 |
| Medium matches | 1767 | 1755 |
| Fixable critical | 11 | 11 |
| Fixable high | 132 | 96 |
| Fixable high + critical | 143 | 107 |

Expected reduction of 36 fixable high matches confirmed. All-layers
scope 737 packages, 66 critical, 1008 high, 1763 medium, 11 fixable
critical and 96 fixable high. Both scopes report 1323 existing
scanner-ignored matches; no new project suppression. Audit artifact
15938960054, 11506503 bytes, GitHub-reported SHA-256
96db696d92d9dd806b6358dd8313a5b3724b1ad2b069e468e522d5b28cdb2c29.
Evidence in this checkpoint is exact job logs and artifact metadata,
not a separately rehashed download of the new ZIP.
https://github.com/bugrakoc/AI-contained/actions/runs/47533371684

Keep experimental until remaining Python/wheel/embedded-runtime
remediation review, then qualify a consolidated candidate rather than
repeating native update/rollback for every dependency change. Do not
change the qualified Inference recipe or historical Core receipts.
Application startup/login, document workflows, relay integration and
native rollback are still required. No deploy or publication.

## Cumulative WebUI Python experiment (2026-12-05)

Re-downloaded 15938960054 and independently verified ZIP digest and
all listed internal report checksums. Of remaining 107 fixable
high/critical matches, 23 are in five selected Python packages:
PyJWT 2.13.0 -> 2.14.0 (7), Authlib 1.7.2 -> 1.9.1 (4),
joserfc 1.7.4 -> 1.7.5 (1), cryptography 48.0.1 -> 50.0.1 (4),
pypdf 6.21.2 -> 6.21.4 (7). Bounded fixes for recorded advisories,
not necessarily latest or free of other findings.
Exact wheel names and PyPI-published SHA-256 hashes reviewed at
https://pypi.org/project/PyJWT/2.14.0/
https://pypi.org/project/Authlib/1.9.1/
https://pypi.org/project/joserfc/1.7.5/
https://pypi.org/project/cryptography/50.0.1/
https://pypi.org/project/pypdf/6.21.4/
PyPI reports trusted publishing/provenance; independent attestation
verification has not been performed.

Pinned upstream source 926f826eaef6179c092a936eede6c7363e425975
pyproject.toml and backend/requirements.txt explicitly pin old
versions; these overrides are experimental, not upstream-qualified.
Dockerfile installs locked requirements into system Python 3.12.
PyAV is explicitly held at 14.0.1 due to upstream FIPS self-test
failure (discussion 15720), Playwright pinned to match compose
browser version, Torch <=2.9.1, PyArrow 20.0.0 for Pi compatibility.
Do not blindly upgrade these, replace embedded Node or FFmpeg
libraries, remove optional components, or suppress findings.

Same hosted-only webui_security=true rehearsal now includes prior
four-package OpenSSL refresh and five exact wheels. Binary-only,
no dependency resolution, explicit PyPI, hash lock, exact wheel
names, finite size budget. Offline build verifies wheel hashes again,
old versions, exact five Python inventory replacements and no new
pip check findings relative to upstream baseline. Existing conflicts,
if any, reported, not declared accepted. Smoke covers exact versions,
relay/OAuth imports, HS256/RS256 token round trip, rejection of wrong
key/expired token, JOSE, AES-GCM, Fernet and AES encrypted PDF round
trip. Does not prove actual application auth, document loading, OAuth
provider integration or native lifecycle. Record both system and
cryptography OpenSSL versions. Expected remaining 84 fixable
high/critical if no new findings (not yet measured).
No installer changes, publication or deployment.

## Cumulative WebUI Python hosted gate — passed (2026-12-05)

Exact revision 19cf165af6524169969a813bf50a558e1412bef7:
lifecycle regression 47535862514 and WebUI-only experimental rehearsal
47536965756 (job 145726449149) passed. Rehearsal ran 545 tests in
18.537s. Job log confirms signed Debian metadata and archive hashes,
exact five hash-locked wheels, exact four-package Debian replacement,
exact five Python inventory replacements, baseline and remaining
pip check conflicts both empty. Smoke passed exact versions, relay
imports, JWT (including wrong signing key and expired token rejection),
JOSE, AES, Fernet and encrypted PDF tests. System Python ssl reports
OpenSSL 3.5.10 (1 Dec 2026); cryptography backend reports OpenSSL 4.0.2
(25 Aug 2026). This does not establish full application compatibility.

Build plan 810f291e9cc21774df509dcb36b24cdc6c580d5d4611d01b0f9afdf687178f47;
image 2692806a5bb62a6ee36aab1ae62aa62a26a92c71f0474e7e1dbcf6e279746b51,
4699120907 bytes; OCI archive 1735876608 bytes, 21 layers, manifest
sha256:18a4e737bbe29faa7f0c74820878e7391500b0393f84b3755201bd7c451b1690.

| Squashed scope | Original | OpenSSL refresh | Cumulative |
| --- | ---: | ---: | ---: |
| Packages | 733 | 733 | 733 |
| Critical matches | 66 | 66 | 64 |
| High matches | 1044 | 1008 | 987 |
| Medium matches | 1767 | 1755 | 1743 |
| Fixable critical | 11 | 11 | 9 |
| Fixable high | 132 | 96 | 75 |
| Fixable critical + high | 143 | 107 | 84 |

Projected 23-match reduction confirmed in the effective runtime
filesystem. All-layers scope still has 742 packages, 66 critical,
1008 high, 1766 medium, 11 fixable critical and 96 fixable high:
old Python versions remain in inherited image layers, not the
installed runtime inventory. Do not present this as deletion from
the distribution artifact; retain both audit scopes. No new project
suppression; both scopes report 1323 built-in ignored matches.
Audit ZIP artifact 15939508537, 11496648 bytes, GitHub-reported SHA-256
5e7ef8a47377859af718d095e11c6a6193089ca8165bc71bbeab15039fdf4c0b.
This checkpoint uses job logs and artifact metadata, not an
independently rehashed copy of this new ZIP.
https://github.com/bugrakoc/AI-contained/actions/runs/47536965756

Remaining expected fixable runtime groups: bundled FFmpeg (60),
Playwright Node (16), other Python (8); confirm identities against
full reports before changes. Upstream deliberate PyAV and Playwright
pins remain relevant. Prefer bounded compatible upstream wheel review
and residual risk assessment over unsupported binary substitutions.
Candidate remains experimental: no full WebUI startup/authentication,
offline document workflow, native update/rollback or release
qualification. No deployment, registry publication or Inference changes.

## Third cumulative WebUI dependency experiment (2026-12-05)

Re-downloaded audit ZIP 15939508537, verified exact metadata SHA-256
5e7ef8a47377859af718d095e11c6a6193089ca8165bc71bbeab15039fdf4c0b
and every listed internal checksum. Exact remaining fixable runtime
matches: PyAV-bundled FFmpeg 7.1 (32, 3 critical), OpenCV-bundled
FFmpeg 8.0.1 (28, 3 critical), Playwright embedded Node 24.15.0
(16, 1 critical), eight Python packages (one each, two critical).

Selected next experimental additions to the previous five replacements:
- Playwright 1.60.0 -> 1.65.3 (16 matches). Upstream release Dec 1
  bundles Node 26.14.0; scanner listed fixes through 26.13.1.
  https://github.com/microsoft/playwright-python/releases/tag/v1.65.3
  New release changes browser pairing; external browser integration
  remains disabled/unqualified, must be re-qualified before enabling.
- Sentence-transformers 5.5.1 -> 5.6.0 (critical GHSA-jhr6-gm9c-rqjv,
  untrusted local custom model code). Upstream dependency ranges
  accept current Torch and the selected Transformers.
- Transformers 5.5.4 -> 5.10.1 (GHSA-xrqw-3rrv-vx5w).
  Minimum scanner fix 5.10.0 is yanked by maintainer; 5.10.1 is not.
  Source dependency ranges accept installed HF hub 1.33.0 and
  tokenizers 0.22.2. No blanket ML stack upgrade.
- Unstructured 0.22.31 -> 0.24.1 (critical GHSA-4mvj-m6j5-pmf7,
  URL partition SSRF). 0.24.1 additionally requires nh3>=0.3,<1;
  SBOM confirms nh3 absent. Explicitly add nh3 0.3.8 (HTML sanitizer)
  only; require absent baseline and exact inventory delta. Do not
  add unreviewed transitive packages. Both release source manifests
  retain filelock<4.0.0.
Exact wheel names/hashes from PyPI:
https://pypi.org/project/playwright/1.65.3/
https://pypi.org/project/sentence-transformers/5.6.0/
https://pypi.org/project/transformers/5.10.1/
https://pypi.org/project/unstructured/0.24.1/
https://pypi.org/project/nh3/0.3.8/
Sentence-transformers and nh3 wheels lack PyPI provenance; hash pins
do not establish independent publisher attestation. Review before
distribution. All ten wheels selected from the pinned native amd64
Python 3.12 base, binary-only, exact locked hash/name, total budget
96 MiB. Native wheel tag selection avoids rejecting manylinux1
Playwright or manylinux2014 nh3; still fail on any unexpected file.

Remaining five Python findings not targeted in this batch:
- Torch 2.9.1+cpu -> >=2.10.0 (GHSA-63cw-57p8-fm3p): untrusted
  checkpoint loading. Upstream explicitly caps Torch at 2.9.1;
  coupled torchvision/torchaudio runtime needs separate qualification.
  Do not allow arbitrary local model checkpoints/custom code.
- PyArrow 20.0.0 -> >=23.0.1 (GHSA-rgxp-2hwp-jwgg): IPC read
  memory safety; upstream pins for Pi compatibility. amd64-only
  experiment possible later with actual Arrow/data test.
- fsspec 2025.3.0 -> >=2026.6.0 (GHSA-27vj-qcqg-25rc):
  datasets 4.0.0 explicitly requires fsspec<=2025.3.0
  (https://github.com/huggingface/datasets/blob/4.0.0/setup.py).
  Requires a coordinated update.
- filelock 3.32.7 -> >=4.2.1 (GHSA-v4x8-3wr5-3wq8):
  Unstructured 0.24.1 requires filelock<4.0.0; risk involves
  ReadWriteLock SQLite path handling. Review shared writable paths
  and coordinate upstream constraints; no bypass of pip check.
- Black 26.5.1 -> >=26.10.1 (GHSA-cg8m-r9f2-5wm2):
  advisory specifically GitHub Action required-version handling,
  not established as reachable via WebUI formatting. Do not declare
  accepted or suppress; assess actual usage.

FFmpeg 60 matches remain separate. PyAV 14.0.1 deliberate FIPS pin,
new PyAV releases change major/API, and current OpenCV releases
include a major 5.x transition; exact bundled library versions
and ABI compatibility still need investigation. Some fixes demand
FFmpeg 9.1. No arbitrary shared-object replacement or removal.
Use trusted local embedding assets and restrict untrusted input;
network isolation and disabled web integrations are mitigations,
not proof of non-reachability or vulnerability clearance.

Cumulative experiment checks prior cryptographic/PDF smoke, exact
ten-wheel inventory (nine replacements + nh3 addition), no new
pip check conflicts, actual bundled Node version and Playwright
driver handshake (no browser launch), local HTML partition and
sanitizer, and real CPU embedding using BOTH prebundled model
names from pinned base environment with local_files_only and
trust_remote_code=False, network none, no user data or host mounts.
Read-only runtime, bounded memory and PIDs. If a smoke fails,
investigate rather than weaken isolation or download assets.
Expected remaining fixable high/critical 65 if no new findings;
not measured yet. No normal installer changes, no release
authorization, no host changes or registry publication.

## Third WebUI rehearsal failure and bounded correction (2026-12-05)

Revision c492ba7f70c005c696d09ec821404c34d0b2eb9b; lifecycle regression
47538721287 passed, hosted rehearsal 47539017069 (job 145732832016)
failed at the network-disabled read-only runtime smoke, after successful
image build 9ed63ae1a89cfe08e2ca23c6690d5cf986593c4736347bfd7d311eb02c887a29.
Build plan 81397e997c170fac9bb87f9708ffacb7c6f395b0a256c4b8cc84ef27a9f0d68e.
HTML partition reached Unstructured tokenizer, which attempted runtime
download of en_core_web_sm-3.8.0 from GitHub; DNS failed as intended.
Embedding smoke not reached, audit skipped, only build record uploaded.
Do not treat this as a successful qualification or enable network.

Unstructured 0.24.1 source unstructured/nlp/tokenize.py specifies
the model name, version, exact GitHub wheel URL and hash; its normal
loader first calls spacy.load and only downloads/installs on failure.
Official release en_core_web_sm-3.8.0 independently lists the same
SHA-256 1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85,
size 12806118 bytes, spaCy >=3.8.0,<3.9.0, MIT license. Pinned Open
WebUI requirements.lock uses spaCy 3.8.18 and does not list this model.
https://github.com/Unstructured-IO/unstructured/blob/0.24.1/unstructured/nlp/tokenize.py
https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0
Add exactly this model wheel as a second explicit Python addition;
11 total wheels, nine replacements, two additions, 112 MiB aggregate
wheel budget. Acquisition-only requirement uses reviewed direct release
URL and hash; offline installation retains name/version/hash lock,
no direct URL or network. Exact wheel file inventory, model hash,
old absence and no-new-conflicts gate retained. Smoke checks installed
model, then runs unchanged actual HTML partition and embedding tests.
Retain source and model licensing notices for eventual distribution;
release notes list MIT, not independent clearance of training assets.
No runtime network, writable root, downloader bypass or skipped test.
Retry the manually dispatched WebUI security experiment on new main.

## Third cumulative WebUI hosted gate — passed (2026-12-05)

Revision 5076956fb9f24595398b93bab4a0b24b69039429, lifecycle regression
47539370124 and hosted rehearsal 47540391286 (job 145737134048)
passed. Rehearsal ran 546 tests in 17.223s. Signed metadata and
archive verification passed; exactly eleven hash-locked wheels,
four Debian replacements, nine Python replacements and two required
additions; both baseline and final pip check conflict lists empty.
Packaged backend import resolution, previous crypto/JWT/JOSE/PDF
smoke, bundled Node 26.14.0 and Playwright driver handshake passed.
Preinstalled spaCy model resolved the offline HTML partition failure;
HTML extraction and sanitizer passed with network none. Both cached
CPU embedding models (sentence-transformers/all-MiniLM-L6-v2 and
TaylorAI/bge-micro-v2) successfully encoded two strings each into
finite nonzero 384-dimensional vectors, local_files_only=True and
trust_remote_code=False. No browser launch or full application test.

Build plan 245a634c3d1db88ced4948e11e46ffdfc2c9c112de19bea4d726e41f927f1d85;
image 3bdc86f8229ed34ef970883a46b5fbe78ee5df5c29f1387321d48c760cb8c038,
4942475021 bytes; OCI archive 1819847680 bytes, 21 layers, manifest
sha256:6d72641eee63937a3147d8d25787926dbd0bb243d6a7adbeb0be98e284bf23f6.

| Squashed scope | Original | OpenSSL | First Python | Third batch |
| --- | ---: | ---: | ---: | ---: |
| Packages | 733 | 733 | 733 | 735 |
| Critical matches | 66 | 66 | 64 | 61 |
| High matches | 1044 | 1008 | 987 | 970 |
| Medium matches | 1767 | 1755 | 1743 | 1727 |
| Fixable critical | 11 | 11 | 9 | 6 |
| Fixable high | 132 | 96 | 75 | 59 |
| Fixable critical + high | 143 | 107 | 84 | 65 |

Expected 19-match reduction confirmed: cumulative 78 fewer fixable
high/critical runtime matches (54.5%). All-layers scope 750 packages,
66 critical, 1008 high, 1766 medium, 11 fixable critical and 96
fixable high. Inherited older wheel/runtime contents remain in
distribution layers. Both scopes report 1323 built-in ignored
matches, no project suppression. Audit artifact 15940803599,
11624937 bytes, GitHub-reported SHA-256
0bf06c341529ebfb60376f6abc21bb95edff948d8c0109d8f15c5fb227142913.
Evidence is exact job logs and artifact metadata, not independently
rehashed latest ZIP.
https://github.com/bugrakoc/AI-contained/actions/runs/47540391286

Next: review exact FFmpeg wheel findings (expected 60 of 65 remaining
fixable runtime matches) and feasible upstream compatible releases;
do not override the deliberate PyAV pin or replace shared libraries
without explicit multimedia qualification. Five other Python findings
remain deferred for compatibility/applicability review, not accepted
exceptions. Preserve the passed candidate as a checkpoint. No
standard builder promotion, deployment, publication, or full
application authentication/document/lifecycle qualification yet.

## Fourth cumulative WebUI experiment: official multimedia wheels (2026-12-05)

Downloaded audit artifact 15940803599, SHA-256 matches recorded
0bf06c341529ebfb60376f6abc21bb95edff948d8c0109d8f15c5fb227142913;
all internal report checksums passed. Exact runtime findings still
65 fixable high/critical: PyAV FFmpeg 7.1 32, OpenCV FFmpeg 8.0.1
28, other Python 5. Of the 60 multimedia matches, 26 (13 per
binary including two critical each) explicitly list 9.1 as the fix.
A 9.0.2 update is a partial remediation, not full clearance.
Version-based match validity and reachability remain separate.

Latest stable PyAV v19.0.2 (2026-10-21) exact tag's
scripts/ffmpeg-latest.json selects pyav-ffmpeg 9.0.2-1.
The newer upstream vendor-only 9.1-2 release (2026-12-04) does
not establish an available stable PyAV wheel with that runtime.
OpenCV-Python tag 95 (2026-11-17) release explicitly bumps FFmpeg
to 9.0.2. Headless Python wheel 5.1.0.95 requires numpy>=2 for
Python>=3.9; current numpy 2.5.4. Exact PyPI CPython amd64 wheels:
av-19.0.2-cp312-abi3-manylinux_2_28_x86_64.whl (35.0 MB),
opencv_python_headless-5.1.0.95-cp37-abi3-manylinux_2_28_x86_64.whl
(63.7 MB). Neither has PyPI publisher provenance; pins verified
against published checksums, not independent signature attestation.
https://github.com/PyAV-Org/PyAV/blob/v19.0.2/scripts/ffmpeg-latest.json
https://github.com/opencv/opencv-python/releases/tag/95
https://pypi.org/project/av/19.0.2/
https://pypi.org/project/opencv-python-headless/5.1.0.95/

Upstream Open WebUI deliberately holds av 14.0.1 for FIPS self-test
compatibility (discussion 15720 and issue 15882). This is an
experimental override for ordinary rootless Fedora CPU containers,
NOT FIPS qualification; do not disable FIPS or change host security.
Both updates cross major versions. Maintain exact wheel inventory,
offline install, no new dependency conflicts. Thirteen wheels
(eleven replacements, two additions); 224 MiB finite bundle budget.
Existing standard builder, prior successful commit 5076956, and
all deployed images untouched. No custom FFmpeg build or substitution.

Add actual multimedia probes to the existing network-disabled smoke:
verify PyAV FFmpeg 9.0.2 and libavcodec major 63, inspect OpenCV
FFmpeg backend build info and verify libavcodec major 63; actual
faster-whisper decode_audio PCM 8kHz -> float32 16kHz with nonzero
signal; OpenCV PNG encode/decode, grayscale, resize and contour
preprocessing, RapidOCR import; independently generated five-frame
MPEG-4 MP4 fixture (system ffmpeg), decode through both PyAV and
OpenCV CAP_FFMPEG, verify frame count, dimensions and red channel.
Bounded writable temporary scratch only; no host mounts or internet.
All previous crypto, HTML and cached embedding checks retained.
Not actual Whisper transcription, RapidOCR inference, FIPS, broad
codec compatibility or full WebUI startup; native functional
qualification required. Expected remaining findings not claimed
until scanned. Do not pursue a custom 9.1 wheel or repeatedly
chase patch versions absent sufficient justification.

Five other fixable Python findings remain pending. No risk acceptance,
scanner suppression, standard builder promotion, deployment,
registry publication or licensing clearance. Run the existing
webui_security=true hosted-only workflow on new main.

## Fourth WebUI rehearsal failure and compatibility correction (2026-12-05)

Revision fb3dd0a1e7af7619922b2fb262ab5824f8bb07d7; lifecycle regression
47548095897 passed, hosted rehearsal 47548176192 (job 145761514007)
failed during functional smoke after successful build
5399c70c26d9d0ad87eb8a88eef6aed03c8f5affa3f7f2d90cf152a244c167ee.
Build plan 667f1b3f357a779270ac103653169a5c3b06d86d183211c2fa3dbc5455fdb216.
All thirteen wheels installed, exact eleven replacements and two
additions passed, baseline/final dependency conflict lists empty.
The PyAV/FFmpeg and OpenCV libavcodec version assertions were reached
and passed, but faster-whisper 1.2.1 decode_audio called av.open with
metadata_errors="ignore"; PyAV 19.0.2 raised TypeError for the removed
keyword. OpenCV functional image/video tests not reached. Audit
skipped; retained build record only, artifact 15944855506.
https://github.com/bugrakoc/AI-contained/actions/runs/47548176192

Upstream faster-whisper latest stable remains v1.2.1 (2025-10-31).
Its exact audio.py source uses this incompatible keyword.
https://github.com/SYSTRAN/faster-whisper/releases/tag/v1.2.1
https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/faster_whisper/audio.py
Retain original digest-pinned Open WebUI base's av 14.0.1 (also
the deliberate upstream FIPS compatibility pin); do not patch
faster-whisper, use an unreleased commit, or pursue alternative PyAV
versions in this batch. No separate PyAV wheel acquisition.
Keep OpenCV 5.1.0.95 trial with all real audio, image and video tests.
Require installed av 14.0.1, faster-whisper 1.2.1, PyAV libavcodec
major 61, and OpenCV libavcodec major 63. Exact package inventory
must preserve all unselected packages including av. Twelve wheel
bundle: ten replacements, two additions; 192 MiB budget. Add regression
test that rejects an av override or inventory change. Unbuffered
smoke and print captured synthetic stdout on failure so earlier
passing probes are visible; failure still propagates.

The previous 31-remaining projection is withdrawn. 32 fixable
high/critical PyAV matches remain; if the OpenCV update addresses
15 of its 28 matches (13 need FFmpeg 9.1), projected remaining 50
of original 143, not established until audit. Five other Python
findings remain. No exception or suppression, no FIPS claim,
no host changes or deployment. Retry the experimental rehearsal
at new main. Preserve the third successful candidate if this
bounded OpenCV-only multimedia attempt fails.

## Fourth cumulative WebUI hosted gate — passed with upstream PyAV (2026-12-05)

Revision 48c2355307bbbb999c75f37de683e94d5e92c4e7, lifecycle regression
47548533739 and hosted rehearsal 47548826129 (job 145763539556)
passed. Rehearsal ran 547 tests in 19.635s. Signed metadata and
archive hashes, twelve locked wheels, exact four Debian replacements,
ten Python replacements and two additions verified; baseline and final
pip check conflict lists empty. All prior crypto/JWT/JOSE/PDF, driver,
HTML and cached CPU embedding tests passed. Retained PyAV 14.0.1
libavcodec 61.19.100 and faster-whisper 1.2.1; actual 8 kHz PCM
decode/resample to 16 kHz passed. OpenCV libavcodec 63.1.102
confirmed; PNG round trip, grayscale, resize, contour preprocessing,
RapidOCR import and independent five-frame MP4 decoding through
both PyAV and OpenCV FFmpeg backend passed. No host mounts or
runtime network; no actual transcription or OCR model inference.

Build plan b74aa21af9c002b1a0708831836acdafb34e8bd8058484e4f2a8a9b261a14b05;
image ec1b72b5ee8ee33b825780a562a57e850cfcbba34a1a1bd278238d91f778f4e6,
5122752779 bytes; OCI archive 1887066112 bytes, 21 layers, manifest
sha256:58950f6e55335736faa1d27073ab4bb12d918899fa923480db589f5841211537.

| Squashed scope | Original | Third batch | Fourth corrected |
| --- | ---: | ---: | ---: |
| Packages | 733 | 735 | 735 |
| Critical matches | 66 | 61 | 60 |
| High matches | 1044 | 970 | 940 |
| Medium matches | 1767 | 1727 | 1716 |
| Fixable critical | 11 | 6 | 5 |
| Fixable high | 132 | 59 | 45 |
| Fixable critical + high | 143 | 65 | 50 |

Expected 15-match reduction confirmed, cumulative 93 fewer (65.0%)
fixable high/critical runtime matches. All-layers scope instead has
752 packages, 68 critical, 1049 high, 1888 medium, 13 fixable critical
and 107 fixable high (120 combined, up from 107 at third batch).
Old OpenCV FFmpeg remains in inherited layers alongside new FFmpeg;
runtime improvements are not removal from the distribution artifact.
Both scopes retain 1323 built-in ignored matches, no project suppression.
Audit artifact 15944931507, 11642119 bytes, GitHub-reported SHA-256
5a06f5d797f4c2955686f868969556fb7afa570bebaec251e099d7005b443cf8.
Evidence from job logs and metadata, not a separately rehashed ZIP.
https://github.com/bugrakoc/AI-contained/actions/runs/47548826129

Recommend end of iterative dependency experiments for M3.6 at this
checkpoint. Expected remaining fixable runtime groups 32 PyAV,
13 OpenCV FFmpeg 9.1 and 5 other Python; confirm from full report.
Review residual risks, provenance/licensing, and inherited-layer
distribution tradeoffs before release; no acceptance or suppression.
Promote only through controlled standard builder integration, then
native disposable Fedora VM startup, actual auth, document/embedding
workflow, execution relay, preserved chats and rollback qualification.
No deployment, publication, FIPS qualification, browser launch,
Whisper transcription or OCR inference clearance. M3.6 remains open.

## WebUI remediation consolidation and residual risk gate (2026-12-05)

Independently downloaded final audit 15944931507; exact ZIP SHA-256
5a06f5d797f4c2955686f868969556fb7afa570bebaec251e099d7005b443cf8
and all listed internal report checksums verified. Runtime report
confirms 50 fixable high/critical matches: FFmpeg 7.1 (32), FFmpeg
9.0.2 (13), torch 2.9.1+cpu, pyarrow 20.0.0, fsspec 2025.3.0,
black 26.5.1, filelock 3.32.7 (one high each). No scanner exception.

Residual risk review, not release clearance:
- Multimedia: preserve upstream PyAV/faster-whisper pin after observed
  incompatible API; OpenCV 9.0.2 fixes 15 matches but 13 require 9.1.
  A malicious local file can reach parsers despite network isolation.
  Restrict untrusted media/document inputs until reviewed; do not
  assert all matches exploitable or safe. Re-evaluate upstream stable
  wheels and dependency pins before enabling broader media workflows.
- Torch checkpoint loading and custom model code: use only reviewed
  local assets and no remote-code trust; this is a mitigation, not
  proof that every upstream model loader enforces the same option.
- PyArrow IPC parsing: review actual data loading paths and avoid
  untrusted Arrow input; upstream Pi pin may not be relevant on amd64
  but changing it requires qualification, not a blanket upgrade.
- fsspec and filelock: retain compatibility constraints noted above;
  no broad writable host shares, no network-enabled fetch path;
  local file handling and shared writable cache still need review.
- Black advisory is specifically its GitHub Action; installed
  formatter reachability not established. No project suppression.
- Raw runtime 60 critical/940 high and all-layers 68 critical/1049
  high remain. Fixable counts are not unique CVEs, nor risk scores.
  Review Debian backports/match namespaces and actual reachability
  before release. Current 1323 built-in ignored kernel-header
  matches not project-approved exceptions.
- Rootless, read-only root, cap-drop ALL, no-new-privileges, private
  localhost WebUI, internal network, separate Execution network
  none and guarded relay are existing defense-in-depth. Confirm
  live configuration and auth on native VM; not a sandbox escape
  proof. Do not expose this candidate to untrusted users or files.
- Inherited layers still include superseded binaries; squashed
  scanner scope is merged runtime filesystem, NOT a squashed
  distribution image. All-layers fixable high/critical =120.
  Evaluate separate flattened artifact in future only with exact
  config, labels, filesystem/ownership, startup and audit parity.
  Do not silently change qualified artifact identity.
- OpenCV/PyAV/FFmpeg and model licenses, exact corresponding source,
  notices and publisher provenance still require distribution
  review. No GHCR write permission or publication authorized.

Integrate the hosted-passed recipe into standard approval-bound
Core builder via lifecycle/webui_core_build.py. Identical composed
WebUI Containerfile, exact upstream digest, four Debian replacements,
ten Python replacements and two additions; no package changes.
New standard receipt binds security scripts, exact archive/wheel
locks and builder, base identity, context hashes, canonical plan;
separate ACQUIRE and BUILD approvals, private disposable acquisition
bundle, verified files before and after offline build; no deployment
authority. Host-side wheel validation uses the established safe
archive reader. Build-all uses separate per-component bundles.
Historical core_build.py and original recipes preserved; old receipt
reading remains supported, new local WebUI receipt registration
requires current exact nonexperimental plan. Experimental hosted
path remains available, with same smoke factored for normal hosted
WebUI path. Inference recipe/pins unchanged, but shared routing
module hash changes future Inference plan IDs; old receipts retained.
Normal rehearsal with webui_security=false must now pass full smoke
and audit before native portable VM update. No native validation,
registry publication, risk acceptance or M3.6 completion yet.

## Standard WebUI hosted gate — passed (2026-12-05)

Revision ea435b0b67c75b96d35f05a3f6d568a0736dd540; regression
47550283710 and normal nonexperimental WebUI rehearsal 47551518224
(job 145772077515) passed. Rehearsal ran 550 tests in 16.726s.
Signed Debian metadata and archive hashes, twelve locked wheels,
four Debian replacements, ten Python replacements and two additions
verified; baseline and final dependency conflict lists empty.
All previously qualified functional probes passed: JWT/JOSE/crypto,
encrypted PDF, Node 26.14.0 and Playwright handshake, offline HTML
and both embedding models (2x384 each), retained PyAV 14.0.1 and
faster-whisper audio decode/resample, OpenCV libavcodec 63.1.102,
image preprocessing, RapidOCR import and independent MP4 decoding.
Normal builder reproduces the experimental recipe and audit profile.

Build plan 6d73c8206905d983b5b091583022c251f79992b0af0179dc6b0199da261eec75;
image 33d27d2ab8e6ae2bfd9f914b0312d47d1a430d098ba450cc2073d8db39dd64fc,
5122752678 bytes; OCI archive 1887065600 bytes, 21 layers, manifest
sha256:cde4f671e077552c4e083ff5f06e8a6a5195bd096c7c0d5dd1ff6a995e6af4ee.
Merged runtime scope 735 packages, 60 critical, 940 high, 1716
medium, 5 fixable critical and 45 fixable high. All-layers 752
packages, 68 critical, 1049 high, 1888 medium, 13 fixable critical
and 107 fixable high. Both retain 1323 built-in ignored matches;
no new project suppression. These counts exactly match the final
experimental checkpoint. Artifact 15945693968, 11642284 bytes,
GitHub-reported SHA-256
fce0c14d1f69a5c500acecb020fa7adee5bb31a7dcf1ae6cb445f390be40d79a.
Evidence from exact job logs and artifact metadata, not a separately
rehashed copy of the new ZIP.
https://github.com/bugrakoc/AI-contained/actions/runs/47551518224

Standard hosted builder gate passed; no full application startup,
native lifecycle, flattening, license/provenance, risk acceptance,
registry acquisition or publication clearance. Next evaluate
distribution-layer reduction separately from the qualified build,
retaining immutable standard artifact provenance. Requalify any
different output identity. M3.6 remains open.

## Experimental flattened WebUI distribution comparison (implementation)

Add opt-in flatten_webui to the existing no-publication REHEARSE workflow.
Select component webui, webui_security=false, lean_inference=false,
flatten_webui=true. Normal builds, receipts, local installer and deployment
are unchanged. On the disposable hosted runner, after the standard image
and audit pass, build FROM the exact verified local ID with Podman
--squash-all, no pulls, no network and no RUN instructions. Require a new
ID and exactly one OCI layer; verify both OCI layouts, compare complete
OCI config except creation time, history and rootfs. Compare visible
filesystem paths, file bytes, ownership, mode, symlink targets, hardlink
relationships, device numbers, xattrs and non-directory mtime to seconds
using read-only observation in the rootless user namespace. Directory
mtime, subsecond precision, atime, ctime and inode numbers are not compared.
Repeat existing WebUI functional smoke against the new ID. Scan both
images using the same pinned scanners and database, both scopes; retain
separate reports and a derivation comparison, not a controlled build
receipt or installation authorization. Compare package inventory and
findings before deciding whether to adopt; scanner differences are not
proof of improved runtime security. Source notices and licensing duties
remain even if superseded bytes disappear. No image export artifact,
registry write, host changes, native qualification or publication.
Hosted compatibility, actual filesystem/config equality and scan results
are pending. A failure leaves the existing standard recipe qualified.


## Flattened WebUI hosted comparison — passed (2026-12-05)

Revision 3dd4ab55946e599bd1ea08f83e7d9da398a01632; lifecycle regression
47553387042 and standard WebUI + flatten rehearsal 47553566061
(job 145778488641) passed. Hosted regression 553 tests in 23.832s.
Original plan 6d73c8206905d983b5b091583022c251f79992b0af0179dc6b0199da261eec75,
original image 553f2be62bfd2e1762cd891115f30cc61c6b22d779d58071bb7c8bc96e8554d6,
flattened image 7e48ed2e2ab8174d7a56c566c1b0cc21bc3b032153e4e780f65321cc229793c7.
Original OCI manifest sha256:a4d905595723a53e1b8bf0b80f640cf9b15db85fa74b65805169785572831f29,
flattened sha256:c247a6dad191ef9ee3f03eb485ef60706a40b490c6ffc84b33c4281d89d48687.
Visible filesystem inventory matched 85018 entries,
SHA-256 2a6e4e24df5c029cd8606db2242303f266bf48047952d8f5ba453db135cb4299;
OCI config matched with the previously documented exclusions.
All standard functional probes repeated successfully on the distinct
flattened ID, including cached embeddings, crypto, PDF, HTML, relay
imports, driver handshake, PyAV/faster-whisper and OpenCV decoding.

| Metric (all-layers scope) | Standard | Flattened |
| --- | ---: | ---: |
| Compressed layer bytes | 1887016106 | 1743955481 |
| Layers | 21 | 1 |
| Packages | 752 | 735 |
| Critical matches | 68 | 60 |
| High matches | 1049 | 940 |
| Medium matches | 1888 | 1716 |
| Fixable critical | 13 | 5 |
| Fixable high | 107 | 45 |

Same-job Syft/Grype comparison: both flattened scopes match the
original squashed scope in reported summary counts, including 1323
scanner-default ignored matches. No suppression introduced. Compressed
layer bytes reduced by 143060625 (7.58%), not a measurement of registry
transfer or deduplication across releases. Flattening removes inherited
superseded content; it does not reduce the remaining runtime matches.
Artifact 15946723304, 22900226 bytes, GitHub-reported SHA-256
0457f38549f0a0bb2a84409fc7d333fb53912c1b809e87ceafc92f3ab9bda9dd,
expires 2026-12-12. Evidence is exact job logs and artifact metadata,
not independently downloaded/rehashed full reports.
https://github.com/bugrakoc/AI-contained/actions/runs/47553566061

Recommend flattened WebUI as an optional future distribution derivative,
retaining layered standard local builds; single-layer images trade
incremental transfer/deduplication for removal of superseded contents.
No promotion to installable receipt, automatic flattening, registry
publication or clearance. Need distinct provenance and native runtime
qualification before distribution. Stop iterative dependency/layer
experiments at this checkpoint. Next: native standard WebUI build on
existing disposable portable CPU Fedora VM, update and rollback using
exact locally verified artifact IDs, preserve all five volume mappings
and check actual login, chat persistence, local generation, document
embedding/retrieval and Execution relay. Full application startup,
browser launch, transcription and OCR inference were not tested by
hosted smoke. Native standard success is not evidence of native
flattened-image startup. Release licensing, residual vulnerability
review, trusted acquisition and remaining lifecycle gates stay open.

## Native portable CPU WebUI qualification — scoped pass (2026-12-05)

Operator transcript at 071a56f7dc4093b11528a3d6d2b8dc6db7b1fbfe:
553 tests, two skipped, no failures. Pinned bases present; separate
ACQUIRE and BUILD approvals, verified archives and offline build passed.
Native plan 6d73c8206905d983b5b091583022c251f79992b0af0179dc6b0199da261eec75
matches hosted plan. Registered local image
2d919b48e9d30a542870e281938cff1b2116bcca67e126bb8010caf287a40313;
original ea60616d2321ac43e1bc1f04ca36805c96e8c55dc0e0fbc41bb4f1494a5ed1d1.
Initial update active; operator confirmed existing login, conversation
access, actual Qwen generation and new conversation persistence after
refresh. All five volume mappings unchanged. SELinux Enforcing.

Synthetic test.pdf contained reference code NEPTUNE-4827. Native-mode
answer incorrectly returned filename on both original and updated
images. Read-only database query on updated image confirmed one matching
upload, status completed, no error, 63 extracted characters, correct
reference code present. Direct plain-text question passed. Original
image native-mode trace showed list_knowledge_bases query test returned
empty list; model misinterpreted it. Exact upstream revision
926f826eaef6179c092a936eede6c7363e425975 utils/tools.py
is_file_context_enabled defaults to legacy or sessionless calls unless
model capability overrides it; native browser mode provides file tools
instead of automatic context injection by default. Legacy-mode PDF
question passed on both images. No observed regression on this fixture;
model/tool selection is plausible cause, not proven universal explanation.
Retain existing default for capable agents; document legacy alternative
for weak tool-calling models. No security settings relaxed. No standalone
vector-query evidence, broad PDF corpus, OCR or transcription claim.

Rollback passed with portable-backup-502r07sa, original configuration
63f28685ba071e3b8b1e7ac04154ed4b547f928261fa37e2453779d08b4fc01f
restored exactly. Reactivation passed with portable-backup-2b90gur8,
updated configuration
aeb55c3de009f35df2d58c2fbf8086d6831aceb48ab7f5f391ac5f389a0a4862
restored exactly. Both report authenticated WebUI Execution, mounts,
network/security and model inventory checks passed; all three healthy.
Final deployment active with updated standard WebUI and previous image
retained; five mappings unchanged, SELinux Enforcing. CPU scope, no
host policy change. Operator confirms legacy PDF test still passes.
No model-driven Execution call verified; defer to capable model test
rather than requiring Qwen 0.5B native tool competence. Conversation
persistence across the complete rollback cycle not separately confirmed.
Native flattened image not qualified. M3.6 remains open; next review
portable Execution security refresh and remaining package/lifecycle gates.
No image deletion, publication or acceptance.

## Execution native acquisition drift — bounded lock correction (2026-12-05)

Native portable acquisition at 8d9b5f90c34830422a94c440c71978d5d836e061
stopped on signed APT metadata resolution mismatch, before verified
bundle publication. Plan 830acac5acce46b50647f46123cc1b07f46e46fcde382c76f78ad4706a7a7d07;
retained stage stage-tfoetauw and acquisition.log in its portable slot.
Subsequent build correctly refused unresolved staging. Operator log
shows exactly nine FFmpeg-family resolution changes from
7:7.1.5-0+deb13u1 to 7:7.1.6-0+deb13u1: ffmpeg, libavcodec61,
libavdevice61, libavfilter10, libavformat61, libavutil59, libpostproc58,
libswresample5, libswscale8. Public Debian pages checked still list
7.1.5; newer version evidence is the native APT resolver transcript,
not an independently verified advisory or changelog. Update only these
nine existing lock entries; keep 336 Debian packages, 12 wheels,
six base security replacements, signed metadata, exact inventory checks
and offline installation. New acquisition digest gives a separate
portable cache slot; preserve old failed staging, no global cleanup.
Fresh hosted Execution build/audit and native acquisition/build needed;
previous scan does not qualify new output. No activation, publication,
security clearance or host changes. If repository resolution differs
again, stop and inspect rather than loosen verification.

## Refreshed Execution hosted audit and native portable qualification — scoped pass (2026-12-05)

Source fe53b6fceeb247c126b52226ed742edcba4bc54a; push regression
47559331067 passed. Hosted rehearsal 47559556976, job 145797426745,
passed 553 tests in 24.049s and completed build and both audit scopes.
Native and hosted acquisition plan
 d4adce884ca154c6132397ad69a923f18d616f7ff5295ced843fa179329f462b
and offline plan
 80361d5af83c36eff073fcd848ce4807a839e7d13386ce6874d47220777cbca0
match exactly; 348 archives, 386499059 bytes. Native output
2186ede82f705a7343100efaa95b78404adbb6d41d44176863b97c3903e73358;
hosted output fe0f9a8e46f032c9c8aa8c3d155ef9372555db00a4f1e427d2dec59e8135dc23,
1849875261 local bytes, 649743872 OCI archive bytes, 13 layers, manifest
sha256:034411ce64d2b34f95924558beb4183a836fd64f544bb2525c55f09c1aecaea6.
Matching plans are not byte-identical image reproducibility.
Runtime scope 525 packages, 58 critical, 817 high, 1452 medium;
all-layers 532 packages, 58 critical, 817 high, 1458 medium.
Both scopes zero known-fix critical/high matches, zero ignored matches;
15 medium, 3 low and 2 negligible known-fix matches remain per scope.
FFmpeg family 7.1.6 confirmed; package-level high/critical counts
unchanged from prior 7.1.5 remediation audit. Findings may repeat across
binary packages from one source; no claim of unique CVE counts or
security clearance. Artifact 15949776796, 5301016 bytes, reported digest
sha256:ac7f7a82bd7887b7fd4ae3033d0ce5478c167d99b0ba5269d2b72eb9fe49d488,
expires 2026-12-12. Evidence from exact job logs and artifact metadata,
not independently downloaded/rehashed full archive.
https://github.com/bugrakoc/AI-contained/actions/runs/47559556976

Native CPU VM: initial update passed (backup portable-backup-016oufwc).
All nine FFmpeg and six base security package versions matched the
reviewed lock via dpkg-query. Direct execution smoke passed Open Terminal
0.18.8 metadata, NumPy/pandas/SciPy, Matplotlib chart, openpyxl workbook
round-trip, DOCX creation, LibreOffice PDF conversion, Poppler extraction
and rasterization, Tesseract eng+tur on synthetic Latin reference code,
FFmpeg AAC encode/decode. Temporary outputs removed by test context.
Not comprehensive format, Turkish OCR accuracy or agent-tool testing.
Workspace proof at /home/user/workspace/m36-execution-8zsz_43v/proof.txt
SHA-256 0926a28f9a40c136dd63127d3548e16e38567955b5ac3916fe06e4083a8ad4c7
matched before and after update, rollback and reactivation; retain fixture.
Rollback backup portable-backup-8d3rdjja restored original Execution
b90444b00822959f88ce08a73b1e8c2ffbc3dad736ed6bca130df7a8c10e24fd
and configuration aeb55c3de009f35df2d58c2fbf8086d6831aceb48ab7f5f391ac5f389a0a4862;
FFmpeg 7.1.5 and OpenSSL 3.5.9 confirmed. Reactivation backup
portable-backup-dglji0pw restored refreshed image and configuration
06335376bbf246f41dd33c9d1acc87a7f220cc51501ba5116692d1bbaa2918c9
exactly; FFmpeg 7.1.6 and OpenSSL 3.5.10 confirmed. Every transition
reported authenticated WebUI Execution, security/network, mounts and
inventory passed; all components healthy, all five volume mappings
unchanged, no host policy change, SELinux Enforcing at final check.
Inference and WebUI image selections unchanged (containers restarted).
All three refreshed standard images now active on disposable CPU VM,
original images retained. Scoped Execution qualification passed; no
full model-driven agent test, migrated-host Core update, release
licensing/provenance or registry clearance. Next portable package
activation/rollback and remaining lifecycle gates; no more dependency
experiments indicated. M3.6 remains open.
