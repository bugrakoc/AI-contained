# AI-contained

A reproducible, security-first local and hybrid AI agent deployment for Linux.

One installation and lifecycle interface, five standalone rootless Podman containers organized into four logical components. Fedora with SELinux enforcing is the initial target.

**Status: M1 split-Core development candidate; Fedora NVIDIA runtime and targeted cleanup regression passed. Maintainer accepted 2026-11-30 for NVIDIA development; CPU/fresh-install and release validation remain open. Not production-ready.**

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

Project code is GPLv3. Upstream software retains its respective license; review distribution and branding requirements before publishing bundled artifacts.
