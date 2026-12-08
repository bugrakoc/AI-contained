# AI-contained

A reproducible local and hybrid AI agent deployment for Linux.

**Simple and secure.** Protect the host and user data from untrusted model-generated actions using practical isolation, safe defaults and existing tools. Prefer the simplest design that demonstrably meets the [security policy](docs/security.md); avoid enterprise infrastructure and custom mechanisms without a concrete need.

One installation and lifecycle interface, a planned six standalone rootless Podman containers organized into five logical components. Fedora with SELinux enforcing is the initial target.

**Development status: M3 simplification scope approved; implementation not authorized; not production-ready.** The maintainer confirms the M3.6 Execution qualification is complete at its tested scope. See [approved scope and S1 plan](docs/M3-simplification.md). Final registry distribution is deferred to M7.

| Component | Responsibility |
| --- | --- |
| Core | Separate Open WebUI and Ollama/inference-filter containers, local inference and controlled delegation |
| Execution | Open Terminal, approved computation tools and private workspace |
| Development (optional, M4) | OpenCode, isolated development repositories, approved toolchains, local coding using existing inference on the same device or an explicitly enabled LAN inference server |
| Cloud agents | Official Codex and Claude Code subscription integrations, restricted agent adapter |
| Connectivity | Search, fetch, quarantined downloads and metadata-only update detection |

Local-only operation is the default. Execution is optional in the approved target (included by default); omitting it retains WebUI and inference. This option is not implemented yet. Development is an independent, default-off installation option: users who do not need OpenCode can omit its image, toolchains, services, volumes and dedicated inference access, and add it later through the guided lifecycle interface. M4 also plans a standalone Development-only installation on another LAN device, using a configured authenticated, encrypted inference endpoint without downloading a local model or installing the rest of the stack. LAN inference access is independently opt-in on the server. Cloud and general web access are separately opt-in. No paid inference API key or cloud subscription is required for local use. Subscription-based access is planned through the official CLIs and their supported authentication flows, subject to provider terms and limits.

Persistent data is independent of container replacement. Repair/reinstall retains data by default. Updates may be detected automatically, but downloading and applying software updates requires an explicit operator command. Additional software requires explicit human authorization.

No custom resident host daemon; use a trusted on-demand management CLI and standard rootless Podman Quadlet/systemd units. No telemetry.

See [architecture](docs/architecture.md), [security policy](docs/security.md), [roadmap](ROADMAP.md), [cloud integration design](docs/cloud.md) and [acceptance tests](docs/acceptance.md).

Currently validated: inference, WebUI and network-isolated Execution. Existing commands remain unchanged until the approved simplification is implemented and qualified. Historical migration is no longer a supported target feature; do not run older mutating checkouts or attempt a cutover without explicit approval. See [M2 evidence](docs/M2.md), [M3 historical evidence](docs/M3.md), and [current plan](docs/M3-simplification.md).

Project code is GPLv3. Upstream software retains its respective license; review distribution and branding requirements before publishing bundled artifacts.
