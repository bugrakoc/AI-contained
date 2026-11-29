# Architecture

A modular deployment, not a monolithic image. Each service has its own pinned image, user, privileges, network policy and persistent state where applicable.

```text
Browser -> loopback -> Open WebUI (harness)
                        | -> inference-only gateway -> Ollama (GPU/CPU)
                        | -> execution gateway -> Open Terminal -> workspace
                        | -> optional isolated search/fetch
Operator -> lifecycle/provisioning CLI -> approved images and models
Update checker -> release metadata only -> notifications to operator
```

Only Ollama receives GPU access by default. The harness does not receive container-engine or host-shell access. Open Terminal does not receive Ollama management credentials, UI administrative access or unrestricted internet. Avoid an all-services shared network: a shared bridge does not enforce directional access. Test network isolation, including host addresses, IPv6 and lateral traffic.

Use independent model, UI and workspace volumes. Agent-written scripts are permitted in the workspace. No broad host mounts. Explicit imports and exports. Keep configuration and secrets away from execution workers.

The lifecycle CLI owns install, start/stop, status, update, software provisioning and uninstall. The optional scheduled checker is a distinct, least-privilege service with metadata-only network access, no access to workspace, image store or engine socket, and no ability to invoke provisioning. Strict offline mode disables network checks.

Additional software: agent submits a structured package request. A trusted operator interface outside agent control displays package, version/source, dependency closure, destination and consequences. Explicit approval binds to the exact reviewed plan; changed plans require new approval. Prefer installing in a dedicated derivative of the execution image via a separate provisioning process; never install into the host, harness or inference container from an agent request. No raw agent shell command execution by the provisioner. Restart/recreate execution service as needed, retaining workspace. Approval and rollback recorded. No unattended package installation.

Candidate upstream components: Open WebUI, Ollama, Open Terminal restricted image. Validate exact pinned versions and license obligations before release.
