# AI-contained

A reproducible, security-first local AI agent deployment for Linux.

One installation and lifecycle interface; separate rootless Podman containers for inference, agent orchestration and code execution. Fedora with SELinux enforcing is the initial target.

**Status: design foundation only. No working deployment or security validation yet.**

- Ollama: local model inference (CPU and NVIDIA CDI profiles).
- Open WebUI: chat and agent harness.
- Open Terminal: restricted execution environment with a dedicated workspace.
- Optional separately isolated search/fetch services.
- Operator-controlled provisioning, automatic update notifications, manual update application and permission-gated additional software installation.

See [architecture](docs/architecture.md), [security policy](docs/security.md), [roadmap](ROADMAP.md) and [acceptance tests](docs/acceptance.md).

Project code is GPLv3. Upstream software retains its respective license; review distribution and branding requirements before publishing bundled artifacts.
