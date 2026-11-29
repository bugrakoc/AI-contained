# Architecture

## Decision: monolithic replaceable runtime

One rootless Podman runtime container bundles Ollama, Open WebUI, Open Terminal, approved execution dependencies and a lightweight supervisor. No separate inference, harness, execution or gateway containers in the baseline. Optional web tools are planned as part of this deployment, only if their internal egress isolation can be enforced. Simplicity, reproducibility and recovery by container replacement take priority over independent component deployment.

```text
Browser -> loopback -> [ AI-contained container ]
                        supervisor
                        Open WebUI -> Ollama (CPU/GPU)
                                   -> Open Terminal -> restricted worker
                                   -> optional web tools (gated)
                        persistent data mounts
Host operator -> lifecycle/provisioning CLI -> approved image and manifests
Host metadata-only update checker -> notification to operator
```

The host CLI and optional host user-systemd metadata checker are outside the runtime trust boundary; they are not additional always-running application containers. Build/provisioning jobs are temporary operator-controlled maintenance activities. Runtime must not have their sockets, credentials, writable configuration or authority.

## Image and processes

Pin all upstream source/image/package versions and integrity information; build a single versioned image, or approved derivative with additional packages. No runtime pull, installer or self-update. Review licenses and redistribution requirements. Choose a small supervisor with proper child reaping, signal forwarding, dependency ordering, bounded restart behavior, and health checks for each service. Stop cleanly before stateful replacement. CPU baseline and optional NVIDIA CDI profile. Container GPU device exposure is container-wide by default; restrict worker access where demonstrably enforceable and document residual exposure. Do not claim GPU is accessible only to Ollama without tests.

## Persistent data and recovery

Use namespaced independent data volumes for models, inference caches, UI database/configuration and knowledge data, and workspace. Keep secrets and approved package/lock manifests under operator control outside agent-writable storage. Mount each volume at explicit paths; use read-only access where supported and separate writable cache/state. Do not persist system binaries, Python site-packages, plugin code, supervisor configuration or executable search paths in writable shared data. Audit upstream writable locations, startup hooks and caches for code loading. Model and cache preservation does not imply arbitrary cached code is trusted.

Repair/reinstall stops the runtime and recreates only owned container resources from the exact approved local image, retaining volumes and package manifests. No new image pull or data deletion during repair. Update and rollback retain or restore compatible state; snapshot before migrations, never assume old binaries can read a new database. Validate backups and recovery. Cache clearing and factory reset are explicit, separately scoped operations; uninstall preserves data by default. If the approved image is missing, fail closed and offer operator-initiated reprovisioning rather than downloading silently. Existing Ollama/Goose resources are untouched.

## Internal trust boundaries

A single outer container is a host isolation boundary, NOT an isolation boundary between its services. Shared network namespace means localhost APIs are reachable by default; different UIDs alone do not fix TCP access. Use separate service identities, restrictive filesystem permissions, private authenticated interfaces and a restricted execution worker (e.g. tested process-level sandbox with network denial and minimal mounts). Evaluate feasibility under rootless Podman, SELinux, dropped capabilities and no-new-privileges; do not silently add privileges or disable SELinux. Deny worker access to management APIs, service secrets/state, executable stores, host and unauthorized egress. Keep runtime offline by default. Publish only authenticated WebUI on loopback. If enforceable internal confinement is unavailable, do not enable autonomous shell execution; return to the operator for an architecture decision. No automatic fallback to multiple service containers.

## Software and updates

Agent submits structured request; trusted operator UI outside agent control displays exact package/version/source, dependency closure and impact. Approval binds to reviewed plan. Host provisioner builds an approved derivative image (no raw agent commands), then replaces the runtime while retaining data. Record lock manifest and rollback image. Package changes affect the shared runtime image; verify no dependency conflicts or unexpected startup hooks, and re-run all service tests. Use isolated dependency environments where feasible.

Metadata checker is host-side, least privilege, no workspace or container-engine access, no downloads of executable artifacts or ability to invoke provisioning. Configurable schedule, strict offline opt-out. Explicit update command reviews/downloads/applies approved artifacts.

Optional web retrieval requires worker egress denial and constrained trusted retrieval interfaces even though services share the container; if not enforceable, keep the online feature disabled and seek operator decision. No unrestricted web-to-executable path.
