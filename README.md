# AI-contained

A reproducible, security-first local and hybrid AI agent deployment for Linux.

One installation and lifecycle interface, five standalone rootless Podman containers organized into four logical components. Fedora with SELinux enforcing is the initial target.

**Status on m3-lifecycle: M3.3 scoped NVIDIA migration/rollback/retry accepted (2026-12-02, a8757a5); M3.3-H hardening implementation and regression gate complete (f0f5fbf, 310/310 CI tests). M3.4 package-management development underway; Python wheel acquisition and inactive derivative build implemented, scoped host/container validation pending. Hardening revision not yet exercised on the live host. Portable installer, CPU/fresh-install, remaining security and release validation are open. Not production-ready.**

| Component | Responsibility |
| --- | --- |
| Core | Separate Open WebUI and Ollama/inference-filter containers, local inference and controlled delegation |
| Execution | Open Terminal, approved computation tools and private workspace |
| Cloud agents | Official Codex and Claude Code subscription integrations, restricted agent adapter |
| Connectivity | Search, fetch, quarantined downloads and metadata-only update detection |

Local-only operation is the default. Cloud and general web access are separately opt-in. No paid inference API key or cloud subscription is required for local use. Subscription-based access is planned through the official CLIs and their supported authentication flows, subject to provider terms and limits.

Persistent data is independent of container replacement. Repair/reinstall retains data by default. Updates may be detected automatically, but downloading and applying software updates requires an explicit operator command. Additional software requires explicit human authorization.

No custom resident host daemon; use a trusted on-demand management CLI and standard rootless Podman Quadlet/systemd units. No telemetry.

See [architecture](docs/architecture.md), [security policy](docs/security.md), [roadmap](ROADMAP.md), [cloud integration design](docs/cloud.md) and [acceptance tests](docs/acceptance.md).

Currently validated: three standalone containers (inference, WebUI and network-isolated Execution). The remaining two optional containers are planned for M4/M5. See [M2 evidence and operating limitations](docs/M2.md) and [M3 development status](docs/M3.md). Use the consolidated `./ai-contained status`, `./ai-contained migrate` and `./ai-contained rollback` interfaces for the reviewed M3 lineage. The latter two default to read-only review; mutation requires explicit plan-bound approval. Historical M1/M2 configuration, build, import, memory-trial and management mutation scripts are retired on this branch, including before adoption, to avoid competing lifecycle interfaces. Historical verification and disposable smoke fixtures remain. Do not run older mutating checkouts against a managed deployment. See [M3.4 package-management workflow and limitations](docs/M3-package-management.md). This is not yet a general-purpose installer.

Project code is GPLv3. Upstream software retains its respective license; review distribution and branding requirements before publishing bundled artifacts.
