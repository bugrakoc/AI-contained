# Planned acceptance tests (none executed)

Record commit, pinned digests, platform, commands and sanitized evidence. Mandatory skipped tests are not passes.

| Gate | Test |
| --- | --- |
| M1 | Exactly one application runtime container; inspect rootless status, capabilities, SELinux, mounts, GPU exposure and loopback authentication. |
| M1 | Supervisor handles dependencies, child reaping, service failure, health and graceful shutdown; no uncontrolled restart loop. |
| M1 | Deny public/host network routes including IPv6; raw inference and terminal ports not published. |
| M1 | Offline restart without image pulls, plugin installs, model downloads or updates; persistent config cannot bypass boundaries. |
| M1 | Chat, streaming, vision, tool-call formatting and CPU/NVIDIA inference work. |
| M2 | Workspace code, PDF/OCR and document outputs work; attempts to install packages/download executables without approval fail. |
| M2 | From execution worker, deny engine socket, credentials, service state, UI admin, inference management, host files, other service processes and unauthorized networks including shared localhost; test filesystem permissions, GPU exposure and resource limits. Autonomous shell remains disabled if internal confinement fails. |
| M2 | Writable caches and data cannot inject unapproved startup code or packages into trusted services. |
| M3 | Host update checker can obtain metadata but cannot pull images, download packages, apply updates or invoke provisioner. Offline opt-out makes no external requests. |
| M3 | Explicit update command reviews exact artifacts and applies approved changes; failed update rolls back with compatible state; no runtime pull. |
| M3 | Package request shows full plan; rejection/no approval does nothing; replay, tampering, dependency drift and agent direct calls fail. Approved derivative image retains all services' functionality and recorded packages after repair. |
| M3 | Delete/recreate only owned runtime container from local approved image; verify volumes, model/cache file hashes (when quiescent), chats, knowledge, workspace and approved package manifest retained; no network pulls or unapproved data migration. |
| M3 | Missing approved image fails closed; corrupt data is diagnosed, not silently deleted; reset/purge requires explicit confirmation. |
| M3 | Dry-run, repeat installation, collisions, backups/restore, rollback across schema migrations and data-preserving uninstall validated. Existing stack untouched. |
| M4 | Web interfaces resist private destinations, redirects, DNS rebinding and credential leakage; worker cannot use direct egress; binary imports require approval. |

No claim of completed security assurance.
