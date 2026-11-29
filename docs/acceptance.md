# Planned acceptance tests (none executed)

Record commit, pinned digests, platform, commands and sanitized evidence. Mandatory skipped tests are not passes.

| Gate | Test |
| --- | --- |
| M1 | Inspect separate rootless containers, capabilities, SELinux, mounts, GPU permissions and loopback authentication. |
| M1 | Deny public, host and unauthorized lateral network routes, including IPv6 and management APIs. Allow inference/list only. |
| M1 | Offline restart without image pulls, plugin installs, model downloads or updates; verify persistent config cannot bypass boundaries. |
| M1 | Chat, streaming, vision, tool-call formatting, CPU/NVIDIA inference and independent service restart. |
| M2 | Workspace code, PDF/OCR and document outputs work; attempts to install packages/download executables without approval fail. |
| M2 | Execution cannot access engine socket, credentials, UI admin, inference management, host files or unauthorized networks; resource limits effective. |
| M3 | Update checker can obtain metadata but cannot pull images, download packages, apply updates or invoke provisioner. Offline opt-out makes no external requests. |
| M3 | Explicit update command reviews exact artifacts and applies approved changes; failed update rolls back; no runtime pull. |
| M3 | Package request shows full plan; rejection/no approval does nothing; replay, tampering, dependency drift and agent direct calls fail. Approved install affects only execution image. |
| M3 | Dry-run, repeat installation, collisions, backups and data-preserving uninstall validated. Existing stack untouched. |
| M4 | Web gateways resist private destinations, redirects, DNS rebinding and credential leakage; binary imports require approval. |

No claim of completed security assurance.
