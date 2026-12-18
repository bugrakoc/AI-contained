# Architecture

## Design principles — simple and secure

This is a personal/self-hosted AI stack, not a hostile multi-tenant platform. Protect the host and user data first. Treat agent-generated code, requests and tool outputs as untrusted even on a trusted home LAN. Prefer rootless Podman, SELinux, scoped storage, standard systemd/Quadlet lifecycle and existing upstream integrations to custom services, policy engines or orchestration. Keep optional components independent, default-off where specified, and easy to omit. Do not add enterprise identity, centralized administration, distributed control planes or custom PKI without a concrete demonstrated need.

Use the smallest independently enforceable boundary that meets the threat model. Reuse existing proxies/adapters, and introduce another service or abstraction only when it solves an actual isolation, correctness or usability problem. Preserve essential confinement, data retention and operator-only provisioning. Revise nonessential recovery guarantees only with maintainer approval; do not retain implementations for their own sake. Validate changed boundaries with focused negative and functional tests; reuse evidence for unchanged behavior. Native qualification and existing release gates remain required.

## Approved decision

**Approved target revision (2026-12-08), implemented in S4 with native qualification pending:** [M3 simplification](M3-simplification.md) defines one installation model, retires historical migration as a product feature, and makes Execution optional (included by default). Core-only includes WebUI and inference; omit Execution resources and disable its integration when absent. Preserve enforced runtime policies in both profiles.

Six planned standalone containers grouped into five logical components; Core is split into WebUI and inference. No Podman pods. A single deployment interface manages the stack. No custom permanently running host-side service. The earlier monolithic and three-container proposals are superseded.

```text
Browser -> authenticated loopback -> Core (WebUI -> filtered Ollama)
                                      |-- restricted execution API -> Execution
                                      |-- restricted agent API <-> Cloud agents
                                      |-- restricted web API -> Connectivity
Development (OpenCode; same device or LAN) -> restricted inference API -> inference
Cloud agents -> approved provider endpoints only
Connectivity -> constrained web / release metadata endpoints
Operator -> on-demand CLI -> rootless Podman / approved images / manifests
```

Arrows describe allowed application operations, not a claim that a bridge network is directional. Cloud-to-local delegation reaches a narrow Core endpoint, not the general Open WebUI management API. Actual packet and API restrictions are release gates.

## Component responsibilities

- **Core:** two independent containers: WebUI (UI, secrets, cache, future delegation) and inference (Ollama, read-only model store, writable Ollama state, exclusive GPU CDI). Raw Ollama binds only to its own loopback. An allowlist proxy in inference listens on a private two-member network for WebUI, not host ports. WebUI has no model mounts or GPU; inference has no UI state or UI secrets. An inference supervisor manages Ollama and the proxy; a user systemd target manages both containers.
- **Execution (ai-contained-execution):** restricted Open Terminal, Python/shell, approved PDF/OCR/document/data/media tools, private workspace. Non-root worker; no direct internet, GPU, model store, chat database, cloud credentials or engine socket. Agent-authored scripts are allowed in the workspace. Extra packages are baked into a reviewed derivative image, not installed into persistent writable executable paths.
- **Development (ai-contained-development, M4):** optional on-demand OpenCode, Git, reviewed language toolchains and build/test tools. Dedicated operator-scoped repositories/worktrees, caches and state; reuse existing inference via a separately restricted API, configured for same-device or LAN access. No raw Ollama management access, GPU device, private Core/Execution mounts, credentials or engine socket. No external runtime egress or agent-controlled dependency installation. Use operator-approved provisioning; keep Development independent of general-purpose Execution and cloud orchestration. Qualification determines usable model/context settings and local development reliability.
- **Cloud agents (ai-contained-cloud):** official, pinned Codex CLI and Claude Code CLI, compatible agent adapter (evaluate restricted Open Terminal integration), separate per-provider credential storage and limited scratch space. No private workspace or general connectivity credentials. Restrict native shell, file and MCP tools to the minimum needed for orchestration. Allow provider authentication/inference endpoints only; no unrestricted internet or package installation. See cloud.md.
- **Connectivity (ai-contained-connectivity):** optional Brave Search, bounded web fetch, quarantine for downloads and metadata-only update detection. No local private volumes or cloud subscription credentials. Disable arbitrary shell execution and arbitrary proxying. Default-off service capabilities; operator-approved import of downloaded binaries. Separate credentials by service identity where possible.

## Networking

Keep the existing dedicated internal inference network with only WebUI and inference attached; satellites never join it. M4 must establish a separate, narrowly filtered Development-to-inference path, with no raw Ollama, WebUI or other satellite access; review and test the exact topology before enabling it. Use distinct internal networks between WebUI and each satellite, with no shared all-services bridge, plus separately controlled external access for Cloud and Connectivity. This is a proposed topology; prove actual rootless network/firewall/API enforcement on Fedora. No direct Execution-to-Cloud or Execution-to-Connectivity access. Satellite access to Core is limited to specifically authorized endpoints. Core/Execution have no direct internet. Publish only authenticated WebUI on host loopback by default; the separately enabled LAN inference endpoint is the sole M4 exception. Do not expose management endpoints or engine sockets. Test IPv4, IPv6, DNS, host/gateway routes, redirects, lateral access, and indirect proxy routes. An internal Podman network alone is not an asymmetric firewall. Do not enable a feature if required restrictions cannot be enforced.

