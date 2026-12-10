# AI-contained

A simple, secure local AI agent deployment for Fedora Linux using rootless Podman and systemd Quadlet. Open WebUI communicates with guarded Ollama inference and, by default, network-isolated Open Terminal Execution. Execution is optional. No resident host management daemon, cloud service, telemetry or paid API is required.

**Development status: M3-S4 implementation and scoped native qualification complete; maintainer acceptance pending. Not production-ready.** Use this branch only in a disposable development environment. Do not run historical mutating checkouts against an existing managed deployment. Existing physical NVIDIA deployment normalization is outside S4.

## Getting started

Prerequisites: Fedora x86-64, SELinux enforcing, a rootless local Podman user session, Quadlet/systemd, Python 3, adequate RAM and disk space. NVIDIA requires the separately reviewed CDI and SELinux prerequisites; the CLI never changes host security policy. Run as the intended unprivileged deployment owner.

```bash
./ai-contained doctor
./ai-contained install --dry-run
./ai-contained install
```

For Core only, use `./ai-contained install --without-execution`. Explicit CPU mode is available with `--mode cpu`. The installer selects reviewed local images first; missing artifacts require operator-approved acquisition and offline construction. It prompts for an administrator email and password. After successful installation, open http://127.0.0.1:18080 in a local browser.

See the [operator guide](docs/operator.md) for commands, approval, updates, recovery and limitations. See [architecture](docs/architecture.md), [security](docs/security.md), [roadmap](ROADMAP.md), [current M3 specification](docs/M3-simplification.md), [historical evidence](docs/historical-evidence.md) and [native qualification evidence](docs/M3-S4-qualification.md).

## Planned optional components

Development (M4): isolated OpenCode environment, local or explicitly configured LAN inference. Cloud agents (M5): official subscription-based integrations. Connectivity (M6): bounded search/fetch and quarantined downloads. Release preparation and distribution (M7). None is implemented by S4.

GPLv3 project code; upstream software retains its licenses. Review distribution and branding requirements before publishing bundled artifacts.
