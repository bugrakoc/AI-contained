# AI-contained

A reproducible local and hybrid AI agent deployment for Linux.

**Simple and secure.** Protect the host and user data from untrusted model-generated actions using practical isolation, safe defaults and existing tools. Prefer the simplest design that demonstrably meets the [security policy](docs/security.md); avoid enterprise infrastructure and custom mechanisms without a concrete need.

One installation and lifecycle interface, a planned six standalone rootless Podman containers organized into five logical components. Fedora with SELinux enforcing is the initial target.

**Development status: M3.6 in progress; not production-ready.** M3.5 has been accepted. Fresh rootless CPU installation, migrated NVIDIA maintenance, and portable Python/APT package activation and rollback have been exercised on Fedora. Hosted release-build rehearsals have passed; standard lean Inference integration, exact redistribution/security review, verified GHCR acquisition, remaining native lifecycle gates and milestone acceptance are still under validation. No distributable images or production release are announced. See [portable validation](docs/M3-portable-validation.md) and [release distribution](docs/M3-release-distribution.md).

| Component | Responsibility |
| --- | --- |
| Core | Separate Open WebUI and Ollama/inference-filter containers, local inference and controlled delegation |
| Execution | Open Terminal, approved computation tools and private workspace |
| Development (optional, M4) | OpenCode, isolated development repositories, approved toolchains, local coding using existing inference on the same device or an explicitly enabled LAN inference server |
| Cloud agents | Official Codex and Claude Code subscription integrations, restricted agent adapter |
| Connectivity | Search, fetch, quarantined downloads and metadata-only update detection |

Local-only operation is the default. Development is an independent, default-off installation option: users who do not need OpenCode can omit its image, toolchains, services, volumes and dedicated inference access, and add it later through the guided lifecycle interface. M4 also plans a standalone Development-only installation on another LAN device, using a configured authenticated, encrypted inference endpoint without downloading a local model or installing the rest of the stack. LAN inference access is independently opt-in on the server. Cloud and general web access are separately opt-in. No paid inference API key or cloud subscription is required for local use. Subscription-based access is planned through the official CLIs and their supported authentication flows, subject to provider terms and limits.

Persistent data is independent of container replacement. Repair/reinstall retains data by default. Updates may be detected automatically, but downloading and applying software updates requires an explicit operator command. Additional software requires explicit human authorization.

No custom resident host daemon; use a trusted on-demand management CLI and standard rootless Podman Quadlet/systemd units. No telemetry.

See [architecture](docs/architecture.md), [security policy](docs/security.md), [roadmap](ROADMAP.md), [cloud integration design](docs/cloud.md) and [acceptance tests](docs/acceptance.md).

Currently validated: three standalone containers (inference, WebUI and network-isolated Execution). The three optional containers are planned for M4 (Development), M5 (Cloud agents) and M6 (Connectivity), followed by M7 validation and release preparation. See [M2 evidence and operating limitations](docs/M2.md) and [M3 development status](docs/M3.md). Use the consolidated `./ai-contained status`, `./ai-contained migrate` and `./ai-contained rollback` interfaces for the reviewed M3 lineage. The latter two default to read-only review; mutation requires explicit plan-bound approval. Historical M1/M2 configuration, build, import, memory-trial and management mutation scripts are retired on this branch, including before adoption, to avoid competing lifecycle interfaces. Historical verification and disposable smoke fixtures remain. Do not run older mutating checkouts against a managed deployment. See [M3.4 package-management workflow and limitations](docs/M3-package-management.md). Fresh local installation is under validation; this is not yet a general-purpose production installer.

Project code is GPLv3. Upstream software retains its respective license; review distribution and branding requirements before publishing bundled artifacts.
