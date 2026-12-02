# M3.4 — Approval-bound package management (in development)

## Scope and threat model

The first implementation accepts strict schema-1 requests for Debian or Python, and operator-supplied exact locks with SHA-256 archive identities. Python wheel acquisition and inactive derivative construction are implemented for the historically reviewed local M3 Execution base only. APT requests and lock review are supported; APT acquisition/build is deliberately refused. No automatic dependency resolver, arbitrary index, source distribution, URL, executable command, upgrade/removal, or activation command is provided. This is not a portable installer or a full A08 pass.

The agent can write a JSON request to its workspace and present it to the operator. It cannot call the host CLI, access the build cache, mount the engine socket or authorize provisioning. The operator explicitly selects an exported local file; there is no shared request daemon, automatic processing, or new mount. A TTY and fresh challenge are operator interaction controls, not authentication against malicious code already running with the host account. The existing rootless/SELinux and runtime isolation policies are unchanged.

## CLI

All commands take a local operator-selected regular JSON file. Request validation does not require Podman, a healthy deployment or network. Review/acquisition/build checks rely on current host prerequisites, reconstructed historical artifact evidence, and (for Python) verified healthy M3 transaction and actual running Execution image identity.

```sh
./ai-contained packages request REQUEST.json
./ai-contained packages plan REVIEW.json
./ai-contained packages build-plan REVIEW.json
```

These three commands do not acquire software, create cache entries, build or activate images. `build-plan` requires an existing matching verified bundle. The request schema is:

```json
{"schema":1,"ecosystem":"python","packages":[{"name":"example-addon","version":null}]}
```

The review schema is:

```json
{
  "schema": 1,
  "request": {"schema":1,"ecosystem":"python","packages":[{"name":"example-addon","version":"1.0"}]},
  "lock": [{"name":"example-addon","version":"1.0","sha256":"0000000000000000000000000000000000000000000000000000000000000000"}]
}
```

Both examples are fictitious, for schema/preview testing only. Do not acquire or build from them. The operator must supply a complete exact lock from independently reviewed package metadata, including dependencies not already satisfied by the base. No claim that a syntactically valid lock is safe, authentic or complete. Python dependency metadata is checked during offline installation; base distribution upgrades/removals and conflicting additions are rejected.

When separately authorized for real reviewed software, run:

```sh
./ai-contained packages acquire REVIEW.json
./ai-contained packages build-plan REVIEW.json
./ai-contained packages build REVIEW.json
```

Acquisition and build require distinct interactive TTY challenges: operation verb, complete deterministic plan SHA-256 and fresh random challenge; ten-minute input expiry. No saved approval, yes flag, noninteractive approval or agent callback. Recompute the plan and verify state under the canonical lifecycle lock before executing; verify again before publishing evidence. Plans include source hashes, immutable base and historical build evidence, exact dependency names/versions/hashes, and current transaction. Build plan also binds verified archive inventory, offline policy and unique candidate tag. Failed or interrupted operations cannot publish a completed receipt. Do not run older checkouts or direct Podman commands concurrently; the lock is cooperative.

## Acquisition/build boundaries

Acquisition uses a disposable rootless container from the reviewed local Execution image: no image pull, nonroot UID, read-only root, all capabilities dropped, no-new-privileges, bounded RAM/PIDs, no GPU, no host workspace or credentials, only private staging mounted writable. Pip uses fixed PyPI index, binary wheels only, exact hashes, no dependency resolution, no proxy and no cache. Pasta gives the acquisition container network access; it is not a destination-enforced egress allowlist. This is not suitable for unapproved arbitrary network fetch or agent access. No network in the running Execution container.

Cache namespace: `$XDG_CACHE_HOME/ai-contained/packages-v1`, default `~/.cache/ai-contained/packages-v1`. Preserve historical M3 build evidence and persistent model/runtime volumes. Unique private staging, exact layout and archive inventory/hash verification, atomic publication and directory fsync. Verified bundle keyed by acquisition plan digest. A 2 GiB aggregate archive bound is checked after acquisition, not a filesystem quota during download; 4 GiB expanded archive size and 100,000 member limits checked before installation. Failed/unpublished stages remain for inspection; no automatic deletion or reuse. General quotas, eviction, retention, diagnostics and interrupted-resource cleanup are M3.5 work.

