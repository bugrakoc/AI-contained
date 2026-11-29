# AI-contained

A reproducible, security-first local AI agent deployment for Linux.

One installation, one rootless Podman runtime container, one lifecycle interface. Fedora with SELinux enforcing is the initial target.

**Status: design foundation only. No working deployment or security validation yet.**

The runtime image bundles Ollama (CPU and NVIDIA CDI), Open WebUI, Open Terminal, approved execution tools and a lightweight process supervisor. Optional web tools are subject to connectivity and security gates. Persistent volumes store models, caches, UI state, knowledge and workspace independently of container replacement. An operator-owned package manifest records approved additions; software is baked into a reproducible derivative image, not persisted as arbitrary writable executables.

Repair/reinstall recreates the container from the approved local image without deleting data. Automatic update detection is metadata-only; downloads and updates require an explicit operator command. Additional packages require explicit human authorization. The trusted host lifecycle CLI and metadata checker remain outside the runtime container, not additional application containers.

See [architecture](docs/architecture.md), [security policy](docs/security.md), [roadmap](ROADMAP.md) and [acceptance tests](docs/acceptance.md).

Project code is GPLv3. Upstream software retains its respective license; review distribution and branding requirements before publishing bundled artifacts.