### LAN development (M4, optional)

Use one Development image and configurable inference endpoint for same-device and remote use. The inference host keeps its raw Ollama API on container loopback and retains the existing private WebUI path. Extend the existing inference proxy for necessary inference-only routes, using a separate restricted listener/path; enable LAN exposure only after explicit operator approval. Restrict binding and firewall access to the intended LAN interface/subnet, authenticate with a revocable shared token, and use established TLS or an operator-managed encrypted tunnel. Avoid custom certificate infrastructure, per-device identities, an additional gateway container or remote management service unless a concrete requirement demonstrates the need. Bound request size, approved model selection, context allocation and concurrency; do not expose model management or host services. Test source/address and API restrictions rather than assuming bridge directionality or LAN trust.

On the second device, install only Development and its own reviewed tools, workspace, caches and local lifecycle configuration; no Ollama, model weights, GPU, WebUI or Execution required. The operator supplies the approved inference endpoint and token; keep the token out of repository files and logs. Treat the token as inference-only, not host authority. Constrain runtime egress outside the model to the approved endpoint (including only necessary connection setup); no general LAN/internet access, remote Podman, network filesystem or cross-device lifecycle management. Requests may contain repository code; disclose this in the installer. Inference and development hosts are managed independently. No dependency on Connectivity or Cloud agents.

## Operating modes

| Mode | Core | Execution | Cloud agents | Connectivity |
| --- | --- | --- | --- | --- |
| Local only (default) | on | on | off | off |
| Local + web | on | on | off | on |
| Hybrid orchestration | on | on | on | off |
| Fully connected | on | on | on | on |

Development is an independent, default-off installation and runtime option, not a new cloud/web profile. The guided installer must allow the operator to omit Development entirely (no image/toolchain acquisition, service, private volumes, dedicated network or inference API exposure); ordinary Core/Execution installation and lifecycle remain independent. Explicit later addition uses reviewed artifacts and approval-bound configuration changes, retaining existing data. If installed, Development may be started on demand without external network access; M4 must verify this before activation. Stopping or removing Development must not stop Core or require reinstalling the stack. Preserve Development data by default on removal; purge requires separate scoped confirmation. Cloud and web use require separate explicit operator opt-in. Strict offline means both online containers stopped if installed, LAN inference exposure and remote inference disabled, and no external runtime requests; an installed Development container may run with same-device inference under the verified offline policy. LAN-only development is a separate explicit local-network option, not internet access. A separately enabled, scheduled metadata-only check may temporarily start Connectivity; strict offline disables it. No automatic switch to cloud or web. Authentication, provider choice, API budgets and disclosure approvals are not implied by enabling a container.

## Storage and recovery

Independent namespaced volumes: inference models and state; WebUI cache and UI/chat/knowledge data; Execution workspace; Development repositories, state and build caches; Cloud provider-specific credentials and scratch; Connectivity credentials, download quarantine and advisory cache. Operator owns approved software/model manifests, configuration and approval records outside agent-writable paths. No broad home mounts, host credentials, socket or session bus. Use explicit imports/exports. No shared writable executable paths, plugin directories or startup hooks. Review cache code-loading behavior.

Repair recreates one or all containers from approved local images and retains volumes. Missing approved image fails closed; no download during repair. Back up state before migrations; rollback restores compatible images and state snapshots as needed. Uninstall preserves data by default; purge/reset requires separately scoped confirmation. Do not overwrite existing Ollama or Goose resources.

## Management

Routine maintenance should be a direct reviewed stop/replace/start/verify workflow using retained approved images and data volumes, with a clear recovery path. Retire historical migration machinery after separately approved normalization. Ordinary maintenance must not depend on historical records. Keep one desired configuration, observed Podman/systemd state and minimal recovery state; no generalized transaction framework. Prefer small shared helpers where genuine duplication is established, not speculative abstraction. Keep human-facing choices concise, with exact artifact identities and plan validation handled internally.

Rootless Podman Quadlet/user systemd for lifecycle. Trusted on-demand CLI handles install, plan/dry-run, start/stop, mode selection, status/doctor, repair, backup, check, explicit update, rollback, software approval and uninstall. No custom resident host daemon. Build/provisioning activities are operator-initiated and temporary, not accessible to agents. Pin reviewed images and dependency closures; no runtime pulls or automatic self-updates. Preserve upstream licenses and notices. Fedora first; CPU baseline and NVIDIA CDI profile, no silent SELinux relaxation.

Automatic update checks belong to Connectivity, with no engine socket or authority to download executable artifacts, apply updates or trigger provisioning. Display findings to operator; explicit update command reviews and downloads approved artifacts. Package requests are structured, with scoped operator authorization (including necessary signed APT additions from reviewed sources), exact resolved versions and hashes, and rollback; provisioner never executes arbitrary agent commands.
