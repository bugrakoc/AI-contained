# Security policy

## Mandatory

- Rootless Podman; no privileged containers, host network/PID/IPC, engine sockets or broad host mounts. Drop capabilities, no-new-privileges, bounded resources, read-only root filesystems with justified writable paths. Non-root container user where supported. SELinux enforcing on Fedora.
- Default runtime offline; deny agent access to internet, host and unnecessary peer services outside application controls. Optional search/fetch is separately isolated and opt-in. Never expose arbitrary download-to-execute or package manager routes.
- Loopback-only authenticated UI. Disable automatic plugin dependencies, in-process arbitrary plugins, unapproved model pulls and other automatic software acquisition. Validate persistent settings and alternate API paths.
- Software installation is allowed only after explicit human authorization enforced outside the model. Default deny; no blanket approval; one approved version/source/dependency plan per transaction. No privilege escalation or host package installation on an agent's behalf.
- Automatic update detection is permitted and encouraged. Metadata and advisory checks only; no image layers, packages or executables downloaded automatically. Downloading and applying updates requires an explicit operator update command. No auto-pull, auto-update or agent-accessible provisioner. Checker cannot modify runtime state. Offline profile disables checks.
- Pin runtime images by digest; review provenance, dependency hashes, licenses and changes. No mutable fallback tags. Back up state and support rollback. Operator approves model acquisition separately. No telemetry.
- Data-preserving uninstall by default; explicit confirmation for purge. No secrets in logs or test evidence.

## Threat model and limitations

Host operator, kernel, container engine and approved software are trusted; agents, generated code, documents and external data are untrusted. Consider prompt injection, malicious packages, credential theft, lateral movement, exfiltration, resource exhaustion and escape.

Container isolation is not VM isolation. Approval does not prove package safety. Generated code can recreate third-party snippets; noexec mounts do not stop interpreters reading scripts. Control acquisition/installation paths and trusted storage, not all possible code authorship. Text retrieval can convey code. Network controls must enforce the policy independently of model behavior.

Automatic checking discloses limited network metadata to upstream providers; make schedule configurable and provide offline opt-out. Treat release metadata as untrusted; never execute it.
