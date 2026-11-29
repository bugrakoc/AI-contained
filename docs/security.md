# Security policy

## Mandatory

- One rootless Podman runtime container, no privileged mode, host network/PID/IPC, engine sockets or broad host mounts. Drop capabilities, no-new-privileges, bounded resources, read-only root filesystem with justified writable paths. Non-root runtime and separate service identities where enforceable. SELinux enforcing on Fedora.
- The monolithic container protects the host but does not isolate internal services from each other by itself. Shared localhost and GPU devices are potential attack surfaces. Enforce worker-level filesystem, credential, process and network restrictions; test access to service management APIs and persistent state. Do not enable autonomous shell execution if the internal boundary cannot be enforced. No privilege escalation workaround.
- Default runtime offline; deny agent access to internet and host outside application controls. Optional search/fetch is gated on demonstrable worker egress isolation. Never expose arbitrary download-to-execute or package manager routes.
- Loopback-only authenticated UI. Disable automatic plugin dependencies, in-process arbitrary plugins, unapproved model pulls and other automatic software acquisition. Validate persistent settings and alternate API paths.
- Software installation is allowed only after explicit human authorization enforced outside the model and runtime. Default deny; no blanket approval; one approved version/source/dependency plan per transaction. Host-side provisioner rebuilds approved image and recreates runtime. No privilege escalation or host package installation on an agent's behalf. Review shared-image dependency effects and verify all services afterward.
- Automatic update detection is permitted and encouraged. Metadata and advisory checks only; no image layers, packages or executables downloaded automatically. Downloading and applying updates requires an explicit operator update command. No auto-pull, auto-update or agent-accessible provisioner. Host checker cannot modify runtime state. Strict offline profile disables checks.
- Pin runtime images by digest or verified immutable local image identity; review provenance, dependency hashes, licenses and changes. No mutable fallback tags. Operator-owned package and model manifests. Operator approves model acquisition separately. No telemetry.
- Persistent data volumes are not trusted executable stores. Deny agent writes to software/configuration, secrets, startup hooks and service state. Review cache code-loading behavior; preserve data without automatically trusting executable content. Back up state and support rollback.
- Repair/reinstall must preserve volumes by default; uninstall preserves data; explicit scoped confirmation for purge. No secrets in logs or test evidence.

## Threat model and limitations

Host operator, kernel, container engine and approved software are trusted; agents, generated code, documents and external data are untrusted. Consider prompt injection, malicious packages, credential theft, lateral movement inside the monolith, exfiltration, resource exhaustion and escape.

Container isolation is not VM isolation. The single-container decision deliberately trades inter-service container isolation for lifecycle simplicity. Approval does not prove package safety. Generated code can recreate third-party snippets; noexec mounts do not stop interpreters reading scripts. Control acquisition/installation paths and trusted storage, not all possible code authorship. Text retrieval can convey code. Network controls must enforce policy independently of model behavior.

Automatic checking discloses limited network metadata to upstream providers; make schedule configurable and provide offline opt-out. Treat release metadata as untrusted; never execute it.