Build uses immutable reviewed Execution ID, explicit private source context, read-only verified bundle, network=none, pull=never and no build cache. Install additions in a separate venv that inherits base libraries but is not on Open Terminal's normal interpreter path. Trusted base pip writes into the venv site-packages directory; newly installed interpreter is not invoked during build. Metadata-only dependency and distribution inventory checks; reject .pth/startup hooks, .data relocation, path traversal, special archive files, conflicting installation paths and console/GUI entry points. Use `/opt/ai-contained/packages-v1/bin/python` explicitly when a candidate is eventually deployed. No PATH or entrypoint modification. This conservative first version excludes many legitimate wheels. It does not prove that package code is safe when deliberately executed later. Python dependency extras, direct URLs and unsupported wheel layouts are rejected.

Verify output ID via iidfile, tag and immutable-ID inspection, platform and inherited image configuration, provenance labels and rechecked bundle/host plan. A successfully built candidate is retained inactive; the receipt explicitly records runtime_validated=false, independent_attestation=false and activation_authorized=false. Build failure may leave an unaccepted image or stage; no automated tag overwrite or global cleanup. Do not use manual deployment to bypass the lifecycle safeguards. Candidate activation requires M3.6 integration and separate explicit approval.

## Regression evidence and open gates

Baseline exact revision 5205748: [310/310 existing tests](https://github.com/bugrakoc/AI-contained/actions/runs/46971398765), 17.495s. First expanded run at 2b48f16: [332 tests, one failing](https://github.com/bugrakoc/AI-contained/actions/runs/46971764822) due to interpreter-dependent JSON nesting; explicit depth limit added at 479d8af, [332/332](https://github.com/bugrakoc/AI-contained/actions/runs/46972067234), 12.036s. Follow-up 36ee6e8: [332/332](https://github.com/bugrakoc/AI-contained/actions/runs/46972142661), 15.026s, including actual running image recheck and implementation hashes. Wheel layout and CLI tests at 32aa806: [340/340](https://github.com/bugrakoc/AI-contained/actions/runs/46972304762), 14.991s. Synthetic wheel installer fixture initially failed at c66e104 (342 tests) and c4f0a9d (343 tests) because the CI Python environment has duplicate installed distribution metadata. The production inventory check was retained. The fixture now uses a private base venv with copies of existing runner pip/packaging modules; no network acquisition. At **3ef20ac8915b52c67b4a1e8234178714c8986f67**, [343/343 passed](https://github.com/bugrakoc/AI-contained/actions/runs/46972977318), 21.493s, including both real offline synthetic-wheel install and explicit import (VALUE=42), and missing-dependency rejection. This is an actual pip/venv test, not Podman validation or evidence that the pinned Execution base has a clean inventory. Also test cross-wheel duplicate files and file/directory collisions while allowing shared directories. No baseline tests removed.

No real package acquisition, real Podman derivative build, runtime smoke test, host mutation, live deployment activation or changed-code host check has been performed in this development environment. Before requesting operator-approved acquisition, verify read-only status and package plan on the existing Fedora deployment. Test an independently reviewed compatible wheel in the disposable acquisition/build path, then run a confined disposable candidate smoke test with synthetic data only. Do not mount live workspace, state, credentials, models or recovery volumes in tests. Full A08, A06–A09, APT operations, real CPU/fresh installation, reboot/recovery, portable provenance and release acceptance remain outstanding. Stop at M3.4; do not start M3.5 without maintainer instruction.

### Fedora read-only compatibility checkpoint

Operator fast-forwarded from a8757a5 to 75fca5a and submitted status and package-plan output. Rootless Podman, SELinux Enforcing, guard/transaction integrity verified, only new role healthy/permitted, no observation errors, all 11 stages completed, no pending stage, verified reserve, transaction d3c3fae228764cf1aa2d82248531fd50 and original plan 05204d189ec9965dfa9793a5bd4fa571095634aae6db6a62af83cfa1f247cfe8 unchanged. Fictitious package preview returned b3f1a4f987c892ca018803a223badbe55e7a304585b2dab661ea29d8addb7b24, reviewed base aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397, historical base evidence 02915d1d1548e28300cb4cab7f93f3686c06af3110438bbba41d2b902b0f3c17, no acquisition/build/activation authorization. This is successful read-only host compatibility, not a real package build or renewed full runtime/migration acceptance. Maintainer permits stopping/removing/recreating project containers when helpful; persistent data, recovery evidence, unrelated resources and host security policy remain protected. Retain currently healthy baseline for package acquisition/build checks, since these depend on the verified active transaction. No host service mutation requested at this checkpoint.

### Real approved acquisition and offline derivative build (operator evidence)

At code-identical documentation checkpoint 32e6559, disposable reviewed base probe returned duplicate distributions [], humanize already installed false. Reviewed humanize 4.17.0 acquisition plan a0dbdb479698962e92090cd8c3c44b0b2d37f9e766e1c90666e06c3a43e13e12 was explicitly approved using the fresh challenge. Verified cache publication succeeded with one wheel humanize-4.17.0-py3-none-any.whl, 133715 bytes, SHA-256 02d0899527760efe18011944f882df4970943b4cdff7b5a0ba7fed43a576ef98. Independent cached build preview returned d04538f1176068a7250165d09267ca4ddea91ca594db5cd74bd10ef77f5b4e71. Operator explicitly approved the fresh build challenge. Build receipt returned candidate localhost/ai-contained-execution:pkg-v1-147df6395d6c3423469b36ff, immutable image 2d7fd0f02357700be9fbdf07390f42cd7dd1e93266b358e01eb0b5de9d71981f, network none, pull never, runtime_validated=false, independent_attestation=false, activation_authorized=false. Compared receipt plan with displayed approved plan and independently recomputed full build digest: exact matches. Actual local acquisition and offline build passed; not runtime acceptance. Added exact-ID disposable test scripts/package-m34-smoke.sh: compare default base/candidate Python distributions, derivative inventory and function, nonroot/read-only/capability/network checks, synthetic IPC authentication and actual package invocation via Open Terminal. No live mounts, activation or host policy changes. Run only the exact reviewed candidate; script has not yet been executed on Fedora. APT operations, generalized package resolution and full A08 remain outstanding.

### Python candidate disposable runtime smoke — passed

Operator at 53abcc1 ran bash syntax check and scripts/package-m34-smoke.sh against exact candidate 2d7fd0f02357700be9fbdf07390f42cd7dd1e93266b358e01eb0b5de9d71981f. All checks passed: unchanged default Python distribution inventory; nonroot identity, read-only root/application/prefix, zero capabilities, no-new-privileges, no GPU/management sockets and network isolation; exact Humanize addition and functional result; Open Terminal 0.18.8 IPC health, missing/invalid credentials denied (401), restricted features, authenticated Humanize command (200), no default TCP listener, graceful shutdown. Test fixture emitted wildcard CORS warning; it used an isolated Unix socket with no TCP listener or external network, and did not specify a CORS restriction. Inspection of the current production Execution Quadlet template also found no explicit CORS setting; do not assume a production restriction exists. Review actual browser-facing relay and CORS boundary before full security acceptance. No claim of a browser-facing CORS test. Subsequent status confirmed SELinux Enforcing, rootless Podman, only M3 active/healthy/permitted, guard and transaction integrity verified, no observation errors, original transaction and recovery reserve unchanged. No activation or live data changes. Python scoped real acquisition/build/runtime gate passed; original build receipt remains unchanged, runtime evidence recorded separately. APT, dependency resolution and full A08 remain open.

### APT implementation foundation

The Python gate is scoped and complete; M3.4 remains open for APT. New independent lifecycle/package_apt.py validates exact Debian name/version selections (rejects trailing APT +/- selectors and architecture qualifiers), byte-level archive inventory/hash checks and exact installed-inventory additions without replacing existing packages. New tests/test_package_apt.py covers five positive/negative test cases. No APT operation is exposed by these changes, no historical Python source/plan or receipt changes. Next implement constrained signed-index acquisition and exact offline APT simulation/install in separate derivative build, reusing the canonical approval and locking semantics. APT maintainer scripts can execute during image construction; reviewed package hashes are not a guarantee of script safety, and image-level package inventory alone does not prove unchanged runtime files. Validate confinement, source policy, package metadata, existing software and actual runtime functionality before scoped acceptance. CI for e6662ee was queued when this record was prepared. No real APT acquisition or build performed.
